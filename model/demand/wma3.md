# model/demand/wma3.py 1:1 상세 설명 문서

## 1. Python 파일 정보
- **대응 Python 경로**: `model/demand/wma3.py`
- **역할**: 시계열 기준선(Baseline) 및 가중이동평균(WMA3) 기반 수요예측
- **구현 상태**: COMPLETE (완전 구현)
- **마지막 검증 결과**: 단위 테스트 및 12주 walk-forward 백테스트 100% 통과 (수작업 계산값 일치 검증 완료)

## 2. 알고리즘 개요
- **알고리즘 이름**: Weighted Moving Average 3 (WMA3), Simple Moving Average (SMA3), Naive
- **목적**: 복잡한 머신러닝/딥러닝 모델과의 공정한 오차 비교를 위한 단변량 해석 가능 기준선 제공
- **해결하는 문제**: 과거 확정 종가 시계열로부터 미래 일정 기간(Horizon) 동안의 일별 수요 예측
- **적용 대상**: P1 (주식 시장, 영업일 세션 기준), P2 (암호화폐 시장, 24/7 일별 기준)

## 3. 수학적 공식
- **Naive 모델**:
  $$\hat{y}_{t+h} = y_t \quad (\forall h \ge 1)$$
- **SMA3 (단순 이동평균 3일)**:
  $$\hat{y}_{t+h} = \frac{y_t + y_{t-1} + y_{t-2}}{3}$$
- **WMA3 (가중 이동평균 3:2:1)**:
  $$\hat{y}_{t+1} = \frac{3y_t + 2y_{t-1} + y_{t-2}}{6}$$
  - **`wma3.fixed` (고정형)**: $t+1$ 시점의 예측치를 미래 모든 지평 $t+h$에 수평 투사($\hat{y}_{t+h} = \hat{y}_{t+1}$)
  - **`wma3.recursive` (재귀형)**: 산출된 예측치 $\hat{y}_{t+1}$을 시계열에 순차 추가하여 다음 시점 예측 창에 재귀 투입
- **코드 대응 함수**: `model.demand.wma3.predict(values, horizon, strategy='wma3.recursive')`

## 4. 사용 라이브러리
- **라이브러리 이름**: Python Standard Library (`math`)
- **공식 문서**: https://docs.python.org/3/library/math.html
- **실제 사용 버전**: Python 3.10+ 표준 라이브러리
- **설치 방법**: 기본 내장 (추가 설치 불필요)
- **실행 환경**: CPU 환경, 외부 네트워크 및 GPU 불필요

## 5. 외생변수·특징량·운영 입력
| 변수명 | 구분 | 출처 | 선정 사유 | 적용 목적 | 적용 방식 | 가용 시각 | 검증 결과 | 채택 여부 |
|---|---|---|---|---|---|---|---|---|
| `values` | 내부 시계열 | 사용자/거래소 확정 종가 | 직전 가격이 미래 수요의 가장 강력한 앵커 | 단기 모멘텀 반영 | 최근 3개 관측 가중합 | $t$일 장 마감 후 즉시 | baseline 기준선 확립 | 채택 |
| `horizon` | 운영 입력 | IOG 계획 기간 (일수) | 계획 수립 지평 설정 | 지평별 예측열 생성 | 반복 루프 크기 | 계획 시점 | 지평 7일 예측 산출 | 채택 |
| 금융 외생변수 | 외생변수 | N/A | 순수 단변량 기준선 유지 목적 | 복잡도 배제 | 미적용 | N/A | 순수 가격 기반 비교군 확립 | 제외 (의도적 배제) |

## 6. 모델 실행 방법
- **입력 데이터 형식**: 유효 양수 부동소수점 리스트 `values: list[float]`, 정수 지평 `horizon: int`
- **실행 함수**: `predict(values, horizon, strategy='wma3.recursive')`
- **주요 파라미터**: `strategy` (`'naive'`, `'sma3'`, `'wma3.fixed'`, `'wma3.recursive'`)
- **출력 데이터 형식**: 실수 리스트 `list[float]` (길이 `horizon`)
- **재현 명령**:
  ```bash
  python3 -c "from model.demand import wma3; print(wma3.predict([100.0, 110.0, 120.0], 3, 'wma3.recursive'))"
  ```

## 7. 실험 및 성능
- **Walk-forward 백테스트 결과 (12주 공통 기준선)**:
  - P1: `naive` MAE 13,275원 / `sma3` MAE 12,063원 / `wma3.fixed` MAE 12,583원 / `wma3.recursive` MAE 12,791원
  - P2: `naive` MAE 2,278원 / `sma3` MAE 2,915원 / `wma3.fixed` MAE 2,715원 / `wma3.recursive` MAE 2,599원
- **수작업 계산 대조**: $[100, 110, 120] \rightarrow \frac{3 \times 120 + 2 \times 110 + 100}{6} = 113.333333$ 완벽 일치.

## 8. 한계와 미완성 항목
- 추세 반전이나 거시경제 충격을 선행 감지하지 못하고 후행(Lag) 반응함.
- 공변량이나 시장 수급 정보가 반영되지 않음 (별도 LightGBM/Chronos 모델에서 보완).

## 베타 외생변수·특징 실험 — WMA3 공식 유지 (2026-11-05)

대응 Python: `model/demand/wma3.py`.

기본 3:2:1 fixed/recursive, Naive, SMA3을 유지했다. WMA3 자체에 외생변수를 넣으면 다른 모델이 되므로 외생변수 미사용. 이번 실험에서는 안정적인 비교 기준으로 사용하고 가중치를 test에 맞춰 재조정하지 않았다.

2026-11-05 베타 실험. as-of 2026-11-04 18:00 KST, origin 2026-08-08~10-24 토요일12개, 다음 일~토7일. 앞6주는 후보 순위용 validation, 뒤6주는 채택 gate용 기존 test(둘 다 선정 자료). P1은 XKRX 거래일55개(검증29/시험26), P2는 매일84개(42/42). 모든 후보는 제품별 같은 원시 관측 최대1024개와 같은 origin/목표84개 셀을 사용했다. 휴장0은 주 오차 지표에서 제외한다. 마지막 가용 관측부터 계획일까지 bridge 예측을 먼저 수행한다.

입력 종가는 Investing 참고 CSV이다. 현재 자료로 실제 게임 수요의 장기 성능을 인증하지 않는다. 외생변수는 공식 API에서 확보했지만 역사적 vintage/실제 발표시각이 완전히 보존된 데이터는 아니다. 모든 후보가 같은 보수적 가용성 정책을 사용한다. 선정에 사용된 구간에서 관찰한 변화이며 통계적 유의성/실전 수익 개선은 검증하지 않았다.

변수 선택은 validation MAE만 사용한다. 선택된 후보의 test MAE가 개선되고 RMSE가 기준의105% 이하, |Bias|가125% 이하일 때만 베타 채택 후보로 등록한다. 실패하면 기존 모델을 유지하며 test가 더 좋은 다른 후보로 바꾸지 않는다. 기존 모델 ID와 사용자 선택 권한을 유지한다.


| 제품 | 후보 | validation MAE | test MAE | RMSE | WAPE% | Bias | 방향% | 전환 F1% | 12 origin 시간(s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P1 | naive | 13275.8621 | 15000.0000 | 19763.5056 | 6.1335 | 5576.9231 | 3.8462 | 0.0000 | 0.1177 |
| P1 | sma3 | 12063.2184 | 15032.0513 | 21358.7339 | 6.1466 | 5570.5128 | 53.8462 | 13.3333 | 0.1181 |
| P1 | wma3.fixed | 12583.3333 | 15038.4615 | 20874.0116 | 6.1492 | 5121.7949 | 53.8462 | 13.3333 | 0.1175 |
| P1 | wma3.recursive | 12791.2476 | 15042.2009 | 20654.2258 | 6.1508 | 5017.3166 | 57.6923 | 53.3333 | 0.1183 |
| P2 | naive | 2278.7857 | 1569.5952 | 2119.5326 | 1.8972 | -254.3095 | 0.0000 | 0.0000 | 0.1229 |
| P2 | sma3 | 2915.3968 | 2225.0794 | 3233.8655 | 2.6895 | -554.1429 | 42.8571 | 12.9032 | 0.1261 |
| P2 | wma3.fixed | 2715.9008 | 2010.6587 | 2899.5364 | 2.4303 | -509.1984 | 42.8571 | 12.9032 | 0.1293 |
| P2 | wma3.recursive | 2599.0718 | 1900.7897 | 2715.3573 | 2.2975 | -471.0861 | 40.4762 | 71.1864 | 0.1299 |

제품별 결정: P1: 유지/채택 `wma3.recursive`; P2: 유지/채택 `wma3.recursive`.

[모든 지표·지평별 오차 CSV](<../../outputs/beta_features/final/feature_metrics.csv>), [원시 예측·실측 CSV](<../../outputs/beta_features/final/feature_predictions.csv>), [최종 JSON](<../../outputs/beta_features/final/result.json>)에 전체 후보·실패·선정 근거를 기록했다. 방향은 origin anchor 대비 상승/보합/하락, 별도 step 방향도 제공. 추세 전환은 인접 평가 세션 증분의 부호가 엄격히 반전되는 경우이며 보합은 전환이 아니다. 지평별 필터 전에 전체 경로에서 전환을 계산한다.

실행: `PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12`. XReg 격리 의존성 jax/jaxlib0.12.0.1,scikit-learn1.9.1,joblib1.6.0,cloudpickle3.1.2. 영구 환경에서는 공식 `timesfm[xreg]` 의존성을 설치하고 같은 체크포인트를 지정한다.

테스트는 `tests/test_beta_features.py`의 가용 시각·미래 정보 변조·달력/지속 가정·전환·holdout 재선택 방지와 기존 전체 테스트를 함께 실행한다. 원본 입력은 수정하지 않았다.

## 선정 독립성·추가 고정 평가 정정 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | wma3.recursive | 3 | 5587.9630→5587.9630 | 2.4993→2.4993 | 5587.9630→5587.9630 | 33.3333→33.3333 | 없음 |
| P2 | wma3.recursive | 4 | 772.3730→772.3730 | 0.9984→0.9984 | 532.1646→532.1646 | 50.0000→50.0000 | 없음 |

외생변수 점검은 두 층위로 구분한다. 기존12개 origin과 새 origin의 채택 변수 조회39,975회를 추적했으며 설정된 `available_at <= cutoff` 위반은0회였다. FX5관측 로그변화율에 들어간6개 원자료와 펀딩비의 마지막 사건을 모두 확인했다. LightGBM은 학습행의 이전 관측 가용시각을 쓰고, 미래 금융값은 origin에서 알려진 값의 지속 가정이다. Chronos-2 금융변수는 past-only이며 TimesFM 금융변수의 실제 미래값을 넣지 않았다.

하지만 환율 `observation_date+12일12:00KST`와 펀딩비 `fundingTime+5분`은 기존 연구 가정이다. 캐시에 실제 최초 공개/수신 시각이나 당시 빈티지가 없으므로 **실제 예측 당시 공개된 동일 값이었다는 인증은 불가**하다. 현재 FRED CSV의 과거 값에 지연을 더해도 과거 개정 전 값이 되지는 않는다. 달력의 요일/월 특징은 알려진 날짜이나 과거 XKRX 공지 vintage는 별도 미인증이다. 가정 필터 통과를 정보누출 방지 완료로 승격하지 않는다.

공식 근거: [FRED real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)는 최신 시점의 과거 자료와 당시 알려진 자료를 구분한다. [H.10 공표 안내](https://www.federalreserve.gov/releases/h10/)는 전주 일별 환율을 월요일16:15에 발표하고 연방공휴일이면 다음 영업일로 미룬다고 설명한다. [Binance funding history](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 사건 시각과 데이터의 최초 공개시각은 구분한다.

증거: [동결 계획](<../../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.


## 자동 입력 구간 실험 (2026-11-05)

3/20/60/1024 관측을 비교했다. WMA3 공식은 최근 3개이므로 전체 문맥을 늘려도 사용 값이 같다. 다른 WMA/Naive/SMA 전략은 유지하며 selector를 공유하지만 이번 실측 비교 프로필은 recursive이다.

제품별 외생변수는 아래 ID와 같이 유지했다. 새 API·변수·공식은 추가하지 않았다. L은 관측 수이며 P2는 일별 거래를 유지한다.

### P1: wma3.recursive

후보 [3, 20, 60, 1024], 실제 실행 0.75초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 39 | 11594.4444 → 11594.4444 | 5.9182 → 5.9182 | 629.3625 → 629.3625 | 43.5897 → 43.5897 | +0.00% | {1024: 8} |
| confirmation | 미집계 | 미집계 | 미집계 | 미집계 | 미집계 | 평가 불완전 | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

### P2: wma3.recursive

후보 [3, 20, 60, 1024], 실제 실행 1.17초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 56 | 2081.3505 → 2081.3505 | 2.9270 → 2.9270 | -1045.2747 → -1045.2747 | 64.2857 → 64.2857 | +0.00% | {1024: 8} |
| confirmation | 56 | 2472.3044 → 2472.3044 | 3.3882 → 3.3882 | 871.1792 → 871.1792 | 35.7143 → 35.7143 | +0.00% | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

프로토콜: 과거 완료 4주만으로 각 origin의 구간을 선택하고 고정 8주 평가+8주 확인으로 정책을 비교한다. 보호 점수 날짜는 08/09~11/04이며 재사용하지 않았다. P1 확인의 05/30 origin 주 결측은 다른 날짜로 대체하지 않고 phase 미집계로 남겼다. 미개선/동점/불확실/지표 악화 시 1024를 유지한다. 과거 모델·변수 선정의 시간 독립성과 공개 시각 vintage가 미인증이어서 실제 게임 개선이나 블라인드 성과로 표시하지 않는다. 정확한 공식과 gate는 [benchmark.md](../../prove/benchmark.md)의 이번 실험 항목에 기록했다.

증거: [고정 계획](../../outputs/context_optimization/20261105T012030181919_5f4873de_context_plan.json), [실측 결과](../../outputs/context_optimization/final/result.json), [후보별 점수](../../outputs/context_optimization/final/context_scores.csv), [전체 지표](../../outputs/context_optimization/final/phase_metrics.csv). 테스트: 전체 101개 통과, 구간 전용 8개 통과; 미래 관측 변조 불변·공통 날짜·보호 구간 차단·지표 악화 fallback·구간 적용을 검증했다.
