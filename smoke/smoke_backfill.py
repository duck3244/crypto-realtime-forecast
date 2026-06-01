"""Smoke: can we pull live candles from Binance REST (no key)?

    python smoke/smoke_backfill.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from src.data import backfill  # noqa: E402


async def main():
    for sym in ("BTCUSDT", "ETHUSDT"):
        ks = await backfill.fetch_klines(sym, "1m", 100)
        assert len(ks) > 0, f"no candles for {sym}"
        assert ks[-1].close > 0
        print(f"OK {sym}: {len(ks)} candles, last close = {ks[-1].close}")


if __name__ == "__main__":
    asyncio.run(main())
    print("smoke_backfill PASSED")
