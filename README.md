# crypto-realtime-forecast

Binance 라이브 1분봉을 **WebSocket으로 실시간 수집**하고, **Chronos-Bolt** zero-shot
모델로 단기 가격 경로(quantile 밴드 + 방향성)를 예측해 브라우저 대시보드에 띄우는
풀스택 프로젝트. FastAPI + React, 캔들은 WebSocket으로 push하고 추론 단계는 SSE로
라이브 스트리밍한다.

> ⚠️ **투자 자문이 아닙니다.** 가격 "한 점"을 맞히는 도구가 아니라, 불확실성 구간과
> 단기 방향 확률을 보여주고 **random-walk 베이스라인 대비** 모델을 정직하게 평가하는
> 교육·연구용 프로젝트입니다.

![대시보드 데모](demo.png)

> 우측 끝의 부채꼴 영역이 q10–q90 밴드다. horizon이 길어질수록 불확실성이 누적돼
> 밴드가 √t 비율로 넓어진다(아래 [예측 밴드](#예측-밴드)).

---

## 왜 만들었나

`tsfm-zeroshot-forecast`(#20)에서 검증한 시계열 파운데이션 모델을 **오프라인 벤치마크에서
실시간 시스템으로** 끌고 나온다. 신규 가치는 예측 모델 자체가 아니라 파이프라인:
키 없이 붙는 라이브 피드 → 인메모리 버퍼 → ms급 GPU 추론 → 라이브 차트.

- **키 불필요 실시간 피드** — Binance public WebSocket(`@kline_1m`), 24/7.
- **경량 추론** — Chronos-Bolt(~48M) < 2GB VRAM, RTX 4060 8GB에서 여유(추론 ~0.3s).
- **정직한 밴드** — step별 분위수에서 log-return 경로를 몬테카를로로 뽑아 **경로 단위**
  q10/q50/q90을 계산 → 밴드가 horizon에 따라 제대로 넓어진다.
- **정직한 평가** — naive·ARIMA 베이스라인과 walk-forward 백테스트 동시 제공.
- **라이브 UI** — WS로 캔들 push, SSE로 추론 진행 단계, 의존성 없는 SVG 차트.

## 빠른 시작

> 새 conda 환경을 만들지 말고 기존 **`py311_pt`** 에 설치한다.

```bash
conda activate py311_pt
cd crypto-realtime-forecast/backend
pip install -r requirements.txt

# 1) 스모크: 라이브 캔들이 REST로 들어오는지
python ../smoke/smoke_backfill.py

# 2) 스모크: Chronos-Bolt가 GPU에서 밴드를 내는지 (첫 실행 시 모델 다운로드)
python ../smoke/smoke_chronos.py

# 3) 정직성 체크: 모델이 naive를 이기는지 walk-forward 백테스트
python ../smoke/backtest_walkforward.py --symbol BTCUSDT --horizon 12 --folds 20

# 4) API + 라이브 인제스터 기동
python main.py serve            # http://localhost:8000
```

프론트엔드:

```bash
cd crypto-realtime-forecast/frontend
npm install
npm run dev                     # http://localhost:5173 (/api → :8000 프록시)
```

두 서버를 띄운 뒤 브라우저에서 **http://localhost:5173** 으로 접속하면 위 데모 화면이 뜬다.

CLI 단발 예측:

```bash
python main.py predict --symbol ETHUSDT --model chronos_bolt --horizon 12
python main.py predict --symbol ETHUSDT --model naive          # 베이스라인 비교
```

오프라인 단위 테스트(네트워크·GPU 불필요):

```bash
cd crypto-realtime-forecast/backend
pytest tests/                   # 버퍼 · 베이스라인 · Chronos MC 밴드 로직
```

## 대시보드

데모 화면의 각 영역:

- **심볼 / 모델 / horizon** — 예측 대상과 모델(`chronos_bolt` · `naive` · `arima`),
  몇 스텝 앞을 볼지 선택. **현재가**는 라이브 캔들에서 갱신된다.
- **차트** — 회색 실선은 최근 종가, 우측 점선이 q50 경로, 그 주위 음영이 q10–q90 밴드.
- **추론 진행 (SSE)** — `loading_context → inferring` 단계를 SSE로 실시간 표시.
- **예측 결과** — 방향(UP/DOWN/FLAT), horizon 누적 예상 수익률, h-step 후 q50와 밴드,
  추론 지연(ms).

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태 + 설정된 심볼/모델/기본값 |
| GET | `/api/history?symbol=BTCUSDT&n=300` | 최근 캔들(초기 렌더용, `1 ≤ n ≤ 1024`) |
| WS | `/api/stream?symbol=BTCUSDT` | 캔들 갱신 실시간 push(이벤트 기반) |
| GET | `/api/predict?symbol=&model=&horizon=` | SSE: `stage` 이벤트 + `result`(또는 `error`) |

`model`·`horizon`을 생략하면 `config.yaml`의 기본값을 쓴다. `horizon`은 `1 ≤ h ≤ 64`.

## 모델 & 예측 밴드

가격은 비정상(non-stationary)이라 모델에 **log-return**을 입력하고 결과를 가격 경로로
복원한다.

### 예측 밴드

Chronos-Bolt는 샘플 모델이 아니라 step별 9분위수(`[0.1..0.9]`)를 직접 낸다. 이를 그대로
누적합하면 경로 단위 분위수가 아니라 밴드가 왜곡되므로, 다음처럼 처리한다:

1. 각 step의 분위수를 **역CDF**(꼬리는 edge-slope 외삽)로 보고 log-return을 N=1000개 샘플링
2. 샘플별로 누적합 → `exp`로 가격 경로 복원
3. 경로들에서 **경로 단위** q10/q50/q90을 취해 밴드 산출

덕분에 불확실성이 compound되어 밴드가 horizon에 따라 ~√t로 넓어진다(데모의 부채꼴).
단, step 간 독립을 가정하므로 시계열 상관은 반영하지 않는 정직한 근사다.

### 베이스라인

- **naive** — random-walk(다음 값 = 현재 값). 가격 레벨에서 이기기 매우 어려운 기준선.
- **arima** — 고전 통계 베이스라인(`forecast.arima_order` 로 `(p,d,q)` 조정).

`backtest_walkforward.py` 로 look-ahead 없이 MAE·방향 적중률을 비교한다.

## 설정

`backend/configs/config.yaml` (serve·CLI 모두에 반영됨):

```yaml
symbols: [BTCUSDT, ETHUSDT]
interval: "1m"               # 1m, 5m, 15m, 1h, ...
buffer_capacity: 1024        # 심볼당 메모리에 유지할 캔들 수
forecast:
  default_model: chronos_bolt   # chronos_bolt | naive | arima
  default_horizon: 12           # 스텝 수
  chronos_repo: amazon/chronos-bolt-small
  arima_order: [2, 1, 2]        # ARIMA (p, d, q)
```

배포 시 CORS는 `CORS_ORIGINS="https://your.app"` 환경변수로 좁힐 수 있다(기본은 데모용 `*`).

## 구조

```
backend/   FastAPI + 인제스터 + 버퍼 + 모델 (src/), CLI (main.py), 테스트 (tests/)
frontend/  React + Vite + Tailwind 라이브 대시보드
smoke/     백필 · Chronos · walk-forward 백테스트
docs/      ARCHITECTURE.md · UML.md
```

설계·한계는 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
UML(클래스·컴포넌트·시퀀스 다이어그램)은 [docs/UML.md](docs/UML.md) 참고.

## 확장 아이디어

- 주식 확장: Finnhub WebSocket 어댑터 추가(장중시간·무료 한도 주의).
- 영속성: ring buffer → QuestDB/Parquet, 과거 백테스트 대량화.
- 멀티변량: 거래량·펀딩비를 covariate로 Chronos-2 전환.
- 거래비용·슬리피지 반영한 페이퍼 트레이딩 백테스트.
