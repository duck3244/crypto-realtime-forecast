"""Live Binance kline WebSocket ingestor (public, key-less).

Subscribes to the combined `<symbol>@kline_<interval>` streams and feeds each
update into the shared KlineBuffer. Auto-reconnects with backoff on drop.

Stream docs: wss://stream.binance.com:9443/stream?streams=btcusdt@kline_1m
"""
from __future__ import annotations
import asyncio
import json
import random

import websockets

from ..buffer import Kline, KlineBuffer

WS_BASE = "wss://stream.binance.com:9443/stream"


def _build_url(symbols: list[str], interval: str) -> str:
    streams = "/".join(f"{s.lower()}@kline_{interval}" for s in symbols)
    return f"{WS_BASE}?streams={streams}"


def _msg_to_kline(k: dict) -> Kline:
    return Kline(
        open_time=int(k["t"]),
        open=float(k["o"]),
        high=float(k["h"]),
        low=float(k["l"]),
        close=float(k["c"]),
        volume=float(k["v"]),
        closed=bool(k["x"]),
    )


async def run_ingestor(
    symbols: list[str],
    interval: str,
    buffer: KlineBuffer,
    stop: asyncio.Event,
) -> None:
    """Run until `stop` is set, reconnecting on transient errors."""
    url = _build_url(symbols, interval)
    backoff = 1.0
    while not stop.is_set():
        try:
            async with websockets.connect(url, ping_interval=20) as ws:
                backoff = 1.0  # reset on successful connect
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=60)
                    payload = json.loads(raw)
                    data = payload.get("data", {})
                    k = data.get("k")
                    if not k:
                        continue
                    symbol = data["s"]  # e.g. "BTCUSDT"
                    await buffer.upsert(symbol, _msg_to_kline(k))
        except asyncio.TimeoutError:
            continue  # no message in 60s -> loop and let ping handle liveness
        except Exception:
            if stop.is_set():
                break
            # Exponential backoff with jitter to avoid synchronized reconnects.
            await asyncio.sleep(backoff + random.uniform(0, backoff * 0.3))
            backoff = min(backoff * 2, 30.0)
