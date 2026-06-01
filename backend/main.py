"""CLI entry point for crypto-realtime-forecast.

Examples:
    python main.py serve                       # start API + live ingestor
    python main.py backfill --symbol BTCUSDT   # smoke: fetch recent candles
    python main.py predict  --symbol BTCUSDT --model chronos_bolt --horizon 12
"""
from __future__ import annotations
import argparse
import asyncio
from pathlib import Path

import yaml

ROOT = Path(__file__).parent
CFG_PATH = ROOT / "configs" / "config.yaml"


def _load_cfg() -> dict:
    if CFG_PATH.exists():
        with open(CFG_PATH) as f:
            return yaml.safe_load(f) or {}
    return {}


def cmd_serve(args):
    import uvicorn
    from src.api import server

    server.configure(_load_cfg())
    uvicorn.run(server.app, host=args.host, port=args.port)


def cmd_backfill(args):
    from src.data import backfill

    klines = asyncio.run(backfill.fetch_klines(args.symbol, args.interval, args.limit))
    print(f"fetched {len(klines)} candles for {args.symbol} ({args.interval})")
    if klines:
        print(f"  first close: {klines[0].close}  last close: {klines[-1].close}")


def cmd_predict(args):
    from src.data import backfill
    from src import models

    # Honor config-overridden model settings for one-off CLI predictions too.
    fc = _load_cfg().get("forecast", {}) or {}
    if fc.get("chronos_repo"):
        models.chronos_bolt.DEFAULT_REPO = fc["chronos_repo"]
    if fc.get("arima_order"):
        models.baselines.DEFAULT_ARIMA_ORDER = tuple(fc["arima_order"])
    klines = asyncio.run(backfill.fetch_klines(args.symbol, args.interval, args.limit))
    closes = [k.close for k in klines]
    result = models.forecast(args.model, closes, args.horizon)
    print(f"{args.symbol} {args.model} h={args.horizon}")
    print(f"  last={closes[-1]}  dir={result['direction']}  "
          f"exp_ret={result['expected_return']}  latency={result['latency_ms']}ms")
    print(f"  q50 path: {result['q50']}")


def main():
    fc = (_load_cfg().get("forecast", {}) or {})
    default_model = fc.get("default_model", "chronos_bolt")
    default_horizon = fc.get("default_horizon", 12)

    p = argparse.ArgumentParser(prog="crypto-realtime-forecast")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=cmd_serve)

    b = sub.add_parser("backfill")
    b.add_argument("--symbol", default="BTCUSDT")
    b.add_argument("--interval", default="1m")
    b.add_argument("--limit", type=int, default=500)
    b.set_defaults(func=cmd_backfill)

    pr = sub.add_parser("predict")
    pr.add_argument("--symbol", default="BTCUSDT")
    pr.add_argument("--interval", default="1m")
    pr.add_argument("--limit", type=int, default=500)
    pr.add_argument("--model", default=default_model)
    pr.add_argument("--horizon", type=int, default=default_horizon)
    pr.set_defaults(func=cmd_predict)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
