"""In-memory ring buffer of the most recent OHLCV klines per symbol.

The live WebSocket ingestor writes here; the inference + API layers read here.
Thread/async-safe for single-process use via a simple asyncio lock.
"""
from __future__ import annotations
import asyncio
from collections import deque
from dataclasses import dataclass, asdict


@dataclass
class Kline:
    open_time: int   # epoch ms of candle open
    open: float
    high: float
    low: float
    close: float
    volume: float
    closed: bool     # True once the candle is final

    def as_dict(self) -> dict:
        return asdict(self)


class KlineBuffer:
    """Fixed-capacity ring buffer keyed by symbol.

    Only one *open* (not-yet-closed) candle exists at the tail; updates to it
    overwrite in place so the close price tracks the live trade stream.
    """

    def __init__(self, capacity: int = 1024):
        self.capacity = capacity
        self._data: dict[str, deque[Kline]] = {}
        self._lock = asyncio.Lock()
        self._cond = asyncio.Condition()  # notified on every upsert

    async def upsert(self, symbol: str, k: Kline) -> None:
        async with self._lock:
            buf = self._data.setdefault(symbol, deque(maxlen=self.capacity))
            if buf and buf[-1].open_time == k.open_time:
                buf[-1] = k          # same candle ticking
            else:
                buf.append(k)        # new candle
        async with self._cond:
            self._cond.notify_all()  # wake any /api/stream waiters

    async def wait_for_update(self, timeout: float | None = None) -> None:
        """Block until the next upsert, or until `timeout` seconds elapse."""
        async with self._cond:
            try:
                await asyncio.wait_for(self._cond.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass

    async def seed(self, symbol: str, klines: list[Kline]) -> None:
        """Bulk-load historical candles (oldest -> newest)."""
        async with self._lock:
            buf = deque(klines[-self.capacity:], maxlen=self.capacity)
            self._data[symbol] = buf

    async def closes(self, symbol: str, n: int | None = None) -> list[float]:
        async with self._lock:
            buf = self._data.get(symbol)
            if not buf:
                return []
            vals = [k.close for k in buf]
            return vals[-n:] if n else vals

    async def snapshot(self, symbol: str, n: int | None = None) -> list[dict]:
        async with self._lock:
            buf = self._data.get(symbol)
            if not buf:
                return []
            items = list(buf)[-n:] if n else list(buf)
            return [k.as_dict() for k in items]

    def symbols(self) -> list[str]:
        return list(self._data.keys())
