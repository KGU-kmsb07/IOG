# model/demand/timesfm.py 1:1 상세 설명 문서

## 1. Python 파일 정보
- **대응 Python 경로**: `model/demand/timesfm.py`
- **역할**: Google TimesFM 2.5 파운데이션 모델 기반 시계열 제로샷 예측
- **구현 상태**: COMPLETE (공식 모델 ID 자동 다운로드·로컬 캐싱·CUDA 추론 완성)
- **마지막 검증 결과**: 공식 모델 ID(`google/timesfm-2.5-200m-pytorch`)를 통한 자동 가중치 로딩 및 CUDA GPU 가속 추론 성공. 실제 P1/P2 시세 데이터로 Walk-Forward 백테스트 평가(P1 MAE=12,714.827, P2 MAE=2,870.058) 완수.

## 2. 알고리즘 개요
- **알고리즘 이름**: Google TimesFM 2.5 (`TimesFM_2p5_200M_torch`)
- **목적**: 대규모 시계열 사전학습 모델을 통한 고정밀 장단기 시계열 제로샷 예측
- **해결하는 문제**: 패치 기반 트랜스포머 아키텍처로 시계열 컨텍스트를 압축 처리하여 빠른 추론 속도와 정밀한 예측 곡선 제공
- **적용 대상**: P1 (주식 시장), P2 (암호화폐 시장)

## 3. 수학적 공식 및 작동 원리
- **패치 기반 시계열 인코딩 (Patching)**:
  - 연속 시계열을 패치 길이 $P$ 단위로 그룹화하여 입력 차원 압축
  - 입력 정규화 (Standardization / RevIN): $\tilde{y} = (y - \mu) / \sigma$
- **트랜스포머 디코더 예측**:
  - `max_context=1024`, `max_horizon` 가변 설정
  - `use_continuous_quantile_head=True`
- **출력 역정규화**:
  - 예측 패치를 원래 스케일로 역변환하여 미래 시계열 복원: $\hat{y} = \tilde{y} \cdot \sigma + \mu$
- **코드 대응 함수**: `model.demand.timesfm.predict(values, horizon, checkpoint=None)`

## 4. 사용 라이브러리 및 하드웨어 가속
- **라이브러리 이름**: Google `timesfm` (PyTorch 백엔드)
- **공식 모델 ID**: `google/timesfm-2.5-200m-pytorch` (Hugging Face Hub)
- **라이선스**: Apache-2.0
- **가중치 관리**:
  - 체크포인트 경로 미지정 시 Hugging Face Hub에서 `google/timesfm-2.5-200m-pytorch` 가중치를 자동 다운로드 및 캐싱(`~/.cache/huggingface/hub/models--google--timesfm-2.5-200m-pytorch`).
  - 기존 캐시 존재 시 재다운로드 없이 로컬 캐시에서 즉시 로드.
- **하드웨어 가속**: `torch.cuda.is_available()` 감지 시 `model.model.to("cuda")`로 자동 배치(GTX 1650 Ti GPU 활용), 미지원 시 CPU로 실행.
- **모델 캐시**: 인메모리 모델 캐싱(`_MODEL_CACHE`)을 적용하여 컴파일된 세션을 유지, 0.2초 내 연속 추론 수행.

## 5. 외생변수·특징량·운영 입력
| 변수명 | 구분 | 출처 | 선정 사유 | 적용 목적 | 적용 방식 | 가용 시각 | 검증 결과 | 채택 여부 |
|---|---|---|---|---|---|---|---|---|
| `values` | 내부 시계열 | 사용자 확정 종가 | 최대 1024 토큰 컨텍스트 입력 | 제로샷 패턴 추론 | Numpy Array Float32 | $t$일 장 마감 후 즉시 | 모델 컨텍스트 입력 | 채택 |
| `horizon` | 운영 입력 | IOG 계획 기간 | 예측 기간 크기 설정 | 다단계 예측열 생성 | forecast 인자 | 계획 시점 | horizon 크기 추론 | 채택 |

## 6. 모델 실행 방법
- **입력 데이터 형식**: 1차원 양수 종가 리스트 `values: list[float]`, 정수 지평 `horizon: int`, 선택적 체크포인트 경로 `checkpoint: str | Path | None`
- **실행 함수**: `predict(values, horizon, checkpoint=None)`
- **출력 데이터 형식**: 예측 실수 리스트 `list[float]` (길이 `horizon`)
- **실행 명령**:
  ```bash
  python IOG.py
  ```

## 7. 실험 및 성능
- **실제 가중치 로딩 및 추론**:
  - `google/timesfm-2.5-200m-pytorch` 공식 사전학습 가중치 자동 다운로드 및 로딩 성공.
  - CUDA GPU 가속을 통해 7일 horizon 추론을 0.2초 만에 완료.
- **Walk-Forward 백테스트 평가**:
  - P1(삼성전자): MAE = 12,714.827
  - P2(비트코인): MAE = 2,870.058
  - `IOG.py` 전략 비교 화면에 정상 등록 및 `available` 상태 확인.

## 8. 오류 처리 원칙
- 사전학습 가중치 다운로드 실패, 메모리 부족, 또는 추론 오류 발생 시 가짜 결과나 임의의 대체 알고리즘으로 위조하지 않고, 구체적인 원인이 포함된 `RuntimeError`를 발생시켜 정직하게 보고함.

## 베타 외생변수·특징 실험 — 실가중치 TimesFM2.5 XReg 검증 (2026-11-05)

대응 Python: `model/demand/timesfm.py`.

timesfm 패키지3.0.2 안의 TimesFM_2p5_200M_torch, google/timesfm-2.5-200m-pytorch snapshot1d952420fba87f3c6dee4f240de0f1a0fbc790e3. 단변량 경로는 유지. 공변량 경로는 return_backcast=True로 별도 캐시를 만들고 forecast_with_covariates(xreg_mode="xreg + timesfm",ridge=1,force_on_cpu=True)를 호출한다. 전반부 회귀+후반부 TimesFM 잔차 예측의 공식 구현을 사용. 외부 변수의 미래는 origin 값 유지 가정, 미래 실제값을 넣지 않는다. P1 환율 특징 채택, P2는 validation에서 달력+펀딩이 선택됐지만 test 악화로 제외하고 기본 모델 유지. 달력 단독의 더 좋은 test를 보고 뒤늦게 후보를 바꾸지 않았다. 초기 cloudpickle 누락으로 실패한 TimesFM 전체 origin을 의존성 보완 후 재실행했다.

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
| P1 | timesfm | 12714.8319 | 15042.6761 | 19430.0609 | 6.1510 | 3397.1785 | 61.5385 | 40.0000 | 9.7502 |
| P1 | timesfm+calendar | 13301.7258 | 13518.4405 | 18271.2863 | 5.5277 | 3313.0294 | 73.0769 | 52.1739 | 11.7315 |
| P1 | timesfm+fx | 11376.5884 | 13460.6322 | 18053.5842 | 5.5041 | 2875.5312 | 53.8462 | 47.6190 | 8.8910 |
| P1 | timesfm+nasdaq | 12416.3804 | 14835.7151 | 19470.6224 | 6.0663 | 2860.7368 | 65.3846 | 50.0000 | 8.2719 |
| P1 | timesfm+calendar,fx | 12763.9467 | 13915.9663 | 18330.0562 | 5.6903 | 1403.6695 | 73.0769 | 38.0952 | 8.4785 |
| P2 | timesfm | 2870.0592 | 1578.7236 | 2123.8965 | 1.9082 | -492.0967 | 57.1429 | 35.5556 | 7.9535 |
| P2 | timesfm+calendar | 2820.8331 | 1510.7115 | 1982.3874 | 1.8260 | -261.5396 | 61.9048 | 58.3333 | 8.2368 |
| P2 | timesfm+funding | 2563.7512 | 2086.7426 | 2727.4446 | 2.5223 | -51.4740 | 30.9524 | 57.1429 | 8.3305 |
| P2 | timesfm+volume | 5615.6782 | 5138.8875 | 7003.7220 | 6.2114 | -2945.5850 | 33.3333 | 43.4783 | 8.2402 |
| P2 | timesfm+calendar,funding | 2524.6136 | 2014.1246 | 2581.5799 | 2.4345 | 196.2939 | 30.9524 | 48.7805 | 8.4927 |

제품별 결정: P1: 유지/채택 `timesfm+fx`; P2: 유지/채택 `timesfm`.

[모든 지표·지평별 오차 CSV](<../../outputs/beta_features/final/feature_metrics.csv>), [원시 예측·실측 CSV](<../../outputs/beta_features/final/feature_predictions.csv>), [최종 JSON](<../../outputs/beta_features/final/result.json>)에 전체 후보·실패·선정 근거를 기록했다. 방향은 origin anchor 대비 상승/보합/하락, 별도 step 방향도 제공. 추세 전환은 인접 평가 세션 증분의 부호가 엄격히 반전되는 경우이며 보합은 전환이 아니다. 지평별 필터 전에 전체 경로에서 전환을 계산한다.

실행: `PYTHONPATH=/tmp/iog-beta-xreg HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -B IOG.py --mode ablate --reference-research --exogenous-file outputs/beta_features/exogenous.json --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 12`. XReg 격리 의존성 jax/jaxlib0.12.0.1,scikit-learn1.9.1,joblib1.6.0,cloudpickle3.1.2. 영구 환경에서는 공식 `timesfm[xreg]` 의존성을 설치하고 같은 체크포인트를 지정한다.

테스트는 `tests/test_beta_features.py`의 가용 시각·미래 정보 변조·달력/지속 가정·전환·holdout 재선택 방지와 기존 전체 테스트를 함께 실행한다. 원본 입력은 수정하지 않았다.

### 독립 연구 가설과 판단

제품별 가설: P1 환율과 가격의 문맥 내 선형 성분을 제거하고 TimesFM으로 잔차를 예측하는 공식 XReg 방법을 검증했다. P2 펀딩·거래량의 문맥 회귀는 지속 가정의 미래값과 잘 맞는지 확인했으며 holdout에서 펀딩 조합은 악화되어 제외. 거래량 단독도 기준보다 크게 나빠 제외했다. 다른 모델에서 유용한 공변량을 자동 채택하지 않았다.

## 선정 독립성·추가 고정 평가 정정 (2026-11-05)

검증 날짜는 2026-08-09~09-19, 기존 test 날짜는 09-20~10-31로 서로 겹치지 않는다. 그러나 `select_feature_groups`는 기존 test의 MAE/RMSE/Bias를 채택 gate에 사용한다. 따라서24개 후보의 해당 점수와 채택은 **모델 선정 결과**이며, 독립 최종평가라고 부를 수 없다. 후보를 test에서 다시 순위 매기지 않은 것과 채택 판단에 test를 쓰지 않은 것은 다르다.

현재 채택 ID와 모델/특징 공식을 동결하고 선정 점수에 쓰지 않은11/1~11/4만 추가 평가했다. origin은10/31 23:59KST, 원래 주간 방식대로11/7까지 예측하고11/4까지 확보된 참조값만 점수화했다. P1은11/2~4의3거래일, P2는11/1~4의4일이다. 기준/채택 모델만14개 고유 경로를 실행했으며24개 후보 실험을 반복하지 않았다. 새 점수로 변수를 재선정하지 않았다.

이 기간은 이미 기존CSV에 있던 후향적 미점수 구간이다. 일부 값은 이전 입력 점검이나 후속 CLI의 컨텍스트에서 접근 가능했으므로 완전 미열람/전향적 블라인드 자료라고 보장하지 않는다. 초기 부분 길이 진단은 별도 보존하고 최종 비교는7일 예측 길이로 통일했다. 표본이3/4개뿐이고 가격·외생변수 vintage도 미인증이므로 독립적인 장기 최종성능 검증 완료로 표시하지 않는다.

| 제품 | 동결 모델 | n | MAE 기준→동결 | WAPE% 기준→동결 | Bias 기준→동결 | 방향% 기준→동결 | 악화 항목 |
|---|---|---:|---:|---:|---:|---:|---|
| P1 | timesfm+fx | 3 | 3300.9896→2793.3177 | 1.4764→1.2493 | 379.8542→-1145.6510 | 66.6667→66.6667 | |Bias| |
| P2 | timesfm | 4 | 664.7246→664.7246 | 0.8593→0.8593 | -629.4160→-629.4160 | 50.0000→50.0000 | 없음 |

외생변수 점검은 두 층위로 구분한다. 기존12개 origin과 새 origin의 채택 변수 조회39,975회를 추적했으며 설정된 `available_at <= cutoff` 위반은0회였다. FX5관측 로그변화율에 들어간6개 원자료와 펀딩비의 마지막 사건을 모두 확인했다. LightGBM은 학습행의 이전 관측 가용시각을 쓰고, 미래 금융값은 origin에서 알려진 값의 지속 가정이다. Chronos-2 금융변수는 past-only이며 TimesFM 금융변수의 실제 미래값을 넣지 않았다.

하지만 환율 `observation_date+12일12:00KST`와 펀딩비 `fundingTime+5분`은 기존 연구 가정이다. 캐시에 실제 최초 공개/수신 시각이나 당시 빈티지가 없으므로 **실제 예측 당시 공개된 동일 값이었다는 인증은 불가**하다. 현재 FRED CSV의 과거 값에 지연을 더해도 과거 개정 전 값이 되지는 않는다. 달력의 요일/월 특징은 알려진 날짜이나 과거 XKRX 공지 vintage는 별도 미인증이다. 가정 필터 통과를 정보누출 방지 완료로 승격하지 않는다.

공식 근거: [FRED real-time periods](https://fred.stlouisfed.org/docs/api/fred/realtime_period.html)는 최신 시점의 과거 자료와 당시 알려진 자료를 구분한다. [H.10 공표 안내](https://www.federalreserve.gov/releases/h10/)는 전주 일별 환율을 월요일16:15에 발표하고 연방공휴일이면 다음 영업일로 미룬다고 설명한다. [Binance funding history](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 사건 시각과 데이터의 최초 공개시각은 구분한다.

증거: [동결 계획](<../../outputs/beta_holdout_audit/frozen_plan.json>), [새 구간 평가](<../../outputs/beta_holdout_audit/evaluation.json>), [전체 지표 차이 CSV](<../../outputs/beta_holdout_audit/metric_comparison.csv>), [조회 시각 감사](<../../outputs/beta_holdout_audit/availability_audit.json>). 기존 베타 선택/가중치/원본파일은 보존했다.

관련 검증: `python -B -m unittest discover -s tests -p test_beta_features.py -v`. 기존 시각·전환·누출 경계 테스트에 독립성/선정불변/가정시각 미인증/주간길이 유지 테스트를 추가했다.


## 자동 입력 구간 실험 (2026-11-05)

사전학습 가중치는 고정하고 실제 모델에 전달하는 과거 context를 128/256/512/1024 관측으로 비교했다. 추가 학습·체크포인트 변경은 없다. 공변량도 해당 target 문맥에 맞춰 함께 잘라 기존 공식 라이브러리 추론에 전달한다. TimesFM의 컴파일 max_context=1024는 그대로이며 실제 입력 길이만 바꾼다.

제품별 외생변수는 아래 ID와 같이 유지했다. 새 API·변수·공식은 추가하지 않았다. L은 관측 수이며 P2는 일별 거래를 유지한다.

### P1: timesfm+fx

후보 [128, 256, 512, 1024], 실제 실행 59.52초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 39 | 11945.2039 → 12040.7308 | 6.0973 → 6.1460 | 328.8930 → 938.2829 | 28.2051 → 33.3333 | -0.80% | {1024: 4, 128: 2, 256: 2} |
| confirmation | 미집계 | 미집계 | 미집계 | 미집계 | 미집계 | 평가 불완전 | {1024: 6, 128: 2} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

### P2: timesfm

후보 [128, 256, 512, 1024], 실제 실행 59.26초. 기본 구간 **1024 유지**.

| phase | n | MAE 기준→선택 | WAPE% 기준→선택 | Bias 기준→선택 | 방향% 기준→선택 | MAE 개선 | 선택 구간 빈도 |
|---|---:|---|---|---|---|---:|---|
| evaluation | 56 | 2348.1761 → 2348.1761 | 3.3022 → 3.3022 | -1247.5547 → -1247.5547 | 42.8571 → 42.8571 | +0.00% | {1024: 8} |
| confirmation | 56 | 2484.0439 → 2484.0439 | 3.4043 → 3.4043 | 83.1851 → 83.1851 | 58.9286 → 58.9286 | +0.00% | {1024: 8} |

채택 제외 이유: fixed evaluation/confirmation gate not passed; keep 1024。 단순 평가 MAE 감소만으로 기본값을 바꾸지 않았다. RMSE·주별 점수·bootstrap 상한은 전체 JSON/CSV에 기록했다.

프로토콜: 과거 완료 4주만으로 각 origin의 구간을 선택하고 고정 8주 평가+8주 확인으로 정책을 비교한다. 보호 점수 날짜는 08/09~11/04이며 재사용하지 않았다. P1 확인의 05/30 origin 주 결측은 다른 날짜로 대체하지 않고 phase 미집계로 남겼다. 미개선/동점/불확실/지표 악화 시 1024를 유지한다. 과거 모델·변수 선정의 시간 독립성과 공개 시각 vintage가 미인증이어서 실제 게임 개선이나 블라인드 성과로 표시하지 않는다. 정확한 공식과 gate는 [benchmark.md](../../prove/benchmark.md)의 이번 실험 항목에 기록했다.

증거: [고정 계획](../../outputs/context_optimization/20261105T012030181919_5f4873de_context_plan.json), [실측 결과](../../outputs/context_optimization/final/result.json), [후보별 점수](../../outputs/context_optimization/final/context_scores.csv), [전체 지표](../../outputs/context_optimization/final/phase_metrics.csv). 테스트: 전체 101개 통과, 구간 전용 8개 통과; 미래 관측 변조 불변·공통 날짜·보호 구간 차단·지표 악화 fallback·구간 적용을 검증했다.

## v1.0 준비: 실제 실행 Python의 xreg 복구 (2026-11-05)

이전 격리 실험 환경과 달리 실제 `python`에는 JAX/scikit-learn이 빠져 있었다. 후속 사용자 허용으로 기존 검증 버전의 CPU JAX/jaxlib0.12.0.1 및 scikit-learn1.9.1과 필요한 하위 의존성만 추가했다. TimesFM 패키지3.0.2/공식 TimesFM2.5 snapshot1d952420fba87f3c6dee4f240de0f1a0fbc790e3 및 이 어댑터 Python은 변경하지 않았다.

실제 클래스의 forecast_with_covariates API가 dynamic_numerical_covariates, xreg_mode, ridge, force_on_cpu 인자를 지원함을 확인했다. 기본 CPU 스레드 설정 그대로 `python IOG.py`를 인자 없이 실행하여 P1 timesfm+fx가 available로 추론되고 사용자가 선택할 수 있음을 확인했다. 별도 PYTHONPATH나 임시 패키지 디렉터리를 사용하지 않았다. 기존 P1 FX 프로필/P2 단변량 프로필과 기본 Context1024를 유지했으며 재학습·변수 선정·24후보 백테스트를 반복하지 않았다. 외생변수의 시간 가용성과 미래 금융값 유지 규칙도 그대로다.

성공 범위는 현재 환경의 실제 가중치/xreg 추론이다. 미래 게임 수요의 정확도나 실현 이익 개선을 증명한 것은 아니다. CPU만 제공되어 NVIDIA GPU 실추론은 수행하지 않았다. 기존 핵심 패키지 교체/제거0건, pip check 통과, 전체162개 테스트 통과. 상세 실행/출력 근거는 `outputs/v1_readiness/summary.md` 및 manifest.json을 참조한다.
