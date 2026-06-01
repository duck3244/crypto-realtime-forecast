"""Chronos-Bolt zero-shot forecaster — keeps quantile bands (not just the mean).

Reused conceptually from ../../tsfm-zeroshot-forecast (#20). Bolt is the small,
fast variant (~48M params, <2 GB VRAM on an RTX 4060) which is what makes
per-tick live inference feasible. We forecast on *returns*, not raw price, so the
model sees a stationary-ish signal, then reconstruct the price path.
"""
from __future__ import annotations
import numpy as np
import torch

_PIPE = None  # process-wide singleton (model load is the expensive part)

DEFAULT_REPO = "amazon/chronos-bolt-small"
OUTPUT_QUANTILES = [0.1, 0.5, 0.9]   # band levels returned to the UI
# Chronos-Bolt natively emits these 9 quantiles of the per-step return; we use
# them as the inverse-CDF to Monte-Carlo sample log-return paths.
SAMPLE_LEVELS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
N_SAMPLES = 1000


def load(repo: str | None = None, dtype: str = "bfloat16"):
    global _PIPE
    if _PIPE is None:
        from chronos import BaseChronosPipeline
        device = "cuda" if torch.cuda.is_available() else "cpu"
        td = getattr(torch, dtype) if device == "cuda" else torch.float32
        # Resolve the repo at call time so a config override of DEFAULT_REPO wins.
        _PIPE = BaseChronosPipeline.from_pretrained(
            repo or DEFAULT_REPO, device_map=device, dtype=td
        )
    return _PIPE


def _sample_return_paths(
    step_q: np.ndarray, levels: np.ndarray, n: int, rng: np.random.Generator
) -> np.ndarray:
    """Monte-Carlo cumulative log-return paths from per-step return quantiles.

    `step_q` is [horizon, len(levels)]: the model's quantiles of the *log-return*
    at each step. We treat each row as an inverse-CDF (piecewise-linear, with the
    edge slope extrapolated into the tails beyond q10/q90), draw `n` returns per
    step, then cumulative-sum along the horizon.

    Assumption: cross-step independence — Chronos-Bolt gives marginal per-step
    quantiles, not a joint sample, so we lose temporal correlation. The band is
    therefore an honest approximation, not the model's exact joint law.
    """
    horizon = step_q.shape[0]
    u = rng.uniform(size=(n, horizon))
    draws = np.empty((n, horizon), dtype=np.float64)
    for h in range(horizon):
        vals = np.sort(step_q[h])  # enforce a monotonic inverse-CDF
        lo_slope = (vals[1] - vals[0]) / (levels[1] - levels[0])
        hi_slope = (vals[-1] - vals[-2]) / (levels[-1] - levels[-2])
        v0 = vals[0] - lo_slope * levels[0]          # extrapolate to u=0
        v1 = vals[-1] + hi_slope * (1.0 - levels[-1])  # extrapolate to u=1
        xp = np.concatenate(([0.0], levels, [1.0]))
        fp = np.concatenate(([v0], vals, [v1]))
        draws[:, h] = np.interp(u[:, h], xp, fp)
    return np.cumsum(draws, axis=1)  # [n, horizon] cumulative log-returns


def forecast_price(
    closes: list[float],
    horizon: int,
    repo: str | None = None,
    n_samples: int = N_SAMPLES,
    seed: int = 0,
) -> dict:
    """Forecast `horizon` steps ahead from a close-price history.

    Bands are path-level quantiles of Monte-Carlo log-return paths sampled from
    the model's per-step quantile distribution (see `_sample_return_paths`), so
    the interval widens with the horizon as uncertainty compounds — unlike a
    naive independent cumulative-sum of each quantile level.

    Returns dict with quantile price paths and a directional signal:
        {
          "q10": [...], "q50": [...], "q90": [...],   # length == horizon
          "direction": "up" | "down" | "flat",
          "expected_return": float,                    # over the horizon, on q50
          "latency_ms": float,
        }
    """
    import time as _t
    pipe = load(repo)

    prices = np.asarray(closes, dtype=np.float64)
    if prices.size < 32:
        raise ValueError(f"need >=32 points for context, got {prices.size}")

    # Log-returns: stationary signal for the model.
    log_ret = np.diff(np.log(prices))
    ctx = torch.tensor(log_ret, dtype=torch.float32)

    t0 = _t.perf_counter()
    quantiles, _mean = pipe.predict_quantiles(
        ctx, prediction_length=horizon, quantile_levels=SAMPLE_LEVELS
    )
    latency_ms = (_t.perf_counter() - t0) * 1000.0

    # quantiles: shape [1, horizon, len(SAMPLE_LEVELS)] -> per-step return CDF.
    step_q = quantiles[0].cpu().float().numpy()  # [horizon, 9]
    last_price = float(prices[-1])

    rng = np.random.default_rng(seed)
    levels = np.asarray(SAMPLE_LEVELS, dtype=np.float64)
    cum_ret = _sample_return_paths(step_q, levels, n_samples, rng)  # [n, horizon]
    price_paths = last_price * np.exp(cum_ret)                      # [n, horizon]

    band = np.quantile(price_paths, OUTPUT_QUANTILES, axis=0)       # [3, horizon]
    q10 = [round(float(x), 2) for x in band[0]]
    q50 = [round(float(x), 2) for x in band[1]]
    q90 = [round(float(x), 2) for x in band[2]]

    exp_ret = (q50[-1] - last_price) / last_price
    direction = "up" if exp_ret > 0.001 else "down" if exp_ret < -0.001 else "flat"

    return {
        "q10": q10,
        "q50": q50,
        "q90": q90,
        "direction": direction,
        "expected_return": round(float(exp_ret), 5),
        "latency_ms": round(latency_ms, 1),
    }
