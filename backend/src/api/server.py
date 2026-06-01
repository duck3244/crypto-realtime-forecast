"""FastAPI app: live candle WebSocket + SSE forecast stream + REST history.

Endpoints
---------
GET  /api/health                      -> liveness + configured symbols
GET  /api/history?symbol=BTCUSDT&n=300 -> recent candles (REST, for first paint)
WS   /api/stream?symbol=BTCUSDT       -> pushes each candle update as it ticks
GET  /api/predict?symbol=...&model=...&horizon=...  -> SSE: stage events + result

The ingestor + backfill are started/stopped via the lifespan handler so a single
`uvicorn` process owns the live data feed and the buffer everything reads from.
"""
from __future__ import annotations
import asyncio
import json
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from ..buffer import KlineBuffer
from ..data import backfill, binance_ws
from .. import models

# --- runtime config (overridable via configs/config.yaml in main.py) ----------
SYMBOLS = ["BTCUSDT", "ETHUSDT"]
INTERVAL = "1m"
BUFFER_CAPACITY = 1024
DEFAULT_MODEL = "chronos_bolt"
DEFAULT_HORIZON = 12

buffer = KlineBuffer(capacity=BUFFER_CAPACITY)
_stop = asyncio.Event()
_ingestor_task: asyncio.Task | None = None


def configure(cfg: dict) -> None:
    """Apply a parsed config.yaml to module-level runtime config.

    Call this *before* uvicorn.run so the lifespan handler and endpoints pick up
    the configured symbols, interval, buffer size, and forecast defaults.
    """
    global SYMBOLS, INTERVAL, BUFFER_CAPACITY, DEFAULT_MODEL, DEFAULT_HORIZON, buffer
    SYMBOLS = cfg.get("symbols", SYMBOLS)
    INTERVAL = cfg.get("interval", INTERVAL)
    BUFFER_CAPACITY = cfg.get("buffer_capacity", BUFFER_CAPACITY)
    buffer = KlineBuffer(capacity=BUFFER_CAPACITY)  # recreate at configured size
    fc = cfg.get("forecast", {}) or {}
    DEFAULT_MODEL = fc.get("default_model", DEFAULT_MODEL)
    DEFAULT_HORIZON = fc.get("default_horizon", DEFAULT_HORIZON)
    repo = fc.get("chronos_repo")
    if repo:
        models.chronos_bolt.DEFAULT_REPO = repo
    arima_order = fc.get("arima_order")
    if arima_order:
        models.baselines.DEFAULT_ARIMA_ORDER = tuple(arima_order)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Seed history so forecasts have context before the first live tick.
    for sym in SYMBOLS:
        try:
            klines = await backfill.fetch_klines(sym, INTERVAL, limit=500)
            await buffer.seed(sym, klines)
        except Exception as e:  # network hiccup shouldn't block startup
            print(f"[backfill] {sym} failed: {e}")
    global _ingestor_task
    _stop.clear()
    _ingestor_task = asyncio.create_task(
        binance_ws.run_ingestor(SYMBOLS, INTERVAL, buffer, _stop)
    )
    yield
    _stop.set()
    if _ingestor_task:
        # The ingestor may be parked in `ws.recv()` (up to 60s); cancel so
        # shutdown is immediate instead of leaking a task into the next loop.
        _ingestor_task.cancel()
        try:
            await _ingestor_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="crypto-realtime-forecast", lifespan=lifespan)
# Demo default is wide-open CORS; restrict in production via CORS_ORIGINS
# (comma-separated origins), e.g. CORS_ORIGINS="https://app.example.com".
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",")]
app.add_middleware(
    CORSMiddleware, allow_origins=_cors_origins, allow_methods=["*"], allow_headers=["*"]
)


@app.get("/api/health")
async def health():
    return {"status": "ok", "symbols": SYMBOLS, "interval": INTERVAL,
            "models": list(models.MODELS),
            "default_model": DEFAULT_MODEL, "default_horizon": DEFAULT_HORIZON}


@app.get("/api/history")
async def history(symbol: str = Query("BTCUSDT"), n: int = Query(300, ge=1, le=1024)):
    return {"symbol": symbol.upper(), "candles": await buffer.snapshot(symbol.upper(), n)}


@app.websocket("/api/stream")
async def stream(ws: WebSocket):
    await ws.accept()
    symbol = ws.query_params.get("symbol", "BTCUSDT").upper()
    last_sent = None
    try:
        while True:
            snap = await buffer.snapshot(symbol, 1)
            if snap and snap[0] != last_sent:
                last_sent = snap[0]
                await ws.send_json({"type": "candle", "symbol": symbol, "candle": snap[0]})
            # Event-driven: sleep until the ingestor upserts a candle (30s cap
            # acts as a keepalive re-check), instead of polling every second.
            await buffer.wait_for_update(timeout=30)
    except (WebSocketDisconnect, RuntimeError):
        return


@app.get("/api/predict")
async def predict(
    symbol: str = Query("BTCUSDT"),
    model: str | None = Query(None),
    horizon: int | None = Query(None, ge=1, le=64),
):
    symbol = symbol.upper()
    model = model or DEFAULT_MODEL
    horizon = horizon or DEFAULT_HORIZON

    async def gen():
        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        yield sse("stage", {"step": "loading_context", "model": model})
        closes = await buffer.closes(symbol)
        if len(closes) < 32:
            yield sse("error", {"message": f"not enough data for {symbol} yet"})
            return

        yield sse("stage", {"step": "inferring", "points": len(closes), "horizon": horizon})
        try:
            # Offload the (possibly GPU) blocking call off the event loop.
            result = await asyncio.to_thread(models.forecast, model, closes, horizon)
        except Exception as e:
            yield sse("error", {"message": str(e)})
            return

        result["symbol"] = symbol
        result["last_price"] = round(float(closes[-1]), 2)
        yield sse("result", result)

    return StreamingResponse(gen(), media_type="text/event-stream")
