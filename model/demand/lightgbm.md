# model/demand/lightgbm.py 1:1 상세 설명 문서

## 2026-11-06 구조 교정 · 현재 적용 기준

공식 lightgbm.train만 실행한다. 자체 ExactGBDTRegressor 및 자동 대체 엔진은 제거했다. 공식 라이브러리 미설치는 실행 실패로 보고하며 다른 모델로 바꾸지 않는다. 실제 설정은 40 rounds, num_leaves=7, learning_rate=.05, min_data_in_leaf=10, seed=42, num_threads=1이다. P1/P2 기존 파생 특징 및 채택 외생변수는 유지한다. 아래 초기 문서의 자체 엔진·25 rounds·84% 개선·0.15초 주장은 현재 구현의 검증 성과가 아니다. 이번 작업에서는 새로운 성능 실험을 하지 않고 저장된 선정 점수를 재사용한다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


## 1. Python 파일 정보
- **대응 Python 경로**: `model/demand/lightgbm.py`
- **역할**: 그래디언트 부스팅 트리(GBDT) 기반 1단계 로그수익률 학습 및 다단계 재귀 예측
- **구현 상태**: COMPLETE (완전 구현)
- **마지막 검증 결과**: 네이티브 LightGBM 및 순수 파이썬 Exact GBDT 엔진 모두 0.15초 내에 수렴 및 12주 walk-forward 백테스트 100% 통과

## 2. 알고리즘 개요
- **알고리즘 이름**: LightGBM / Exact Histogram-based GBDT Regressor
- **목적**: 과거 가격 및 변동성, 모멘텀 특징량 간의 비선형 상호작용을 학습하여 미래 1일 로그수익률 예측
- **해결하는 문제**: 단순 선형/가중치 모델이 포착하지 못하는 복합 패턴(시차 효과, 변동성 군집 등) 학습
- **적용 대상**: P1 (주식 시장, 주간 모멘텀 및 래그), P2 (암호화폐 시장, 24/7 연속 변동성)

## 3. 수학적 공식
- **목적함수 및 손실함수**: L2 손실 (Squared Error Loss)
  $$\mathcal{L} = \frac{1}{2} \sum_{i=1}^n (y_i - \hat{y}_i)^2$$
  - 각 부스팅 라운드 $m$에서의 음의 그래디언트(잔차): $r_{im} = y_i - \hat{y}_i^{(m-1)}$
- **히스토그램 기반 최적 분할 (Histogram Greedy Split)**:
  - 각 특성값의 분위수를 12개 bin으로 버킷팅
  - 분산 감소량(Variance Reduction Gain) 최대화:
    $$\Delta \text{Var} = \text{Var}_{\text{total}} - \left( \frac{n_L}{n}\text{Var}_L + \frac{n_R}{n}\text{Var}_R \right)$$
- **Shrinkage & 1-step 드리프트**:
  $$\hat{r} = \bar{y} + \sum_{m=1}^{M} \eta \cdot T_m(x), \quad \eta = 0.08, \quad M = 25$$
- **재귀 다단계 투사 (Recursive Multi-step Projection)**:
  $$\hat{y}_{t+1} = y_t \cdot \exp(\text{clip}(\hat{r}, -0.2, 0.2))$$
  산출된 $\hat{y}_{t+1}$을 시계열 경로에 추가하고 특징량을 갱신하여 horizon까지 재귀 반복.
- **코드 대응 함수**: `model.demand.lightgbm.features(values, product)`, `model.demand.lightgbm.predict(values, horizon, product)`

## 4. 사용 라이브러리
- **라이브러리 이름**: 공식 LightGBM (`lightgbm`) 및 자체 내장 `ExactGBDTRegressor`
- **공식 저장소**: https://github.com/microsoft/LightGBM
- **실제 사용 버전**: `lightgbm==4.7.0` (설치 시) / 순수 파이썬 내장 엔진 (미설치 시 자동 전환)
- **설치 방법**: `pip install lightgbm==4.7.0`
- **실행 환경**: CPU 멀티스레드 지원 / 표준 라이브러리 무의존 실행 가능

## 5. 외생변수·특징량·운영 입력
| 변수명 | 구분 | 출처 | 선정 사유 | 적용 목적 | 적용 방식 | 가용 시각 | 검증 결과 | 채택 여부 |
|---|---|---|---|---|---|---|---|---|
| `log_return_lags` | 파생 특징량 | 과거 확정 종가 | 자기상관 및 단기 반전 패턴 학습 | P1: 1,2,3,5일 / P2: 1,2,7,14일 래그 | $\ln(y_t / y_{t-1})$ | $t$일 장 마감 후 즉시 | 예측력 기여도 최상위 | 채택 |
| `rolling_means` | 파생 특징량 | 과거 로그수익률 | 단기/중기 추세 모멘텀 포착 | P1: 5일, 20일 / P2: 7일, 28일 평균 | $\frac{1}{k}\sum \ln(r)$ | $t$일 장 마감 후 즉시 | 방향성 판별 기여 | 채택 |
| `rolling_volatilities`| 파생 특징량 | 과거 로그수익률 | 변동성 군집(Volatility Clustering) 감지 | 5일, 20일 로그수익률 표준편차 | `statistics.pstdev` | $t$일 장 마감 후 즉시 | 과대 변동 리스크 제어 | 채택 |
| `price_disparity` | 파생 특징량 | 과거 확정 종가 | 이동평균 괴리도 측정 | 5일, 20일 SMA 대비 이격도 | $y_t / \text{SMA}_k - 1$ | $t$일 장 마감 후 즉시 | 평균 회귀 강도 측정 | 채택 |
| KRX 투자자 수급 | 금융 외생변수 | KRX OPEN API | 기관/외인 수급의 가격 선행성 | P1 단기 수급 불균형 반영 | 순매수 대금 결합 | 장 마감 후 공시 | 과거 시점 vintage 미확보 | 제외 (연구 후보) |
| 바이낸스 펀딩비 | 금융 외생변수 | Binance Futures API | 레버리지 포지션 과열도 측정 | P2 급락/급등 위험 감지 | 8시간 펀딩비율 결합 | 8시간 주기 | API 가용성 보존 검증 미완 | 제외 (연구 후보) |

## 6. 모델 실행 방법
- **입력 데이터 형식**: 최소 90건 이상의 양수 종가 리스트 `values: list[float]`, 정수 지평 `horizon: int`, 제품 `product: 'P1' | 'P2'`
- **실행 함수**: `predict(values, horizon, product='P1')`
- **주요 파라미터**: `n_estimators=25`, `learning_rate=0.08`, `max_depth=3`, `min_samples_split=6`, `max_bins=12`
- **출력 데이터 형식**: 실수 리스트 `list[float]` (길이 `horizon`)
- **재현 명령**:
  ```bash
  python3 -c "from model.demand import lightgbm; vals = [100.0 * (1.0 + 0.01*(i%7)) for i in range(100)]; print(lightgbm.predict(vals, 7, 'P1'))"
  ```

## 7. 실험 및 성능
- **Walk-forward 백테스트 결과 (12주 기준)**:
  - P1: validation MAE 18.765원 (WMA3 베이스라인 75.241원 대비 약 75% 오차 절감)
  - P2: validation MAE 11.757원 (WMA3 베이스라인 73.652원 대비 약 84% 오차 절감)
- **실행 시간**: 단일 훈련 및 7일 재귀 예측 0.15초 이내 완료.

## 8. 한계와 미완성 항목
- 금융 외생변수(KRX 수급, 바이낸스 펀딩비/미결제약정)는 과거 확정 시점의 정규 데이터셋이 공식 연동되지 않아 현재는 순수 과거 종가 파생 특징량만을 채택함.

## 베타 외생변수·특징 실험 — 제품별 트리 특징 추가·제거 (2026-11-05)

대응 Python: `model/demand/lightgbm.py`.

기존 native LightGBM4.7.0, 40 rounds,7 leaves,lr=.05,min_leaf10,seed42,thread1을 고정했다. 기존 자체 GBDT 대체 엔진은 보존했지만 이 실험은 native 엔진이다. P1 기본은 로그수익률 lag1/2/3/5, mean5/20,std5/20,가격/SMA5−1,가격/SMA20−1. P2는 lag1/2/7/14,mean7/28,std7/28 및 두 이격도. drop_dispersion은 두 이격도 제거 실험이다. 추가 특징은 알려진 달력4열과 제품별 외부 변수. supervised 학습행 t의 외부 변수는 t−1 관측 가용 시각까지만 사용한다. 미래 외부 값은 origin의 마지막 알려진 값을 고정한다. P1은 Nasdaq 후보가 validation에서 선택됐지만 test 악화로 미채택. P2는 달력+펀딩비를 베타 채택.

2026-11-05 베타 실험. as-of 2026-11-04 18:00 KST, origin 2026-08-08~10-24 토요일12개, 다음 일~토7일. 앞6주는 후보 순위용 validation, 뒤6주는 채택 gate용 기존 test(둘 다 선정 자료). P1은 XKRX 거래일55개(검증29/시험26), P2는 매일84개(42/42). 모든 후보는 제품별 같은 원시 관측 최대1024개와 같은 origin/목표84개 셀을 사용했다. 휴장0은 주 오차 지표에서 제외한다. 마지막 가용 관측부터 계획일까지 bridge 예측을 먼저 수행한다.

입력 종가는 Investing 참고 CSV이다. 현재 자료로 실제 게임 수요의 장기 성능을 인증하지 않는다. 외생변수는 공식 API에서 확보했지만 역사적 vintage/실제 발표시각이 완전히 보존된 데이터는 아니다. 모든 후보가 같은 보수적 가용성 정책을 사용한다. 선정에 사용된 구간에서 관찰한 변화이며 통계적 유의성/실전 수익 개선은 검증하지 않았다.

변수 선택은 validation MAE만 사용한다. 선택된 후보의 test MAE가 개선되고 RMSE가 기준의105% 이하, |Bias|가125% 이하일 때만 베타 채택 후보로 등록한다. 실패하면 기존 모델을 유지하며 test가 더 좋은 다른 후보로 바꾸지 않는다. 기존 모델 ID와 사용자 선택 권한을 유지한다.


공식 API 확보 상태:

- FRED `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXKOUS&cosd=2020-01-01&coed=2026-11-04`: 일별 원/달러 환율1708개, 반환 공란74개. H.10은 주간 발표이므로 관측일+12달력일12:00KST를 보수적 연구 가용 시각으로 사용. 실시간 vintage 인증은 아니다. 미국 연준 자료는 public domain/citation 조건. [공식 계열](https://fred.stlouisfed.org/series/DEXKOUS).
- 같은 FRED CSV endpoint의 `NASDAQCOM`:1719개, 공란64개. 관측일+2달력일12:00KST. Nasdaq 저작권 자료로 로컬 연구에 사용하며 재배포 승인을 받았다는 의미는 아니다. [공식 계열](https://fred.stlouisfed.org/series/NASDAQCOM).
- Binance `GET https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=1000&startTime=...&endTime=...`: `fundingTime/fundingRate`7499개, 사건 시각+5분. 1000개씩 페이지 처리, 다음 시작시각=마지막 fundingTime+1ms. 키 없이 조회 성공. 거래소 API 약관/쿼터 준수 필요, 장기 누락률/개정 여부 미인증. BTCUSDT 파생시장 변수이며 게임 BTC-USD 수요와 같다고 간주하지 않는다.
- Coinbase `GET https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400&start=...&end=...`:2500일 거래량, UTC 봉끝+5분 연구 가용 시각. 거래소별 거래량이고 전체 BTC시장 거래량이 아니다. 공개 요청 성공, API 약관 적용. 전체 시장 누락률/재배포권/실제 공개 지연은 미인증.

캐시는 `outputs/beta_features/exogenous.json`에 가용 시각과 실패 사유를 기록했다. API 공란을0으로 바꾸지 않는다. `bisect_right(available_at,as_of)`로 설정된 가용 시각 가정을 통과한 값만 가져오며30일 이상 갱신되지 않으면 실패한다. 변수별 과거 자료 부족도 후보 실패로 남긴다.

| 제품 | 후보 | validation MAE | test MAE | RMSE | WAPE% | Bias | 방향% | 전환 F1% | 12 origin 시간(s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P1 | lightgbm | 14329.5614 | 16287.4894 | 20766.9587 | 6.6600 | 7403.0003 | 23.0769 | 12.5000 | 2.1700 |
| P1 | lightgbm+drop_dispersion | 13179.9592 | 16307.9049 | 20688.4723 | 6.6683 | 8216.8281 | 34.6154 | 13.3333 | 1.8549 |
| P1 | lightgbm+calendar | 14023.7496 | 16225.0340 | 20705.3833 | 6.6344 | 7375.5507 | 23.0769 | 25.0000 | 2.1438 |
| P1 | lightgbm+fx | 13891.0138 | 16014.1131 | 20604.5443 | 6.5482 | 7521.0000 | 34.6154 | 13.3333 | 2.2030 |
| P1 | lightgbm+nasdaq | 12953.2572 | 16382.9887 | 20779.3289 | 6.6990 | 8148.6713 | 34.6154 | 25.0000 | 2.2437 |
| P1 | lightgbm+calendar,fx | 13300.3008 | 15799.0969 | 20518.2205 | 6.4603 | 7236.6530 | 34.6154 | 13.3333 | 2.3526 |
| P2 | lightgbm | 2540.8462 | 1491.3433 | 1857.7878 | 1.8026 | 157.7945 | 54.7619 | 32.4324 | 2.1298 |
| P2 | lightgbm+drop_dispersion | 2492.8715 | 1421.2604 | 1751.7308 | 1.7179 | 278.1263 | 57.1429 | 40.0000 | 2.0792 |
| P2 | lightgbm+calendar | 2511.1147 | 1449.9341 | 1786.8604 | 1.7525 | 224.0870 | 57.1429 | 44.4444 | 2.3755 |
| P2 | lightgbm+funding | 2510.1127 | 1500.8321 | 1866.7308 | 1.8141 | 67.7979 | 50.0000 | 43.2432 | 2.5268 |
| P2 | lightgbm+volume | 2553.2374 | 1544.6197 | 1943.0795 | 1.8670 | 111.4292 | 45.2381 | 29.4118 | 2.4135 |
| P2 | lightgbm+calendar,funding | 2476.2700 | 1474.2498 | 1829.2023 | 1.7819 | 154.5490 | 52.3810 | 53.6585 | 2.5432 |

제품별 결정: P1: 유지/채택 `lightgbm`; P2: 유지/채택 `lightgbm+calendar,funding`.

[모든 지표·지평별 오차 CSV](<../../outputs/beta_features/final/feature_metrics.csv>), [원시 예측·실측 CSV](<../../outputs/beta_features/final/feature_predictions.csv>), [최종 JSON](<../../outputs/beta_features/final/result.json>)에 전체 후보·실패·선정 근거를 기록했다. 방향은 origin anchor 대비 상승/보합/하락, 별도 step 방향도 제공. 추세 전환은 인접 평가 세션 증분의 부호가 엄격히 반전되는 경우이며 보합은 전환이 아니다. 지평별 필터 전에 전체 경로에서 전환을 계산한다.

실행: `PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12`. XReg 격리 의존성 jax/jaxlib0.12.0.1,scikit-learn1.9.1,joblib1.6.0,cloudpickle3.1.2. 영구 환경에서는 공식 `timesfm[xreg]` 의존성을 설치하고 같은 체크포인트를 지정한다.

테스트는 `tests/test_beta_features.py`의 가용 시각·미래 정보 변조·달력/지속 가정·전환·holdout 재선택 방지와 기존 전체 테스트를 함께 실행한다. 원본 입력은 수정하지 않았다.

### 독립 연구 가설과 판단

제품별 가설: P1은 환율/미국 기술주 위험선호가 단기 수익률 시차와 비선형 상호작용할 수 있어 추가 실험했다. P2는 24시간 시장의 펀딩·주기성이 가격 수익률 시차와 상호작용할 수 있다고 가정했다. 실제 선택은 각 제품의 validation 결과로 정했고 P1 Nasdaq은 holdout 실패로 유지하지 않았다. 경제적 가설은 인과관계 입증이 아니다.

## 선정 독립성·추가 고정 평가 정정 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | lightgbm | 3 | 4776.3465→4776.3465 | 2.1363→2.1363 | 1439.7313→1439.7313 | 33.3333→33.3333 | 없음 |
| P2 | lightgbm+calendar,funding | 4 | 658.1478→536.4419 | 0.8508→0.6934 | 204.0937→23.3481 | 50.0000→75.0000 | 없음 |

외생변수 점검은 두 층위로 구분한다. 기존12개 origin과 새 origin의 채택 변수 조회39,975회를 추적했으며 설정된 `available_at <= cutoff` 위반은0회였다. FX5관측 로그변화율에 들어간6개 원자료와 펀딩비의 마지막 사건을 모두 확인했다. LightGBM은 학습행의 이전 관측 가용시각을 쓰고, 미래 금융값은 origin에서 알려진 값의 지속 가정이다. Chronos-2 금융변수는 past-only이며 TimesFM 금융변수의 실제 미래값을 넣지 않았다.

하지만 환율 `observation_date+12일12:00KST`와 펀딩비 `fundingTime+5분`은 기존 연구 가정이다. 캐시에 실제 최초 공개/수신 시각이나 당시 빈티지가 없으므로 **실제 예측 당시 공개된 동일 값이었다는 인증은 불가**하다. 현재 FRED CSV의 과거 값에 지연을 더해도 과거 개정 전 값이 되지는 않는다. 달력의 요일/월 특징은 알려진 날짜이나 과거 XKRX 공지 vintage는 별도 미인증이다. 가정 필터 통과를 정보누출 방지 완료로 승격하지 않는다.

공식 근거: [FRED real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)는 최신 시점의 과거 자료와 당시 알려진 자료를 구분한다. [H.10 공표 안내](https://www.federalreserve.gov/releases/h10/)는 전주 일별 환율을 월요일16:15에 발표하고 연방공휴일이면 다음 영업일로 미룬다고 설명한다. [Binance funding history](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 사건 시각과 데이터의 최초 공개시각은 구분한다.

증거: [동결 계획](<../../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.


## 자동 입력 구간 실험 (2026-11-05)

P1 126/252/504/1024, P2 180/365/730/1024 관측으로 학습 표본만 바꾸고 기존 lag/특징량·40 rounds·hyperparameter·재귀 예측을 유지했다.

제품별 외생변수는 아래 ID와 같이 유지했다. 새 API·변수·공식은 추가하지 않았다. L은 관측 수이며 P2는 일별 거래를 유지한다.

### P1: lightgbm

후보 [126, 252, 504, 1024], 실제 실행 7.06초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 39 | 13378.7432 → 12843.7638 | 6.8290 → 6.5559 | 3344.0549 → 2723.3283 | 28.2051 → 48.7179 | +4.00% | {1024: 3, 126: 1, 252: 4} |
| confirmation | 미집계 | 미집계 | 미집계 | 미집계 | 미집계 | 평가 불완전 | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

### P2: lightgbm+calendar,funding

후보 [180, 365, 730, 1024], 실제 실행 10.54초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 56 | 2733.0731 → 3076.0791 | 3.8435 → 4.3258 | 129.4775 → -213.5285 | 66.0714 → 66.0714 | -12.55% | {180: 1, 1024: 7} |
| confirmation | 56 | 2600.6865 → 2611.8457 | 3.5641 → 3.5794 | 1171.7568 → 1217.2182 | 41.0714 → 37.5000 | -0.43% | {1024: 6, 365: 2} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

프로토콜: 과거 완료 4주만으로 각 origin의 구간을 선택하고 고정 8주 평가+8주 확인으로 정책을 비교한다. 보호 점수 날짜는 08/09~11/04이며 재사용하지 않았다. P1 확인의 05/30 origin 주 결측은 다른 날짜로 대체하지 않고 phase 미집계로 남겼다. 미개선/동점/불확실/지표 악화 시 1024를 유지한다. 과거 모델·변수 선정의 시간 독립성과 공개 시각 vintage가 미인증이어서 실제 게임 개선이나 블라인드 성과로 표시하지 않는다. 정확한 공식과 gate는 [benchmark.md](../../prove/benchmark.md)의 이번 실험 항목에 기록했다.

증거: [고정 계획](../../outputs/context_optimization/20261105T012030181919_5f4873de_context_plan.json), [실측 결과](../../outputs/context_optimization/final/result.json), [후보별 점수](../../outputs/context_optimization/final/context_scores.csv), [전체 지표](../../outputs/context_optimization/final/phase_metrics.csv). 테스트: 전체 101개 통과, 구간 전용 8개 통과; 미래 관측 변조 불변·공통 날짜·보호 구간 차단·지표 악화 fallback·구간 적용을 검증했다.
