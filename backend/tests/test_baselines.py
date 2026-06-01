"""Offline tests for the naive / ARIMA baselines (no network, no GPU)."""
import numpy as np

from src.models import baselines


def _rising_series(n: int = 200) -> list[float]:
    return list(100.0 + np.arange(n) * 0.1)


def test_naive_shape_and_band_ordering():
    closes = _rising_series()
    r = baselines.forecast_naive(closes, horizon=12)
    assert len(r["q10"]) == len(r["q50"]) == len(r["q90"]) == 12
    for lo, mid, hi in zip(r["q10"], r["q50"], r["q90"]):
        assert lo <= mid <= hi
    # q50 path is a flat hold of the last price -> direction "flat".
    assert r["q50"] == [closes[-1]] * 12
    assert r["direction"] == "flat"
    assert r["latency_ms"] == 0.0


def test_naive_band_widens_with_horizon():
    # Noisy random walk so the vol*sqrt(h) term dominates the 0.002 floor.
    rng = np.random.default_rng(0)
    closes = list(np.cumsum(rng.normal(0, 1, 200)) + 1000.0)
    short = baselines.forecast_naive(closes, horizon=4)
    long = baselines.forecast_naive(closes, horizon=48)
    width_short = short["q90"][-1] - short["q10"][-1]
    width_long = long["q90"][-1] - long["q10"][-1]
    assert width_long > width_short  # band ~ vol * sqrt(horizon)


def test_arima_returns_valid_shape_or_falls_back():
    # Deterministic-ish trend + noise; ARIMA should at least return a valid band.
    rng = np.random.default_rng(0)
    closes = list(np.cumsum(rng.normal(0, 1, 300)) + 100.0)
    r = baselines.forecast_arima(closes, horizon=8)
    assert len(r["q50"]) == 8
    for lo, mid, hi in zip(r["q10"], r["q50"], r["q90"]):
        assert lo <= mid <= hi
    assert r["direction"] in ("up", "down", "flat")
