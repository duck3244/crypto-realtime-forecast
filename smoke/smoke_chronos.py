"""Smoke: Chronos-Bolt loads on the GPU and returns a sane quantile band.

    python smoke/smoke_chronos.py

Downloads ~the model on first run. Asserts q10 <= q50 <= q90 and that the
forecast path has the requested length.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from src.data import backfill          # noqa: E402
from src.models import chronos_bolt    # noqa: E402


async def main():
    ks = await backfill.fetch_klines("BTCUSDT", "1m", 400)
    closes = [k.close for k in ks]
    horizon = 12
    r = chronos_bolt.forecast_price(closes, horizon)

    assert len(r["q50"]) == horizon, "wrong horizon length"
    for lo, mid, hi in zip(r["q10"], r["q50"], r["q90"]):
        assert lo <= mid <= hi, f"band not ordered: {lo} {mid} {hi}"
    print(f"OK direction={r['direction']} exp_ret={r['expected_return']} "
          f"latency={r['latency_ms']}ms")
    print(f"   last={closes[-1]} -> q50[-1]={r['q50'][-1]}")


if __name__ == "__main__":
    asyncio.run(main())
    print("smoke_chronos PASSED")
