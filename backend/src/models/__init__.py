"""Forecaster dispatch — uniform interface across model and baselines."""
from __future__ import annotations

from . import chronos_bolt, baselines

MODELS = ("chronos_bolt", "naive", "arima")


def forecast(model: str, closes: list[float], horizon: int) -> dict:
    if model == "chronos_bolt":
        return chronos_bolt.forecast_price(closes, horizon)
    if model == "naive":
        return baselines.forecast_naive(closes, horizon)
    if model == "arima":
        return baselines.forecast_arima(closes, horizon)
    raise ValueError(f"unknown model {model!r}; choose from {MODELS}")
