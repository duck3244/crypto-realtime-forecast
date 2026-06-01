"""Historical OHLCV backfill from Binance public REST (no API key required).

Used at startup to seed the ring buffer so the forecaster has enough context
(Chronos-Bolt wants a few hundred points) before any live tick arrives.
"""
from __future__ import annotations
import httpx

from ..buffer import Kline

REST_BASE = "https://api.binance.com"


def _row_to_kline(row: list) -> Kline:
    # Binance kline REST row layout:
    # [openTime, open, high, low, close, volume, closeTime, ...]
    return Kline(
        open_time=int(row[0]),
        open=float(row[1]),
        high=float(row[2]),
        low=float(row[3]),
        close=float(row[4]),
        volume=float(row[5]),
        closed=True,
    )


async def fetch_klines(symbol: str, interval: str = "1m", limit: int = 500) -> list[Kline]:
    """Fetch the most recent `limit` closed candles (oldest -> newest)."""
    url = f"{REST_BASE}/api/v3/klines"
    params = {"symbol": symbol.upper(), "interval": interval, "limit": min(limit, 1000)}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        rows = resp.json()
    return [_row_to_kline(r) for r in rows]
