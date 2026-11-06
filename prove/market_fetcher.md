# 시장 데이터 자동 탐색·로드 및 실시간 시세 연동 모듈 (`prove/market_fetcher.py`)

## 최근 거래가격·휴장일·일봉 구분 보완 (2026-11-06)

P1은 휴장일에 당일 새 행을 요구하지 않고 직전 XKRX 거래일의 유효 확정 일봉을 유지한다. 예: 토요일에는 금요일, 금요일도 휴장이라면 그 이전 거래일이다. P2는 주말에도 조회하며 최근 거래가격과 일별 확정 입력을 구분한다. BTC-USD의 UTC 일봉은 다음 날09:00 KST가 지나야 확정 입력에 포함한다. 일봉이 아직 끝나지 않아도 시각이 확인된 최근 거래가격은 별도로 표시한다.

기존 yfinance 일봉이 존재하면 보조 조회를 생략해 metadata.regularMarketPrice를 놓치던 경로를 수정했다. 기존 Yahoo chart 조회에서 regularMarketPrice/regularMarketTime/currency를 읽어 latest_quote로 반환한다. 일봉 close=null/NaN이라도 이 최근 거래가격은 받을 수 있으며 이를 일봉 종가로 임의 변환하지 않는다. 현재 조회가 시작된 직후의 새 거래가격은 received_at/after_as_of를 기록해 표시만 허용하고 예측 입력으로 넣지 않는다. 명시적 과거 조회의 미래 quote는 유지하지 않는다. 실패 시 실제 예외를 errors/error에 기록하며 정상 일봉까지 폐기하지 않는다.

일반 run의 마지막 상태 검토에서도 현재 quote 조회시각과 과거 forecast_as_of를 분리한다. 현재 가격을 화면에 표시하되 과거 예측의 날짜/가용시각 필터는 유지한다. API의 유효 확정 일봉이 CSV와 겹치면 API를 우선하며 CSV는 과거 참고/조회 실패 시 자료로 유지한다. 차이 진단은 보존한다. 기존 구현이 CSV 값을 우선하던 점을 함께 수정했다. P1/P2의 실제 마지막 일봉 가격·통화·출처와 최근 거래가격·관측시각을 출력하므로 '오늘 장중 값 없음'을 전체 시세 수신 실패로 오인하지 않게 했다.

주말 P1/P2 분리, P1 일봉 결측+최근 거래가격 보존, P2 UTC 일봉 확정 전 배제, 현재 quote와 과거 예측 분리, API 우선/CSV 차이 보존 등 시장 입력11개 테스트 통과. 기존 CLI2개도 통과했다. 실제 dev API 확인은 outputs/html_validation/market_quotes_verified.json에 기록한다. 모델·가중치·선정 변수·최적화 알고리즘은 변경하지 않았으며 새 성능 개선을 주장하지 않는다.

## P1 전 모델 실패 원인 수정 (2026-11-06)

실제 yfinance 응답의 2026-11-05 P1 Close가 NaN인데 확정 관측으로 포함되어 전체 P1 모델의 공통 입력 검증이 실패했다. 수집 결과를 확정/장중 값으로 변환하기 전에 비유한·비양수 가격을 제외한다. 제외 날짜와 사유를 rejected_quotes/source.api_results에 기록하고 터미널에 알린다. 결측을 0이나 추정 가격으로 채우지 않으며 기존 CSV/API의 유효 확정값을 유지한다. 모든 응답이 무효이면 성공으로 표시하지 않는다.

실제 API 재조회에서도 NaN을 재현했다. 수정 후 CSV/API 병합의 최신 유효 P1은11/4, P2는11/5였으며 P1 naive/sma3/wma3.recursive 모두 실제 예측에 성공했다. 실제 후보를 터미널에서 번호1로 선택하는 것도 확인했다. outputs/html_validation/p1_actual_recovery.json 및 p1_selection.log 참조. NaN 회귀 테스트 포함 관련24개 테스트 통과. 공식 가중치 모델 전체 재추론이나 최신 게임 STATUS 기반 전체6단계 성공으로 표시하지 않는다.

## 1. 개요 및 목적
[IOG.py](file://IOG.py)를 인자 없이 직접 실행할 때 시장 시세 데이터(`--market-file`) 부재로 수요예측 모델 전체가 `insufficient_data`로 평가되는 문제를 방지하고, 다음 기능을 안정적으로 수행하기 위해 구현되었습니다:
1. **로컬 CSV 자동 탐색**: 프로젝트 내 존재하는 P1(삼성전자), P2(비트코인) 과거 시세 CSV를 자동 탐색하여 로드.
2. **yfinance 및 시세 API 연동**: P1(`005930.KS`) 및 P2(`BTC-USD`)의 실시간/최신 확정 종가를 수집.
3. **당일 미확정 장중가 분리**: 기준일(오늘)의 장중 시세는 확정 종가 훈련 시계열에 섞지 않고 `today_live_prices`로 엄격히 분리 보관.
4. **정합성 검증 및 데이터 병합**: 로컬 CSV와 API 데이터 간 중복 날짜 시세를 대조(괴리율 5% 초과 감지)하고, 신규 확정 종가를 결합.
5. **우아한 Fallback 처리**: 오프라인 환경 또는 패키지 부재 시에도 예외 없이 로컬 검증 CSV를 활용하여 백테스트 및 의사결정을 지속.
6. **게임 원본 수요와 외부 시세 구분**: `status_raw.txt`의 게임 내 확정 주문량과 외부 금융시장 시세 관측치 간 차이를 명시적으로 분리 표기.

---

## 2. 주요 함수 및 작동 원리

### `find_market_csvs(project_root, p1_hint, p2_hint) -> dict[str, Path]`
- 사용자 지정 경로(`p1_hint`, `p2_hint`) 우선 확인.
- 기본 경로 `userinput/investing/Samsung Electronics Stock Price History.csv`, `Bitcoin Historical Data.csv` 탐색.
- 미발견 시 `userinput/` 디렉터리를 재귀 탐색하여 P1(`samsung`, `005930`, `p1`), P2(`bitcoin`, `btc`, `p2`) 키워드로 자동 매칭.

### `fetch_yfinance_quotes(product, as_of, timeout=3.0) -> dict`
- **P1 티커**: `005930.KS` (삼성전자)
- **P2 티커**: `BTC-USD` (비트코인 USD)
- **1차 엔진**: `yfinance` 패키지 (`ticker.history(period='1mo', auto_adjust=False)`)
- **2차 엔진**: Yahoo Finance v8 Chart API 직접 HTTP 요청 (`urllib.request`)
- **네트워크 오류 대응**: 예외를 안전하게 포획하여 `success: False`와 에러 메시지 반환 (프로그램 중단 방지).
- **당일 가격 분리**:
  - `row_date < as_of.date()`: 확정 종가(`close_confirmed=True`)로 분류하여 훈련 시계열에 포함.
  - `row_date == as_of.date()`: 당일 미확정 장중가(`close_confirmed=False`)로 분류하여 별도 `today_live` 객체에 저장.
  - `row_date > as_of.date()`: 미래 정보 누출 방지를 위해 무시.

### `merge_market_observations(csv_obs, api_confirmed, product, calendar, as_of)`
- 날짜별 딕셔너리로 과거 CSV 관측치 정합성 점검.
- 중복 날짜에 대해 CSV 시세와 API 시세의 상대 오차를 계산하여 괴리 기록.
- CSV에 없는 최신 확정 종가를 날짜 순으로 안전하게 덧붙임 (중복 배제).

### `load_auto_market(args, context, calendar, holidays)`
- 로컬 CSV 탐색 → CSV 감사(`audit_market_csv`) → API 조회 시도 → 당일 미확정가 분리 → 정합성 검증 및 병합 → 사용자 친화적 안내 출력의 전 과정을 총괄.

---

## 3. 검증 결과 및 운영 제약

1. **단위 테스트 및 직접 실행 통과**:
   - `python3 -m unittest discover tests` 총 75개 테스트 전부 통과 (`OK (skipped=1)`).
   - 인자 없는 `python3 IOG.py` 직접 실행 시 `demand.P1` 및 `demand.P2`의 9개 수요예측 모델(WMA3, SMA3, Naive, Technical, LightGBM 등)이 정상 평가되고 자동 추천 및 사용자 대화형 선택 단계로 원활히 진입함을 확인.
2. **IOG 게임과의 차이점 표기**:
   - `source['market_vs_game_distinction']`에 금융시장 가격과 IOG 게임 원본 주문량(`status_raw.txt`)의 차이를 명시하여 실전 의사결정 시 혼선을 방지함.

## 현재 시각·확정 일봉 구분 보완 (2026-11-06)

실행 시각을 유지한 채 P1은 XKRX 종가 확정 시점, P2는 UTC 일봉 종료(다음날09시 KST)를 적용한다. 최신 API 거래가격/시각은 확정 모델 입력과 분리한다. Yahoo P1 최근 일봉 Close 누락 시에만 기존 yfinance repair=True로 다시 조회하며 repaired 출처를 남긴다. 유효 확정 API 자료를 참고 CSV보다 우선한다. 과거 게임 재고 때문에 시장 cutoff를 과거로 되돌리지 않는다. 휴장일 P1은 직전 실제 거래일 자료를 쓰고 P2는 주말에도 조회한다.

GitHub 준비 정리: 사용하지 않는 P1_EXCLUDED_DATES import만 제거했다. 실제 시장 조회·대조·가용 시각·예측 입력 동작은 변경하지 않았다.
