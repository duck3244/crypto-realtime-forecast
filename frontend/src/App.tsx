import { useEffect, useRef, useState } from "react";

type Candle = {
  open_time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  closed: boolean;
};

type Forecast = {
  symbol: string;
  last_price: number;
  q10: number[];
  q50: number[];
  q90: number[];
  direction: "up" | "down" | "flat";
  expected_return: number;
  latency_ms: number;
};

const SYMBOLS = ["BTCUSDT", "ETHUSDT"];
const MODELS = ["chronos_bolt", "naive", "arima"];

export default function App() {
  const [symbol, setSymbol] = useState("BTCUSDT");
  const [model, setModel] = useState("chronos_bolt");
  const [horizon, setHorizon] = useState(12);
  const [history, setHistory] = useState<Candle[]>([]);
  const [forecast, setForecast] = useState<Forecast | null>(null);
  const [stages, setStages] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  // Initial history + live WebSocket on symbol change.
  useEffect(() => {
    setForecast(null);
    fetch(`/api/history?symbol=${symbol}&n=200`)
      .then((r) => r.json())
      .then((d) => setHistory(d.candles ?? []));

    const ws = new WebSocket(
      `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/stream?symbol=${symbol}`
    );
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "candle") {
        setHistory((prev) => {
          const next = [...prev];
          const c: Candle = msg.candle;
          if (next.length && next[next.length - 1].open_time === c.open_time) {
            next[next.length - 1] = c;
          } else {
            next.push(c);
            if (next.length > 200) next.shift();
          }
          return next;
        });
      }
    };
    wsRef.current = ws;
    return () => ws.close();
  }, [symbol]);

  function runPredict() {
    setBusy(true);
    setStages([]);
    setForecast(null);
    const es = new EventSource(
      `/api/predict?symbol=${symbol}&model=${model}&horizon=${horizon}`
    );
    let done = false; // guard: native onerror also fires on normal stream close
    es.addEventListener("stage", (e) =>
      setStages((s) => [...s, (JSON.parse((e as MessageEvent).data).step as string)])
    );
    es.addEventListener("result", (e) => {
      done = true;
      setForecast(JSON.parse((e as MessageEvent).data));
      setBusy(false);
      es.close();
    });
    es.addEventListener("error", () => {
      if (done) return; // result already handled — ignore the close-triggered error
      done = true;
      setBusy(false);
      es.close();
    });
  }

  const last = history.at(-1)?.close;
  const dirColor =
    forecast?.direction === "up"
      ? "text-emerald-400"
      : forecast?.direction === "down"
      ? "text-rose-400"
      : "text-slate-400";

  return (
    <div className="min-h-screen p-6 max-w-5xl mx-auto">
      <h1 className="text-2xl font-bold mb-1">📈 Crypto Realtime Forecast</h1>
      <p className="text-slate-400 text-sm mb-6">
        Binance 라이브 1분봉 · Chronos-Bolt zero-shot 예측 · 투자 자문 아님
      </p>

      <div className="flex flex-wrap gap-3 items-end mb-6">
        <label className="text-sm">
          <span className="block text-slate-400 mb-1">심볼</span>
          <select
            className="bg-slate-800 rounded px-3 py-2"
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
          >
            {SYMBOLS.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-slate-400 mb-1">모델</span>
          <select
            className="bg-slate-800 rounded px-3 py-2"
            value={model}
            onChange={(e) => setModel(e.target.value)}
          >
            {MODELS.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="block text-slate-400 mb-1">horizon</span>
          <input
            type="number"
            min={1}
            max={64}
            className="bg-slate-800 rounded px-3 py-2 w-24"
            value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}
          />
        </label>
        <button
          onClick={runPredict}
          disabled={busy}
          className="bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 rounded px-4 py-2"
        >
          {busy ? "예측 중…" : "예측 실행"}
        </button>
        {last && (
          <div className="ml-auto text-right">
            <div className="text-slate-400 text-xs">현재가</div>
            <div className="text-xl font-mono">{last.toLocaleString()}</div>
          </div>
        )}
      </div>

      <Chart history={history} forecast={forecast} />

      <div className="grid md:grid-cols-2 gap-4 mt-6">
        <div className="bg-slate-900 rounded p-4">
          <div className="text-slate-400 text-xs mb-2">추론 진행 (SSE)</div>
          <ul className="text-sm font-mono space-y-1">
            {stages.map((s, i) => (
              <li key={i}>▸ {s}</li>
            ))}
            {!stages.length && <li className="text-slate-600">아직 없음</li>}
          </ul>
        </div>
        <div className="bg-slate-900 rounded p-4">
          <div className="text-slate-400 text-xs mb-2">예측 결과</div>
          {forecast ? (
            <div className="space-y-1 text-sm">
              <div>
                방향:{" "}
                <span className={`font-bold ${dirColor}`}>
                  {forecast.direction.toUpperCase()}
                </span>
              </div>
              <div>예상 수익률 (h): {(forecast.expected_return * 100).toFixed(3)}%</div>
              <div>
                {horizon}-step 후 q50: {forecast.q50.at(-1)?.toLocaleString()}{" "}
                <span className="text-slate-500">
                  [{forecast.q10.at(-1)?.toLocaleString()} ~{" "}
                  {forecast.q90.at(-1)?.toLocaleString()}]
                </span>
              </div>
              <div className="text-slate-500">추론 {forecast.latency_ms} ms</div>
            </div>
          ) : (
            <div className="text-slate-600 text-sm">예측을 실행하세요</div>
          )}
        </div>
      </div>
    </div>
  );
}

/** Minimal dependency-free SVG chart: history line + forecast q10–q90 band. */
function Chart({
  history,
  forecast,
}: {
  history: Candle[];
  forecast: Forecast | null;
}) {
  const W = 920;
  const H = 320;
  const pad = 40;
  const hist = history.map((c) => c.close);
  const fc = forecast?.q50 ?? [];
  const lo = forecast?.q10 ?? [];
  const hi = forecast?.q90 ?? [];
  const all = [...hist, ...fc, ...lo, ...hi];
  if (all.length < 2) {
    return (
      <div className="bg-slate-900 rounded h-[320px] grid place-items-center text-slate-600">
        데이터 로딩 중…
      </div>
    );
  }
  const min = Math.min(...all);
  const max = Math.max(...all);
  const n = hist.length + fc.length;
  const x = (i: number) => pad + (i * (W - 2 * pad)) / (n - 1);
  const y = (v: number) => H - pad - ((v - min) * (H - 2 * pad)) / (max - min || 1);

  const histPath = hist.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" ");
  const fcPath = fc
    .map((v, i) => `${i ? "L" : "M"}${x(hist.length - 1 + i)},${y(v)}`)
    .join(" ");
  const band =
    hi.length && lo.length
      ? hi.map((v, i) => `${i ? "L" : "M"}${x(hist.length - 1 + i)},${y(v)}`).join(" ") +
        " " +
        lo
          .map((v, i) => `L${x(hist.length - 1 + (lo.length - 1 - i))},${y(lo[lo.length - 1 - i])}`)
          .join(" ") +
        " Z"
      : "";

  return (
    <div className="bg-slate-900 rounded p-2">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full">
        {band && <path d={band} fill="rgba(99,102,241,0.18)" />}
        <path d={histPath} fill="none" stroke="#94a3b8" strokeWidth={1.5} />
        {fcPath && <path d={fcPath} fill="none" stroke="#818cf8" strokeWidth={2} strokeDasharray="4 3" />}
      </svg>
    </div>
  );
}
