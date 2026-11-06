# model/demand/exogenous.py 대응 문서

## 베타 외생변수·특징 실험 — 공식 API 캐시와 as-of 정렬 (2026-11-05)

대응 Python: `model/demand/exogenous.py`.

새 공유 파일은 원천별 발표/가용 시각과 모델별 선택 특징을 전달하기 위한 최소 공통 코드다. build/Covariates/fetch_sources 사용. 특징 공식: FX/Nasdaq=100*log(가장 최근 가용값/5개 전 가용값), funding=10000*fundingRate(bps), volume=log1p(Coinbase BTC 거래량), calendar=sin/cos(2π*weekday/7),sin/cos(2π*(month−1)/12). 주기 인코딩은 쌍으로 추가/제거하며 개별 열의 인과 효과를 주장하지 않는다. 외부값은 모델별로 독립 채택하고, 미래 알려진 달력과 금융 변수의 지속 가정을 구분한다.

2026-11-05 베타 실험. as-of 2026-11-04 18:00 KST, origin 2026-08-08~10-24 토요일12개, 다음 일~토7일. 앞6주는 후보 순위용 validation, 뒤6주는 채택 gate용 기존 test(둘 다 선정 자료). P1은 XKRX 거래일55개(검증29/시험26), P2는 매일84개(42/42). 모든 후보는 제품별 같은 원시 관측 최대1024개와 같은 origin/목표84개 셀을 사용했다. 휴장0은 주 오차 지표에서 제외한다. 마지막 가용 관측부터 계획일까지 bridge 예측을 먼저 수행한다.

입력 종가는 Investing 참고 CSV이다. 현재 자료로 실제 게임 수요의 장기 성능을 인증하지 않는다. 외생변수는 공식 API에서 확보했지만 역사적 vintage/실제 발표시각이 완전히 보존된 데이터는 아니다. 모든 후보가 같은 보수적 가용성 정책을 사용한다. 선정에 사용된 구간에서 관찰한 변화이며 통계적 유의성/실전 수익 개선은 검증하지 않았다.

변수 선택은 validation MAE만 사용한다. 선택된 후보의 test MAE가 개선되고 RMSE가 기준의105% 이하, |Bias|가125% 이하일 때만 베타 채택 후보로 등록한다. 실패하면 기존 모델을 유지하며 test가 더 좋은 다른 후보로 바꾸지 않는다. 기존 모델 ID와 사용자 선택 권한을 유지한다.


공식 API 확보 상태:

- FRED `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXKOUS&cosd=2020-01-01&coed=2026-11-04`: 일별 원/달러 환율1708개, 반환 공란74개. H.10은 주간 발표이므로 관측일+12달력일12:00KST를 보수적 연구 가용 시각으로 사용. 실시간 vintage 인증은 아니다. 미국 연준 자료는 public domain/citation 조건. [공식 계열](https://fred.stlouisfed.org/series/DEXKOUS).
- 같은 FRED CSV endpoint의 `NASDAQCOM`:1719개, 공란64개. 관측일+2달력일12:00KST. Nasdaq 저작권 자료로 로컬 연구에 사용하며 재배포 승인을 받았다는 의미는 아니다. [공식 계열](https://fred.stlouisfed.org/series/NASDAQCOM).
- Binance `GET https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=1000&startTime=...&endTime=...`: `fundingTime/fundingRate`7499개, 사건 시각+5분. 1000개씩 페이지 처리, 다음 시작시각=마지막 fundingTime+1ms. 키 없이 조회 성공. 거래소 API 약관/쿼터 준수 필요, 장기 누락률/개정 여부 미인증. BTCUSDT 파생시장 변수이며 게임 BTC-USD 수요와 같다고 간주하지 않는다.
- Coinbase `GET https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400&start=...&end=...`:2500일 거래량, UTC 봉끝+5분 연구 가용 시각. 거래소별 거래량이고 전체 BTC시장 거래량이 아니다. 공개 요청 성공, API 약관 적용. 전체 시장 누락률/재배포권/실제 공개 지연은 미인증.

캐시는 `outputs/beta_features/exogenous.json`에 가용 시각과 실패 사유를 기록했다. API 공란을0으로 바꾸지 않는다. `bisect_right(available_at,as_of)`로 설정된 가용 시각 가정을 통과한 값만 가져오며30일 이상 갱신되지 않으면 실패한다. 변수별 과거 자료 부족도 후보 실패로 남긴다.

[모든 지표·지평별 오차 CSV](<../../outputs/beta_features/final/feature_metrics.csv>), [원시 예측·실측 CSV](<../../outputs/beta_features/final/feature_predictions.csv>), [최종 JSON](<../../outputs/beta_features/final/result.json>)에 전체 후보·실패·선정 근거를 기록했다. 방향은 origin anchor 대비 상승/보합/하락, 별도 step 방향도 제공. 추세 전환은 인접 평가 세션 증분의 부호가 엄격히 반전되는 경우이며 보합은 전환이 아니다. 지평별 필터 전에 전체 경로에서 전환을 계산한다.

실행: `PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12`. XReg 격리 의존성 jax/jaxlib0.12.0.1,scikit-learn1.9.1,joblib1.6.0,cloudpickle3.1.2. 영구 환경에서는 공식 `timesfm[xreg]` 의존성을 설치하고 같은 체크포인트를 지정한다.

테스트는 `tests/test_beta_features.py`의 가용 시각·미래 정보 변조·달력/지속 가정·전환·holdout 재선택 방지와 기존 전체 테스트를 함께 실행한다. 원본 입력은 수정하지 않았다.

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

증거: [동결 계획](<../../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

`Covariates.audit_lookup(name,cutoff)`는 실제 사용 원자료·가정시각·가용성근거·publication/vintage 검증상태를 반환한다. 기존 value/build 계산은 변경하지 않았다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.
