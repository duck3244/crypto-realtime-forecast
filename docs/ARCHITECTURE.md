# Architecture

## 데이터 흐름

```
                         ┌─────────────────────────────────────────┐
  Binance public WS ───► │  Ingestor (src/data/binance_ws.py)        │
  <sym>@kline_1m         │   · 자동 재연결(backoff)                    │
                         │   · 메시지 → Kline → buffer.upsert()        │
                         └───────────────┬─────────────────────────┘
                                         ▼
  Binance REST ────────► ┌─────────────────────────────────────────┐
  /api/v3/klines (시드)   │  KlineBuffer (src/buffer.py)              │
                         │   · 심볼별 고정용량 ring buffer             │
                         │   · 단일 open 캔들 in-place 갱신            │
                         └───────┬──────────────────────┬───────────┘
                                 │ closes()             │ snapshot()
                                 ▼                      ▼
            ┌──────────────────────────────┐   ┌──────────────────────┐
            │ Forecaster (src/models/*)     │   │ FastAPI (src/api)     │
            │  · chronos_bolt (quantile)    │   │  WS  /api/stream      │──► React
            │  · naive / arima (baseline)   │   │  SSE /api/predict     │──► React
            │  · log-return → price 재구성   │   │  GET /api/history     │──► React
            └──────────────────────────────┘   └──────────────────────┘
```

## 설계 결정

| 결정 | 이유 |
|---|---|
| **Binance public WS/REST** | API 키 불필요 → 데모/포트폴리오 공개 용이, 24/7 실시간 |
| **In-memory ring buffer** | 실시간 최근 N봉만 필요 → DB 없이 단순·고속. 영속성 필요 시 QuestDB/Parquet로 확장 |
| **log-return 예측 후 가격 재구성** | 원가격은 비정상(non-stationary) → 수익률이 모델에 더 적합, 누적합으로 경로 복원 |
| **Chronos-Bolt (small)** | ~48M, <2GB VRAM, ms급 추론 → per-tick 라이브 추론 가능 (RTX 4060 8GB 여유) |
| **quantile 밴드(q10/q50/q90)** | "가격 한 점"이 아니라 불확실성 구간 + 방향으로 정직하게 표현 |
| **naive/arima 동시 제공** | 모델이 random-walk 베이스라인을 실제로 이기는지 검증 (backtest_walkforward.py) |
| **WS(데이터 push) + SSE(추론 진행)** | 기존 tsfm-zeroshot-forecast 컨벤션과 동일, 진짜 실시간 |
| **asyncio.to_thread 로 추론 오프로드** | GPU 블로킹 호출이 이벤트 루프(=다른 클라 스트림)를 막지 않게 |

## 모듈 맵

| 경로 | 책임 |
|---|---|
| `backend/src/buffer.py` | 심볼별 OHLCV ring buffer (async-safe) |
| `backend/src/data/binance_ws.py` | 라이브 kline WebSocket 인제스터 |
| `backend/src/data/backfill.py` | REST 과거 캔들 시드 |
| `backend/src/models/chronos_bolt.py` | Chronos-Bolt quantile 예측 |
| `backend/src/models/baselines.py` | naive / ARIMA 베이스라인 |
| `backend/src/api/server.py` | FastAPI 엔드포인트 + lifespan 인제스터 관리 |
| `backend/main.py` | CLI (serve / backfill / predict) |
| `smoke/` | 백필·모델·워크포워드 백테스트 스모크 |
| `frontend/src/App.tsx` | 라이브 차트 + 예측 밴드 UI |

## 현실적 한계 (의도적으로 README·UI에 명시)

- 가격 레벨에서 **random-walk(naive)는 매우 강한 베이스라인** — 이를 못 이기면 모델 가치 없음.
- 크립토는 규제·해킹·고래 이동 등 **모델 외 충격**에 지배됨 → 방향성/단기 확률로만 사용.
- 백테스트는 **walk-forward**로 look-ahead bias 회피, 거래비용 가정은 별도 확장 항목.
- **quantile 밴드는 몬테카를로 근사**: Chronos-Bolt는 샘플 모델이 아니라 step별 9분위수
  (`[0.1..0.9]`)를 직접 내므로, 각 step 분위수를 역CDF(꼬리는 edge-slope 외삽)로 보고
  log-return을 N=1000개 샘플링→누적→경로 단위 분위수를 취해 밴드를 만든다. 덕분에 밴드가
  horizon에 따라 정상적으로 넓어진다. 단 **step 간 독립을 가정**하므로(모델은 marginal
  분위수만 제공) 시계열 상관은 반영하지 못한다 — 정확한 joint 법칙이 아닌 정직한 근사다.
