"""Honest baselines. A forecaster only "works" if it beats these.

- naive: tomorrow == today (random-walk). Brutally hard to beat on price.
- arima: classic statistical baseline (reuses the ../../forecasting_arima idea).

Both return the same dict shape as chronos_bolt.forecast_price so the API and
frontend can render them interchangeably.
"""
from __future__ import annotations
import numpy as np

# (p, d, q) for the ARIMA baseline; overridable via config.yaml forecast.arima_order.
DEFAULT_ARIMA_ORDER = (2, 1, 2)


def _pack(path_q50: list[float], last_price: float, band: float) -> dict:
    q50 = [round(float(x), 2) for x in path_q50]
    q10 = [round(float(x * (1 - band)), 2) for x in q50]
    q90 = [round(float(x * (1 + band)), 2) for x in q50]
    exp_ret = (q50[-1] - last_price) / last_price
    direction = "up" if exp_ret > 0.001 else "down" if exp_ret < -0.001 else "flat"
    return {
        "q10": q10, "q50": q50, "q90": q90,
        "direction": direction,
        "expected_return": round(float(exp_ret), 5),
        "latency_ms": 0.0,
    }


def forecast_naive(closes: list[float], horizon: int) -> dict:
    last = float(closes[-1])
    # Band scales with recent volatility so the interval is not flat-zero.
    vol = float(np.std(np.diff(np.log(closes[-100:])))) if len(closes) > 2 else 0.01
    band = max(vol * np.sqrt(horizon), 0.002)
    return _pack([last] * horizon, last, band)


def forecast_arima(closes: list[float], horizon: int, order=None) -> dict:
    from statsmodels.tsa.arima.model import ARIMA
    order = order or DEFAULT_ARIMA_ORDER
    series = np.asarray(closes, dtype=np.float64)
    last = float(series[-1])
    try:
        model = ARIMA(series, order=order).fit()
        fc = model.forecast(steps=horizon)
        vol = float(np.std(np.diff(np.log(series[-100:]))))
        return _pack(list(fc), last, max(vol * np.sqrt(horizon), 0.002))
    except Exception:
        # Fall back to naive if ARIMA fails to converge on this window.
        return forecast_naive(closes, horizon)
