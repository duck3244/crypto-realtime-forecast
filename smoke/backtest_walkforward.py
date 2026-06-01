"""Walk-forward backtest: does Chronos-Bolt actually beat the baselines?

Slides a window over recent history, forecasts `horizon` steps, and scores each
model on (a) MAE of the q50 path vs the realized path and (b) directional hit
rate (did it call up/down correctly over the horizon).

    python smoke/backtest_walkforward.py --symbol BTCUSDT --horizon 12 --folds 20

This is the honesty check for the project: on price level the random-walk
`naive` baseline is extremely strong, so beating it is the real bar. Results are
printed and saved to smoke/backtest_<symbol>.csv.
"""
import argparse
import asyncio
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from src.data import backfill   # noqa: E402
from src import models          # noqa: E402

MODELS = ["chronos_bolt", "naive", "arima"]


async def main(symbol: str, horizon: int, folds: int, context: int):
    ks = await backfill.fetch_klines(symbol, "1m", 1000)
    closes = [k.close for k in ks]
    need = context + horizon
    if len(closes) < need + folds:
        raise SystemExit(f"need >= {need + folds} candles, got {len(closes)}")

    rows = []
    starts = np.linspace(0, len(closes) - need, folds).astype(int)
    for fold, s in enumerate(starts):
        hist = closes[s : s + context]
        actual = closes[s + context : s + context + horizon]
        last = hist[-1]
        up_actual = actual[-1] > last
        for m in MODELS:
            try:
                r = models.forecast(m, hist, horizon)
            except Exception as e:
                print(f"  fold {fold} {m} failed: {e}")
                continue
            q50 = np.asarray(r["q50"])
            mae = float(np.mean(np.abs(q50 - np.asarray(actual))))
            up_pred = r["direction"] == "up"
            rows.append({"fold": fold, "model": m, "mae": mae,
                         "dir_correct": int(up_pred == up_actual)})

    df = pd.DataFrame(rows)
    agg = df.groupby("model").agg(
        mae_mean=("mae", "mean"),
        mae_std=("mae", "std"),
        dir_acc=("dir_correct", "mean"),
    ).round(4)
    print(f"\n{symbol}  horizon={horizon}  folds={folds}  context={context}")
    print(agg.to_string())
    print("\nReminder: dir_acc ~0.50 == coin flip. Beating `naive` on mae_mean is the bar.")

    out = Path(__file__).parent / f"backtest_{symbol}.csv"
    df.to_csv(out, index=False)
    print(f"saved {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--horizon", type=int, default=12)
    p.add_argument("--folds", type=int, default=20)
    p.add_argument("--context", type=int, default=256)
    a = p.parse_args()
    asyncio.run(main(a.symbol, a.horizon, a.folds, a.context))
