"""Test Chronos-Bolt Monte-Carlo band reconstruction with a fake pipeline.

No model download / GPU: we monkeypatch `load()` to return a stub whose
`predict_quantiles` emits known per-step log-return quantiles, then assert the
price band behaves correctly (degenerate quantiles -> deterministic path;
spread quantiles -> band that widens with the horizon).
"""
import numpy as np
import torch

from src.models import chronos_bolt

LEVELS = np.asarray(chronos_bolt.SAMPLE_LEVELS)  # [0.1 .. 0.9]


class _FakePipe:
    """Returns a fixed [horizon, 9] per-step return-quantile grid."""

    def __init__(self, step_q):  # step_q: [horizon, 9]
        self._q = torch.tensor(np.asarray(step_q), dtype=torch.float32)

    def predict_quantiles(self, ctx, prediction_length, quantile_levels):
        assert self._q.shape[0] == prediction_length
        assert len(quantile_levels) == self._q.shape[1]
        return self._q.unsqueeze(0), self._q[:, 4:5].squeeze(-1).unsqueeze(0)


def test_degenerate_quantiles_give_deterministic_path(monkeypatch):
    horizon = 3
    step_returns = np.array([0.001, 0.001, 0.001])
    # Zero-width per-step CDF -> every Monte-Carlo draw equals the median return.
    step_q = np.tile(step_returns[:, None], (1, 9))
    monkeypatch.setattr(chronos_bolt, "load", lambda *a, **k: _FakePipe(step_q))

    closes = [100.0] * 64
    r = chronos_bolt.forecast_price(closes, horizon, n_samples=500)

    expected = [round(float(100.0 * np.exp(s)), 2)
                for s in np.cumsum(step_returns)]
    assert r["q50"] == expected
    assert r["q10"] == expected == r["q90"]  # zero-width band
    assert r["direction"] == "up"
    assert "latency_ms" in r


def test_band_widens_with_horizon(monkeypatch):
    horizon = 12
    # Symmetric per-step spread, zero median: q(level) = (level - 0.5) * 0.02.
    row = (LEVELS - 0.5) * 0.02
    step_q = np.tile(row[None, :], (horizon, 1))
    monkeypatch.setattr(chronos_bolt, "load", lambda *a, **k: _FakePipe(step_q))

    r = chronos_bolt.forecast_price([100.0] * 64, horizon, n_samples=4000)

    for lo, mid, hi in zip(r["q10"], r["q50"], r["q90"]):
        assert lo <= mid <= hi
    width_early = r["q90"][0] - r["q10"][0]
    width_late = r["q90"][-1] - r["q10"][-1]
    assert width_late > width_early  # uncertainty compounds over the horizon


def test_rejects_too_short_context(monkeypatch):
    monkeypatch.setattr(chronos_bolt, "load",
                        lambda *a, **k: _FakePipe(np.zeros((1, 9))))
    try:
        chronos_bolt.forecast_price([100.0] * 10, horizon=1)
    except ValueError as e:
        assert "32" in str(e)
    else:
        raise AssertionError("expected ValueError for <32 points")
