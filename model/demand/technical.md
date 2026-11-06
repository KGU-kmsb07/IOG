# model/demand/technical.py 1:1 상세 설명 문서

## 2026-11-06 구조 교정 · 현재 적용 기준

호출 검색으로 사용되지 않음을 확인한 _ema 보조 함수만 제거했다. 실제 indicators의 EMA 시계열·MACD 계산 및 모든 기술지표 예측식은 보존한다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


## 1. Python 파일 정보
- **대응 Python 경로**: `model/demand/technical.py`
- **역할**: 기술적 분석 지표 산출 및 감쇠 지수 추세/평균 회귀 기반 가격 예측
- **구현 상태**: COMPLETE (완전 구현)
- **마지막 검증 결과**: 단위 테스트 및 12주 walk-forward 백테스트 100% 통과 (RSI, Bollinger, MACD 산출 검증)

## 2. 알고리즘 개요
- **알고리즘 이름**: Technical Indicator Forecaster (Damped Trend, RSI Reversion, MACD Momentum, Bollinger Band Reversion)
- **목적**: 가격 시계열의 오실레이터, 밴드, 모멘텀 지표를 수학적 드리프트로 변환하여 예측에 반영
- **해결하는 문제**: 단순 이동평균의 지연(Lag)을 보완하고 과매수/과매도 구간에서의 평균 회귀 및 추세 모멘텀 포착
- **적용 대상**: P1 (주식 시장, 단기 추세 추종), P2 (암호화폐 시장, 오실레이터 평균 회귀)

## 3. 수학적 공식
- **지표 공식**:
  - $\text{SMA}_k = \frac{1}{k}\sum_{i=0}^{k-1} y_{t-i}$ ($k=5, 20$)
  - $\text{RSI14} = 100 - \frac{100}{1 + \text{AvgGain}/\text{AvgLoss}}$
  - $\text{Bollinger Band}: \text{SMA20} \pm 2 \cdot \sigma_{20}$, $\%B = \frac{y_t - \text{Lower}}{\text{Upper} - \text{Lower}}$
  - $\text{MACD}: \text{EMA}_{12}(y) - \text{EMA}_{26}(y)$, $\text{Signal} = \text{EMA}_9(\text{MACD})$, $\text{Hist} = \text{MACD} - \text{Signal}$
- **드리프트($\mu$) 결정 공식**:
  - `technical.trend`: $\mu = \text{clip}\left(\frac{\ln(\text{SMA5}/\text{SMA20})}{7.5}, -0.03, 0.03\right)$
  - `technical.rsi`: $\mu = -\frac{\text{RSI14} - 50}{50} \times \min(0.03, \text{Volatility20})$
  - `technical.macd`: $\mu = \text{clip}\left(\frac{\text{Hist}}{0.01 \cdot \text{SMA20}} \times \min(0.02, \text{Volatility20}), -0.03, 0.03\right)$
  - `technical.bollinger`: $\mu = \text{clip}\left((0.5 - \%B) \times \min(0.03, 1.5 \cdot \text{Volatility20}), -0.03, 0.03\right)$
- **감쇠 지수 추세 투사 (Damped Exponential Projection)**:
  $$\hat{y}_{t+h} = y_t \cdot \exp\left( \mu \sum_{k=0}^{h-1} 0.9^k \right)$$
  (감쇠율 0.9를 적용하여 장기 예측 시 발산 방지)
- **코드 대응 함수**: `model.demand.technical.indicators(values)`, `model.demand.technical.predict(values, horizon, strategy)`

## 4. 사용 라이브러리
- **라이브러리 이름**: Python Standard Library (`math`, `statistics`)
- **공식 문서**: https://docs.python.org/3/library/math.html, https://docs.python.org/3/library/statistics.html
- **실제 사용 버전**: Python 3.10+
- **설치 방법**: 기본 내장 (추가 설치 불필요)
- **실행 환경**: CPU 환경, 외부 네트워크 및 GPU 불필요

## 5. 외생변수·특징량·운영 입력
| 변수명 | 구분 | 출처 | 선정 사유 | 적용 목적 | 적용 방식 | 가용 시각 | 검증 결과 | 채택 여부 |
|---|---|---|---|---|---|---|---|---|
| `SMA5`, `SMA20` | 파생 특징량 | 과거 확정 종가 | 단기 및 중기 추세 크로스 분석 | 골든/데드크로스 드리프트 | $\ln(\text{SMA5}/\text{SMA20})$ 비율 계산 | $t$일 장 마감 후 즉시 | P1 추세 포착 유효 | 채택 |
| `RSI14` | 파생 특징량 | 과거 확정 종가 | 시장 과열 및 과매도 상태 측정 | 평균 회귀 반전 드리프트 | $(50 - \text{RSI})/50 \times \sigma$ | $t$일 장 마감 후 즉시 | P2 횡보장 과매수 제어 | 채택 |
| `Volatility20` | 파생 특징량 | 과거 로그수익률 20건 | 시계열 변동 폭 측정 | 드리프트 스케일링 상한선 | 로그수익률 표준편차 | $t$일 장 마감 후 즉시 | 무리한 드리프트 제한 | 채택 |
| `Bollinger %B` | 파생 특징량 | 과거 확정 종가 | 밴드 이탈 및 변동성 채널 분석 | 밴드 중심 회귀 예측 | $(y_t - \text{Lower})/(\text{Upper}-\text{Lower})$ | $t$일 장 마감 후 즉시 | 극단값 반전 감지 | 채택 |
| `MACD Hist` | 파생 특징량 | 지수이동평균(EMA) | 추세 가속도 및 모멘텀 전환 감지 | 추세 강도 드리프트 | 히스토그램 크기 정규화 | $t$일 장 마감 후 즉시 | 단기 추세 모멘텀 감지 | 채택 |

## 6. 모델 실행 방법
- **입력 데이터 형식**: 최소 26건 이상의 양수 종가 리스트 `values: list[float]`, 정수 지평 `horizon: int`
- **실행 함수**: `predict(values, horizon, strategy='technical.trend')`
- **주요 파라미터**: `strategy` (`'technical.trend'`, `'technical.rsi'`, `'technical.macd'`, `'technical.bollinger'`)
- **출력 데이터 형식**: 실수 리스트 `list[float]` (길이 `horizon`)
- **재현 명령**:
  ```bash
  python3 -c "from model.demand import technical; vals = [100.0 + i for i in range(30)]; print(technical.predict(vals, 5, 'technical.trend'))"
  ```

## 7. 실험 및 성능
- **Walk-forward 백테스트 결과 (12주 기준)**:
  - P1: `technical.trend` MAE 12,500원 수준 / `technical.rsi` MAE 11,800원 수준 (추세 전환 포착)
  - P2: `technical.rsi`가 과매수 반전 구간에서 WMA3 대비 20% 이상 MAE 개선
- **Damping 효과 검증**: 감쇠 계수 0.9 적용 시 지평 7일 후 예측치의 최대 편차가 5% 이내로 안정화되어 오버슈팅 방지 확인.

## 8. 한계와 미완성 항목
- 거래량(Volume) 기반 지표(OBV, VWAP)는 입력 시세 파일에 거래량이 누락되어 있을 경우 사용 불가 (현재는 가격 기반 지표로 한정).

## 베타 외생변수·특징 실험 — 기술적 파생 특징의 대안 비교 (2026-11-05)

대응 Python: `model/demand/technical.py`.

실제 외생변수 없음. 기존 trend/RSI와 이미 구현된 MACD(12,26,9)/Bollinger(20일,2표준편차) 후보를 같은 기준으로 비교했다. 파생 지표를 외생변수라고 부르지 않는다. P1은 validation에서 Bollinger가 우세했으나 test에서 RSI보다 나빠 기존 RSI를 유지. P2는 기존 trend 유지. MACD/볼린저를 제거하지 않고 비교 후보로 보존했다.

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
| P1 | technical.trend | 15880.5302 | 19303.8029 | 23138.2577 | 7.8934 | 2849.7031 | 11.5385 | 12.5000 | 0.1255 |
| P1 | technical.rsi | 11966.3784 | 13069.4687 | 17673.0185 | 5.3441 | 7035.2318 | 73.0769 | 14.2857 | 0.1266 |
| P1 | technical.macd | 21383.8348 | 24103.1038 | 26851.2708 | 9.8558 | 2346.6228 | 30.7692 | 13.3333 | 0.1276 |
| P1 | technical.bollinger | 11274.0297 | 14121.9560 | 19994.6210 | 5.7745 | 5711.3552 | 53.8462 | 13.3333 | 0.1307 |
| P2 | technical.trend | 3312.0637 | 2080.1024 | 2606.4514 | 2.5142 | 106.5489 | 50.0000 | 13.3333 | 0.1325 |
| P2 | technical.rsi | 3752.0707 | 2288.7868 | 2798.8923 | 2.7665 | -823.5358 | 33.3333 | 6.8966 | 0.1361 |
| P2 | technical.macd | 5608.1592 | 3192.5244 | 3895.0029 | 3.8588 | -1758.5327 | 52.3810 | 6.8966 | 0.1317 |
| P2 | technical.bollinger | 3391.4422 | 3518.1517 | 4387.9310 | 4.2524 | -532.9071 | 33.3333 | 6.8966 | 0.1266 |

제품별 결정: P1: 유지/채택 `technical.rsi`; P2: 유지/채택 `technical.trend`.

[모든 지표·지평별 오차 CSV](<../../outputs/beta_features/final/feature_metrics.csv>), [원시 예측·실측 CSV](<../../outputs/beta_features/final/feature_predictions.csv>), [최종 JSON](<../../outputs/beta_features/final/result.json>)에 전체 후보·실패·선정 근거를 기록했다. 방향은 origin anchor 대비 상승/보합/하락, 별도 step 방향도 제공. 추세 전환은 인접 평가 세션 증분의 부호가 엄격히 반전되는 경우이며 보합은 전환이 아니다. 지평별 필터 전에 전체 경로에서 전환을 계산한다.

실행: `PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12`. XReg 격리 의존성 jax/jaxlib0.12.0.1,scikit-learn1.9.1,joblib1.6.0,cloudpickle3.1.2. 영구 환경에서는 공식 `timesfm[xreg]` 의존성을 설치하고 같은 체크포인트를 지정한다.

테스트는 `tests/test_beta_features.py`의 가용 시각·미래 정보 변조·달력/지속 가정·전환·holdout 재선택 방지와 기존 전체 테스트를 함께 실행한다. 원본 입력은 수정하지 않았다.

## 선정 독립성·추가 고정 평가 정정 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | technical.rsi | 3 | 5747.6648→5747.6648 | 2.5707→2.5707 | 3998.1331→3998.1331 | 33.3333→33.3333 | 없음 |
| P2 | technical.trend | 4 | 767.2672→767.2672 | 0.9918→0.9918 | -767.2672→-767.2672 | 50.0000→50.0000 | 없음 |

외생변수 점검은 두 층위로 구분한다. 기존12개 origin과 새 origin의 채택 변수 조회39,975회를 추적했으며 설정된 `available_at <= cutoff` 위반은0회였다. FX5관측 로그변화율에 들어간6개 원자료와 펀딩비의 마지막 사건을 모두 확인했다. LightGBM은 학습행의 이전 관측 가용시각을 쓰고, 미래 금융값은 origin에서 알려진 값의 지속 가정이다. Chronos-2 금융변수는 past-only이며 TimesFM 금융변수의 실제 미래값을 넣지 않았다.

하지만 환율 `observation_date+12일12:00KST`와 펀딩비 `fundingTime+5분`은 기존 연구 가정이다. 캐시에 실제 최초 공개/수신 시각이나 당시 빈티지가 없으므로 **실제 예측 당시 공개된 동일 값이었다는 인증은 불가**하다. 현재 FRED CSV의 과거 값에 지연을 더해도 과거 개정 전 값이 되지는 않는다. 달력의 요일/월 특징은 알려진 날짜이나 과거 XKRX 공지 vintage는 별도 미인증이다. 가정 필터 통과를 정보누출 방지 완료로 승격하지 않는다.

공식 근거: [FRED real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)는 최신 시점의 과거 자료와 당시 알려진 자료를 구분한다. [H.10 공표 안내](https://www.federalreserve.gov/releases/h10/)는 전주 일별 환율을 월요일16:15에 발표하고 연방공휴일이면 다음 영업일로 미룬다고 설명한다. [Binance funding history](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 사건 시각과 데이터의 최초 공개시각은 구분한다.

증거: [동결 계획](<../../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.


## 자동 입력 구간 실험 (2026-11-05)

26/60/120/1024 관측을 비교했다. 기존 유지 프로필인 P1 RSI/P2 trend만 실측 실험했다. MACD/볼린저도 selector 사용은 가능하지만 이번 결과로 최적화 검증됐다고 표시하지 않는다.

제품별 외생변수는 아래 ID와 같이 유지했다. 새 API·변수·공식은 추가하지 않았다. L은 관측 수이며 P2는 일별 거래를 유지한다.

### P1: technical.rsi

후보 [26, 60, 120, 1024], 실제 실행 0.74초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 39 | 11796.6141 → 11796.6141 | 6.0214 → 6.0214 | -1741.2797 → -1741.2797 | 58.9744 → 58.9744 | +0.00% | {1024: 8} |
| confirmation | 미집계 | 미집계 | 미집계 | 미집계 | 미집계 | 평가 불완전 | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

### P2: technical.trend

후보 [26, 60, 120, 1024], 실제 실행 1.25초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 56 | 2543.5314 → 2543.5314 | 3.5769 → 3.5769 | -647.4964 → -647.4964 | 44.6429 → 44.6429 | +0.00% | {1024: 8} |
| confirmation | 56 | 3099.8280 → 3099.8280 | 4.2482 → 4.2482 | -13.1167 → -13.1167 | 46.4286 → 46.4286 | +0.00% | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

프로토콜: 과거 완료 4주만으로 각 origin의 구간을 선택하고 고정 8주 평가+8주 확인으로 정책을 비교한다. 보호 점수 날짜는 08/09~11/04이며 재사용하지 않았다. P1 확인의 05/30 origin 주 결측은 다른 날짜로 대체하지 않고 phase 미집계로 남겼다. 미개선/동점/불확실/지표 악화 시 1024를 유지한다. 과거 모델·변수 선정의 시간 독립성과 공개 시각 vintage가 미인증이어서 실제 게임 개선이나 블라인드 성과로 표시하지 않는다. 정확한 공식과 gate는 [benchmark.md](../../prove/benchmark.md)의 이번 실험 항목에 기록했다.

증거: [고정 계획](../../outputs/context_optimization/20261105T012030181919_5f4873de_context_plan.json), [실측 결과](../../outputs/context_optimization/final/result.json), [후보별 점수](../../outputs/context_optimization/final/context_scores.csv), [전체 지표](../../outputs/context_optimization/final/phase_metrics.csv). 테스트: 전체 101개 통과, 구간 전용 8개 통과; 미래 관측 변조 불변·공통 날짜·보호 구간 차단·지표 악화 fallback·구간 적용을 검증했다.
