"""Offline tests for the in-memory ring buffer (no network)."""
import asyncio

from src.buffer import Kline, KlineBuffer


def _k(open_time: int, close: float, closed: bool = True) -> Kline:
    return Kline(open_time=open_time, open=close, high=close, low=close,
                 close=close, volume=1.0, closed=closed)


def test_upsert_appends_new_and_overwrites_open_candle():
    async def run():
        buf = KlineBuffer(capacity=10)
        await buf.upsert("BTCUSDT", _k(0, 100.0, closed=False))
        await buf.upsert("BTCUSDT", _k(0, 101.0, closed=False))  # same candle ticking
        await buf.upsert("BTCUSDT", _k(60_000, 102.0))           # new candle
        return await buf.closes("BTCUSDT")
    assert asyncio.run(run()) == [101.0, 102.0]


def test_capacity_evicts_oldest():
    async def run():
        buf = KlineBuffer(capacity=3)
        for i in range(5):
            await buf.upsert("BTCUSDT", _k(i * 60_000, float(i)))
        return await buf.closes("BTCUSDT")
    assert asyncio.run(run()) == [2.0, 3.0, 4.0]


def test_seed_and_snapshot_and_closes_n():
    async def run():
        buf = KlineBuffer(capacity=100)
        await buf.seed("ETHUSDT", [_k(i * 60_000, float(i)) for i in range(50)])
        snap = await buf.snapshot("ETHUSDT", 3)
        closes = await buf.closes("ETHUSDT", 2)
        return snap, closes
    snap, closes = asyncio.run(run())
    assert [s["close"] for s in snap] == [47.0, 48.0, 49.0]
    assert closes == [48.0, 49.0]


def test_empty_symbol_returns_empty():
    async def run():
        buf = KlineBuffer()
        return await buf.closes("NOPE"), await buf.snapshot("NOPE")
    assert asyncio.run(run()) == ([], [])


def test_wait_for_update_times_out_then_wakes_on_upsert():
    async def run():
        buf = KlineBuffer()
        # No upsert -> times out quickly without raising.
        await buf.wait_for_update(timeout=0.05)

        # An upsert wakes a parked waiter.
        async def writer():
            await asyncio.sleep(0.02)
            await buf.upsert("BTCUSDT", _k(0, 1.0))
        woke = asyncio.Event()

        async def waiter():
            await buf.wait_for_update(timeout=2.0)
            woke.set()

        await asyncio.gather(writer(), waiter())
        return woke.is_set()
    assert asyncio.run(run()) is True
