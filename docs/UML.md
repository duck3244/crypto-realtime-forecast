# UML

`crypto-realtime-forecast`의 구조를 UML(Mermaid)로 정리한다. GitHub·VS Code(Markdown
Preview Mermaid 지원) 등에서 렌더링된다. 설계 의도·데이터 흐름 설명은
[ARCHITECTURE.md](ARCHITECTURE.md)를 함께 참고.

- [1. 컴포넌트 다이어그램](#1-컴포넌트-다이어그램)
- [2. 클래스 다이어그램](#2-클래스-다이어그램)
- [3. 시퀀스: 서버 기동(lifespan)](#3-시퀀스-서버-기동lifespan)
- [4. 시퀀스: 라이브 캔들 스트림(WebSocket)](#4-시퀀스-라이브-캔들-스트림websocket)
- [5. 시퀀스: 예측(SSE /api/predict)](#5-시퀀스-예측sse-apipredict)
- [6. 상태: 인제스터 재연결](#6-상태-인제스터-재연결)

---

## 1. 컴포넌트 다이어그램

시스템 전체의 모듈·외부 의존성·런타임 경계.

```mermaid
flowchart TB
    subgraph ext["외부 (Binance public, 키 불필요)"]
        WS_SRC["WS  stream.binance.com<br/>@kline_&lt;interval&gt;"]
        REST_SRC["REST  api.binance.com<br/>/api/v3/klines"]
    end

    subgraph fe["frontend (React + Vite, :5173)"]
        APP["App.tsx<br/>· 심볼/모델/horizon 선택<br/>· 라이브 차트 + 밴드"]
        CHART["Chart (SVG)"]
        APP --> CHART
    end

    subgraph be["backend (FastAPI + uvicorn, :8000)"]
        MAIN["main.py (CLI)<br/>serve / backfill / predict"]
        SERVER["api/server.py<br/>configure · lifespan · 엔드포인트"]
        BUF["buffer.py<br/>KlineBuffer (async ring buffer)"]
        ING["data/binance_ws.py<br/>run_ingestor"]
        BACK["data/backfill.py<br/>fetch_klines"]
        DISP["models/__init__.py<br/>forecast() 디스패치"]
        CB["models/chronos_bolt.py<br/>Chronos-Bolt + MC 밴드"]
        BL["models/baselines.py<br/>naive / ARIMA"]
    end

    GPU["GPU / Chronos-Bolt<br/>(~48M, &lt;2GB VRAM)"]

    MAIN -->|configure + uvicorn.run| SERVER
    SERVER -->|lifespan 시작| ING
    SERVER -->|lifespan seed| BACK
    SERVER -->|read closes/snapshot| BUF
    SERVER -->|forecast| DISP
    ING -->|upsert| BUF
    BACK -->|seed| BUF
    BACK -->|httpx GET| REST_SRC
    ING -->|websockets recv| WS_SRC
    DISP --> CB
    DISP --> BL
    CB --> GPU

    APP -->|"GET /api/history"| SERVER
    APP -->|"WS /api/stream"| SERVER
    APP -->|"GET /api/predict (SSE)"| SERVER
    fe -.->|"Vite /api 프록시"| be
```

---

## 2. 클래스 다이어그램

도메인 타입(`Kline`)과 async 버퍼는 진짜 클래스, 나머지 계층은 함수 모듈이라
`<<module>>` 스테레오타입으로 표현했다.

```mermaid
classDiagram
    class Kline {
        <<dataclass>>
        +int open_time
        +float open
        +float high
        +float low
        +float close
        +float volume
        +bool closed
        +as_dict() dict
    }

    class KlineBuffer {
        +int capacity
        -dict~str,deque~ _data
        -asyncio.Lock _lock
        -asyncio.Condition _cond
        +upsert(symbol, k) None
        +wait_for_update(timeout) None
        +seed(symbol, klines) None
        +closes(symbol, n) list~float~
        +snapshot(symbol, n) list~dict~
        +symbols() list~str~
    }

    class backfill {
        <<module>>
        +REST_BASE
        +fetch_klines(symbol, interval, limit) list~Kline~
        -_row_to_kline(row) Kline
    }

    class binance_ws {
        <<module>>
        +WS_BASE
        +run_ingestor(symbols, interval, buffer, stop) None
        -_build_url(symbols, interval) str
        -_msg_to_kline(k) Kline
    }

    class models {
        <<module>>
        +MODELS
        +forecast(model, closes, horizon) dict
    }

    class chronos_bolt {
        <<module>>
        +DEFAULT_REPO
        +OUTPUT_QUANTILES
        +SAMPLE_LEVELS
        +N_SAMPLES
        -_PIPE
        +load(repo, dtype) Pipeline
        +forecast_price(closes, horizon, repo, n_samples, seed) dict
        -_sample_return_paths(step_q, levels, n, rng) ndarray
    }

    class baselines {
        <<module>>
        +DEFAULT_ARIMA_ORDER
        +forecast_naive(closes, horizon) dict
        +forecast_arima(closes, horizon, order) dict
        -_pack(path_q50, last_price, band) dict
    }

    class server {
        <<module>>
        +SYMBOLS
        +INTERVAL
        +BUFFER_CAPACITY
        +DEFAULT_MODEL
        +DEFAULT_HORIZON
        +buffer
        +app
        +configure(cfg) None
        +lifespan(app)
        +health()
        +history(symbol, n)
        +stream(ws)
        +predict(symbol, model, horizon)
    }

    class main {
        <<module>>
        +cmd_serve(args)
        +cmd_backfill(args)
        +cmd_predict(args)
        -_load_cfg() dict
    }

    KlineBuffer "1" o-- "*" Kline : holds (deque per symbol)
    backfill ..> Kline : creates
    binance_ws ..> Kline : creates
    binance_ws ..> KlineBuffer : upsert
    backfill ..> KlineBuffer : seed
    server ..> KlineBuffer : owns / reads
    server ..> binance_ws : run_ingestor
    server ..> backfill : fetch_klines
    server ..> models : forecast
    models ..> chronos_bolt : dispatch
    models ..> baselines : dispatch
    main ..> server : configure + serve
    main ..> backfill : backfill/predict
    main ..> models : predict
```

---

## 3. 시퀀스: 서버 기동(lifespan)

`main.py serve` → `configure(cfg)` → uvicorn → lifespan에서 히스토리 시드 후 인제스터 시작.

```mermaid
sequenceDiagram
    actor User
    participant Main as main.py
    participant Server as api/server
    participant Uvicorn as uvicorn
    participant Backfill as data/backfill
    participant REST as Binance REST
    participant Buffer as KlineBuffer
    participant Ing as binance_ws.run_ingestor
    participant WS as Binance WS

    User->>Main: python main.py serve
    Main->>Main: _load_cfg() (config.yaml)
    Main->>Server: configure(cfg)
    Note over Server: SYMBOLS·INTERVAL·BUFFER_CAPACITY<br/>DEFAULT_MODEL·HORIZON·chronos_repo·arima_order 적용<br/>buffer 재생성
    Main->>Uvicorn: uvicorn.run(app)
    Uvicorn->>Server: lifespan() 진입
    loop 각 symbol
        Server->>Backfill: fetch_klines(sym, interval, 500)
        Backfill->>REST: GET /api/v3/klines
        REST-->>Backfill: rows
        Backfill-->>Server: list[Kline]
        Server->>Buffer: seed(sym, klines)
    end
    Server->>Ing: create_task(run_ingestor(..., stop))
    Ing->>WS: connect(@kline streams)
    Note over Server,Ing: yield — 앱이 요청 처리 시작
```

---

## 4. 시퀀스: 라이브 캔들 스트림(WebSocket)

인제스터가 `upsert` 시 `Condition.notify_all`로 스트림 핸들러를 깨운다(폴링 아님).

```mermaid
sequenceDiagram
    participant WS as Binance WS
    participant Ing as run_ingestor
    participant Buffer as KlineBuffer
    participant Stream as server.stream (WS handler)
    participant FE as App.tsx

    FE->>Stream: WS /api/stream?symbol=BTCUSDT
    Stream->>Stream: accept()

    par 인제스트 루프
        WS-->>Ing: kline 메시지
        Ing->>Buffer: upsert(symbol, Kline)
        Buffer->>Buffer: _cond.notify_all()
    and 스트림 루프
        Stream->>Buffer: snapshot(symbol, 1)
        alt 마지막 전송과 다름
            Stream-->>FE: {type:candle, candle:{...}}
            FE->>FE: 차트의 마지막 봉 갱신/추가
        end
        Stream->>Buffer: wait_for_update(timeout=30)
        Note over Stream,Buffer: 다음 upsert까지 대기<br/>(30s 캡 = keepalive 재확인)
    end

    FE-->>Stream: 연결 종료
    Note over Stream: WebSocketDisconnect → return
```

---

## 5. 시퀀스: 예측(SSE /api/predict)

`stage` 이벤트로 진행 단계를 스트리밍하고, GPU 블로킹 추론은 `asyncio.to_thread`로 오프로드.

```mermaid
sequenceDiagram
    participant FE as App.tsx (EventSource)
    participant Pred as server.predict
    participant Buffer as KlineBuffer
    participant Disp as models.forecast
    participant CB as chronos_bolt
    participant GPU as Chronos-Bolt

    FE->>Pred: GET /api/predict?symbol&model&horizon (SSE)
    Note over Pred: model/horizon 미지정 시<br/>DEFAULT_MODEL/HORIZON 적용
    Pred-->>FE: event: stage {loading_context}
    Pred->>Buffer: closes(symbol)
    Buffer-->>Pred: list[float]
    alt len(closes) < 32
        Pred-->>FE: event: error {not enough data}
    else 충분
        Pred-->>FE: event: stage {inferring, points, horizon}
        Pred->>Disp: to_thread(forecast, model, closes, horizon)
        alt model == chronos_bolt
            Disp->>CB: forecast_price(closes, horizon)
            CB->>GPU: predict_quantiles (9 levels)
            GPU-->>CB: per-step 분위수
            CB->>CB: _sample_return_paths → cumsum → 가격경로<br/>→ 경로 단위 q10/q50/q90 (MC 밴드)
            CB-->>Disp: dict
        else naive / arima
            Disp->>Disp: baselines.forecast_*
        end
        Disp-->>Pred: result dict
        Pred-->>FE: event: result {q10,q50,q90,direction,...}
        FE->>FE: 밴드 + q50 경로 렌더
    end
```

---

## 6. 상태: 인제스터 재연결

`run_ingestor`의 연결 수명주기. 지터를 둔 지수 백오프로 재연결, `stop` 시 종료.

```mermaid
stateDiagram-v2
    [*] --> Connecting
    Connecting --> Receiving : connect 성공 (backoff=1)
    Connecting --> Backoff : 연결 실패
    Receiving --> Receiving : kline → buffer.upsert
    Receiving --> Reconnect : recv 타임아웃(60s)
    Reconnect --> Connecting
    Receiving --> Backoff : 예외 (드롭)
    Backoff --> Connecting : sleep(backoff + jitter), backoff = min(backoff*2, 30)
    Receiving --> [*] : stop.is_set()
    Backoff --> [*] : stop.is_set()
    Connecting --> [*] : lifespan 종료 시 task.cancel()
```

---

> 다이어그램은 코드 구조를 따라간다. 시그니처/엔드포인트가 바뀌면 이 문서도 함께 갱신할 것.
