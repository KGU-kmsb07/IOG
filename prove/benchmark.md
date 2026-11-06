# prove/benchmark.py — Astra 1차 구현 기록 (2026-11-04)

## 2026-11-06 구조 교정 · 현재 적용 기준

Naive 점수는 비교용으로 유지한다. 실전 선택 제한은 IOG Decisions에서 대화형/CLI/저장 복원 모두 적용한다. LightGBM 성공 backend는 공식 lightgbm이며 자체 대체 엔진 표시는 제거했다. 기존 공통 walk-forward 날짜·as-of·외생변수·Context 설정과 선정 점수를 보존한다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


대응 코드: [prove/benchmark.py](benchmark.py)

## 역할·실제 상태

공통 as-of 예측·rolling-origin 비교. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

e=pred−actual. MAE=Σ|e|/n,RMSE=sqrt(Σe²/n),WAPE=100Σ|e|/Σ|actual|(분모0→None),Bias=Σe/n. 방향=100mean(sign(pred−anchor)==sign(actual−anchor)); 보합은 제3범주라 Naive는 거의0%일 수 있다. horizon1..7/주간총량/휴장0 별도 지표.

## 입력·출력 및 호출

같은 observations/asof/calendar → 모든9후보. 토23:59KST origin→다음일~토7일, 주중 실제값 갱신 없음. 최신1024이하 관측, 선택은 앞 절반validation MAE, 뒤 절반test는 보고만. 불완전 주간은 모두 공통제외; origin 실패한 모델은 전체 순위에서 제외.

현재 공개/보조 진입점: `metrics`, `_model_predict`, `_worker`, `bounded_predict`, `predict_candidate`, `compare_demand`, `walk_forward`.

## 변수·API·가용 시점·채택 이유

외생변수 없음. 캘린더/시세의 과거 version이 완벽히 보존되었다는 주장은 하지 않으며 snapshot_vintage_verified=false. 명시적 달력 known_at 이후 origin만 허용. P1 거래일과 P2 매일의 다른 캘린더를 적용하되 각 제품 내 비교는 동일 표본. 모델별가용성·timeout을 숨기지 않음.

## 실제 검증과 한계

ForecastTests의 수식/미래행변조/bridge/휴장/동일셀 테스트. 실제 참고 CSV 12주 검증, seed42. WMA가 Naive보다 나쁜 결과 및 선택 안 된 모델의 test 성능도 기록.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

## 근거·의존성·재시도

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.

## 베타 통합 기록 (2026-11-05)

feature_candidate_ids/feature_experiments/select_feature_groups로 모델군별 독립 추가·제거 실험을 구현. 모든 제품/모델의origin을 교집합으로 고정. MAE/RMSE/WAPE/Bias/anchor 방향/step 방향/추세전환precision·recall·F1 및 지평1..7 오차를 계산. 휴장일 필터와 지평 필터 전에 전환여부를 기록해 이웃 시점을 보존한다. select_feature_groups는 validation으로만 후보 선택, test 실패 시 기준모델 유지. native 기반 추론을 쓰며 실패를 다른모델 예측으로 감추지 않는다.

2026-11-05 베타 실험. as-of 2026-11-04 18:00 KST, origin 2026-08-08~10-24 토요일12개, 다음 일~토7일. 앞6주는 후보 순위용 validation, 뒤6주는 채택 gate용 기존 test(둘 다 선정 자료). P1은 XKRX 거래일55개(검증29/시험26), P2는 매일84개(42/42). 모든 후보는 제품별 같은 원시 관측 최대1024개와 같은 origin/목표84개 셀을 사용했다. 휴장0은 주 오차 지표에서 제외한다. 마지막 가용 관측부터 계획일까지 bridge 예측을 먼저 수행한다.

입력 종가는 Investing 참고 CSV이다. 현재 자료로 실제 게임 수요의 장기 성능을 인증하지 않는다. 외생변수는 공식 API에서 확보했지만 역사적 vintage/실제 발표시각이 완전히 보존된 데이터는 아니다. 모든 후보가 같은 보수적 가용성 정책을 사용한다. 선정에 사용된 구간에서 관찰한 변화이며 통계적 유의성/실전 수익 개선은 검증하지 않았다.

변수 선택은 validation MAE만 사용한다. 선택된 후보의 test MAE가 개선되고 RMSE가 기준의105% 이하, |Bias|가125% 이하일 때만 베타 채택 후보로 등록한다. 실패하면 기존 모델을 유지하며 test가 더 좋은 다른 후보로 바꾸지 않는다. 기존 모델 ID와 사용자 선택 권한을 유지한다.

재현 명령은 README의 베타 실험 항목. 실제 검증·실패·추론 버전/가중치/선정 근거는 outputs/beta_features/final/result.json과 각 수요 모델 MD에 기록했다.

## 선정 독립성·추가 고정 평가 정정 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | chronos2+fx | 3 | 3839.1979→4197.0312 | 1.7171→1.8772 | -3294.0104→-4197.0312 | 66.6667→66.6667 | MAE,WAPE,|Bias| |
| P1 | timesfm+fx | 3 | 3300.9896→2793.3177 | 1.4764→1.2493 | 379.8542→-1145.6510 | 66.6667→66.6667 | |Bias| |
| P2 | lightgbm+calendar,funding | 4 | 658.1478→536.4419 | 0.8508→0.6934 | 204.0937→23.3481 | 50.0000→75.0000 | 없음 |
| P2 | chronos2+calendar | 4 | 709.0234→730.2695 | 0.9165→0.9440 | 379.9922→406.6094 | 50.0000→50.0000 | MAE,WAPE,|Bias| |

외생변수 점검은 두 층위로 구분한다. 기존12개 origin과 새 origin의 채택 변수 조회39,975회를 추적했으며 설정된 `available_at <= cutoff` 위반은0회였다. FX5관측 로그변화율에 들어간6개 원자료와 펀딩비의 마지막 사건을 모두 확인했다. LightGBM은 학습행의 이전 관측 가용시각을 쓰고, 미래 금융값은 origin에서 알려진 값의 지속 가정이다. Chronos-2 금융변수는 past-only이며 TimesFM 금융변수의 실제 미래값을 넣지 않았다.

하지만 환율 `observation_date+12일12:00KST`와 펀딩비 `fundingTime+5분`은 기존 연구 가정이다. 캐시에 실제 최초 공개/수신 시각이나 당시 빈티지가 없으므로 **실제 예측 당시 공개된 동일 값이었다는 인증은 불가**하다. 현재 FRED CSV의 과거 값에 지연을 더해도 과거 개정 전 값이 되지는 않는다. 달력의 요일/월 특징은 알려진 날짜이나 과거 XKRX 공지 vintage는 별도 미인증이다. 가정 필터 통과를 정보누출 방지 완료로 승격하지 않는다.

공식 근거: [FRED real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)는 최신 시점의 과거 자료와 당시 알려진 자료를 구분한다. [H.10 공표 안내](https://www.federalreserve.gov/releases/h10/)는 전주 일별 환율을 월요일16:15에 발표하고 연방공휴일이면 다음 영업일로 미룬다고 설명한다. [Binance funding history](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 사건 시각과 데이터의 최초 공개시각은 구분한다.

증거: [동결 계획](<../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

`evaluate_frozen(observations,selections,calendar,origin,start,end,used_targets=...,forecast_end=...)`를 추가했다. 기존 점수 날짜와 겹치면 추론 전에 거부하고 기준/동결ID만 계산한다. `select_feature_groups`를 호출하지 않는다. 기존 실험 메타데이터도 앞으로 선정 자료라고 표시하며 채택 로직·계수는 바꾸지 않았다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.


## 자동 입력 구간 최적화 실험 (2026-11-05)

기존 모델·채택 외생변수·예측 공식을 유지했다. 구현은 `prove/benchmark.py`의 기존 `predict_candidate`에 `context_window`를 추가하고 동일 모듈의 `select_context_window`/`context_experiments`에서 재사용한다. `IOG.py --mode optimize-context`는 점수를 보기 전에 날짜·후보·gate를 JSON으로 동결한다. `--auto-context`는 실험용 명시 옵션이며 검증된 기본값 채택과 다르다. 이번 실험의 기본값 채택은 **없음**이다.

입력은 `tail_L({관측: close_confirmed=True, available_at≤origin, date≤origin.date})`이다. L은 달력 일이 아니라 P1 실제 XKRX 관측 수/P2 일별 관측 수이다. 각 outer origin에서 14일 이상 앞선 고정 4개 주(origin−35,−28,−21,−14일)의 완료·공개된 레이블만 내부 점수로 사용한다. 기존 선정·홀드아웃 점수 날짜인 2026-08-09~11-04는 내부/외부 구간 점수에서 차단한다. 미래 예측의 입력에 origin 당시 이미 알려진 과거값을 쓰는 것과 해당 날짜를 튜닝 레이블로 사용하는 것은 구분한다.

평가 origin은 02/28~04/18 토요일 8회(목표 03/01~04/25), 별도 확인 origin은 04/25~06/13 토요일 8회(목표 04/26~06/20)로 고정했다. 내부 최초 origin은 01/24이다. 모든 후보의 평가 날짜와 지평은 동일하며 중간 실제값 업데이트 없이 다음 일~토 전체 경로를 예측한다. P1 휴장일은 점수에서 제외하고 P2는 주말을 포함한다. 필수 입력 수 부족·후보 실패·내부 주 결측이면 후보별 평가 날짜를 줄이지 않고 1024로 복귀한다. 고정 외부 주 결측이면 해당 phase 전체 점수를 미집계하고 채택 gate 실패로 처리한다. 이번 P1 05/30 origin의 참조 목표 주가 불완전하다. 날짜를 성과에 맞춰 바꾸지 않았다.

주 기준 MAE=mean(|예측−실제|); RMSE=sqrt(mean(error²)); WAPE=100Σ|error|/Σ|실제|; Bias=mean(error); 방향 적중률은 마지막 확정 관측 대비 부호 일치율이며 보합도 별도 부호이다. 내부 MAE 최저 후보라도 MAE 1% 이상 개선, WAPE 비악화, |Bias|≤기준의 1.25배, RMSE≤기준의 1.05배, 방향 손실≤5%p, 4주 중 3주 승리를 모두 요구한다. 동점은 1024 우선이다. 고정 평가/확인 각각 같은 지표 gate, 8주 중 4주 승리, 주간 MAE 차이 paired bootstrap(2000회/seed42) 95% 상한<0을 요구한다. 8주 표본의 불확실성 및 모델 간 다중 비교 한계가 있어 통과해도 블라인드 성과라고 해석하지 않는다.

실험은 기존 Investing 참조 CSV와 `outputs/beta_features/exogenous.json`을 재사용했다. 외생변수의 기존 가용 시각 필터·지속 가정/known-future 달력 계약도 그대로다. 기존 공식 API 캐시 외에 새 API 호출·변수 선정을 하지 않았다. 모델/변수는 더 나중 8~10월에 선정됐으므로 이 실험은 동결한 프로필을 조건으로 하는 과거 구간 정책 비교이다. 모델 선정까지 포함한 독립 시계열 검증이 아니며, 과거 가격/환율/펀딩비 공개 시각·빈티지 미인증도 남는다. 실제 게임 수요/손익 개선을 주장하지 않는다.

총 실제 실행 200.07초(CPU, torch 2 threads), 고유 후보 경로 768회. 예측 origin·모델·제품·구간별 캐시는 한 실험 안에서만 재사용하며 과거 origin의 가용 자료로 생성한다. 구간 최적화 비용은 기준 추론에 추가된다. 모델별 아래 시간은 두 phase와 내부 비교를 합친 측정값으로 단일 실전 응답 지연이나 속도 개선을 뜻하지 않는다. 원래 실행 결과를 보존했으며 CSV/CLI 요약 출력 향상은 점수 계산 후 적용했다. 내부 후보 점수·origin·예측 시점별 결정은 모두 보존되어 있다.

| 제품 | 모델 | 평가 MAE 개선 | 확인 MAE 개선 | 실험 시간(초) | 기본 채택 |
|---|---|---:|---:|---:|---|
| P1 | wma3.recursive | +0.00% | 평가 불완전 | 0.75 | 없음(1024 유지) |
| P1 | technical.rsi | +0.00% | 평가 불완전 | 0.74 | 없음(1024 유지) |
| P1 | lightgbm | +4.00% | 평가 불완전 | 7.06 | 없음(1024 유지) |
| P1 | chronos2+fx | +0.20% | 평가 불완전 | 24.37 | 없음(1024 유지) |
| P1 | timesfm+fx | -0.80% | 평가 불완전 | 59.52 | 없음(1024 유지) |
| P2 | wma3.recursive | +0.00% | +0.00% | 1.17 | 없음(1024 유지) |
| P2 | technical.trend | +0.00% | +0.00% | 1.25 | 없음(1024 유지) |
| P2 | lightgbm+calendar,funding | -12.55% | -0.43% | 10.54 | 없음(1024 유지) |
| P2 | chronos2+calendar | +0.00% | +0.48% | 35.41 | 없음(1024 유지) |
| P2 | timesfm | +0.00% | +0.00% | 59.26 | 없음(1024 유지) |

증거: [전체 결과](../outputs/context_optimization/final/result.json), [후보별 점수](../outputs/context_optimization/final/context_scores.csv), [전체 지표](../outputs/context_optimization/final/phase_metrics.csv), [최종 테스트](../outputs/context_optimization/all_tests_final.log).


## dev 모델 실행환경 보완 (2026-11-05)

_model_predict의 모델 호출 전에 Lib_installer.configure_runtime을 적용해 spawn 및 in_process 경로의 MKL INTEL/libgomp 충돌을 처리한다. Conda에서는 현재 prefix의 기존 libgcc_s/libstdc++를 먼저 로딩한다. GPU Chronos 실행에서 실제 확인된 CXXABI_1.3.15 오류를 환경 설정으로 해결했으며 수요·특징량·모델 함수·백테스트 공식은 변경하지 않았다. MKL INTEL로 시작한 dev 프로세스에서 IOG import 후 GNU가 되고 기존 bounded_predict spawn으로 Chronos-2+FX/TimesFM2.5+FX의 공식 가중치 추론이 성공했다. 합성 숫자 API smoke이며 새 예측 정확도/성과 검증이 아니다. 증거: ../outputs/installer_validation/native_smoke.json 및 summary.md.
