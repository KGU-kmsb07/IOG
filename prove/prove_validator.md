# prove/prove_validator.py — Astra 1차 구현 기록 (2026-11-04)

## 2026-11-06 구조 교정 · 현재 적용 기준

game_orders는 원래 scheduled_arrival와 실제 delivered_date 또는 명시적 confirmed_arrival_date를 분리한다. 실제 확정 지연은 원래 납기를 유지하면서 새 입고일에 반영한다. 미입고 상태로 예정일이 지났고 새 확정일이 없으면 날짜를 만들지 않고 입력 부족 원인을 표시한다. 원본 STATUS는 변경하지 않는다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


대응 코드: [prove/prove_validator.py](prove_validator.py)

## 역할·실제 상태

원본 CSV 감사, 정규 시세·STATUS 검증, 참고 API. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

CSV: P1≥2018-05-05, 주말/사용자 제외2일/명시휴장/미확정당일 제외. 중복 전부 제외, 결측 거래량 None, OHLC 불일치는 표시. canonical: close_confirmed=true, available_at≥bar_end 또는 P1session_close, available_at≤as-of; P2는 Decimal의 정수부를 취해 부동소수점 반올림으로 1이 증가하는 경계도 방지한다. 어제/당일 확정 관측을 일괄 차단하지 않음.

## 입력·출력 및 호출

audit_market_csv의 기존 계약은 참고 CSV 전용으로 보존. load_market JSON은 메타데이터/관측 확정 정보 요구. load_state는 명시적 P1/P2/M1/M2/M3 비음수 정수 및 orders/production 목록 필요. 빈 STATUS≠0.

현재 공개/보조 진입점: `parse_number`, `parse_volume`, `read_holidays`, `MarketAudit`, `audit_market_csv`, `load_state`, `load_market`, `reference_observations`, `fetch_coinbase`.

## 변수·API·가용 시점·채택 이유

외생변수 생성 없음. fetch_coinbase: GET https://api.exchange.coinbase.com/products/BTC-USD/candles, start/end/granularity86400, [time,low,high,open,close,volume], 299일 단위 조회. 공개 키 없이 3일 실제 조회 성공. available_at=UTC봉끝+5분은 가정이며 항상 proxy. 게임 P2 원천으로 승격하지 않음. 시장 JSON은 통화/원천/가격종류/공개시각 확인 메타데이터를 요구. KRX 인증 시세 API는 미연동.

## 실제 검증과 한계

기존28테스트 보존 + canonical 동시점/미래/중복/상태 테스트. Coinbase 2026-11-01..03 3/3일 수신; 해당3일 결측률0%, 장기 누락률 미측정. 재배포권/호출쿼터·가격계약 미검증. 최초 sandbox DNS실패 후 승인된 읽기 전용 요청으로 성공.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

전체 연결 실험은 [합성 데모 결과](<../outputs/v2_evidence/20261104T153002040328_16092935/result.json>). 시작 2026-11-05, 종료 2026-12-04 포함 가정, 가상의 초기재고·시세와 실제 처리시간표. 같은 선택 세트의 증분 손익 -257,821,720, prove=True, live_ready=False. 이 수치는 실제 게임 손익이 아니다.

## 근거·의존성·재시도

[Coinbase candles 공식 API](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) · [Investing 차트 시각 안내 — CSV 시각 인증 근거는 아님](https://www.investing-support.com/hc/en-us/articles/115004047149-When-do-the-daily-candles-open-and-close-on-the-different-charts). 공식 문서/API 확인은 실가중치 실행 또는 변수 개선 검증과 별개다.

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.

## 실제 게임 기록 연결 (2026-11-05)

sectioned STATUS12개 섹션을 원문 셀/행 번호와 함께 읽는다. JSON 입력도 유지. 11/4일말 실제 재고를 11/5기초로 변환하고 미입고3건/미래 양수 생산4건을 연결. CUSTOM 순서와 정확한 snapshot_at은 만들지 않는다. AUTO는 관측 메타데이터만 보존하고 프로그램은 manual이다.

실제 회귀검증: `tests/test_actual_game.py`. `python -B IOG.py --mode validate-game --as-of 2026-11-04T18:00:00+09:00`으로 재현한다. 원본status_raw.txt 해시는 변경하지 않았다.


## v1.0 마감: 미래 Planned와 확정 기록 구분

원본 Planned 행에 status=Planned, editable=True 메타데이터를 추가했다. 파서는 여전히 실제 CUSTOM 순서를 생성하지 않으며 과거 장부/관측 검증과 기존 validate-* 모드는 유지한다. 실제 run에서 IOG.py가 이 메타데이터와 상태일을 확인해 변경 가능한 미래 행만 원본 보관 후 재계획 대상으로 옮긴다. 별도 JSON의 locked/명시되지 않은 생산 기록은 자동 해제하지 않는다. 원본 데이터 파일은 변경하지 않았다.

## 매일 갱신되는 AUTO 상태의 날짜 (2026-11-06)

META.sys_today는 시스템 날짜이고 일말 재고 날짜가 아니다. snapshot_date는 LEDGER_ENTRIES의 마지막 확정 날짜, 계획 시작은 max(sys_today, snapshot_date+1일)로 구분한다. 제공된 AUTO 팀 자료는 sys_today=11/6, 장부=11/5이므로11/6부터 시작하며 당일 M3 입고를 지난 입고로 오인하지 않는다. 실제 미래 생산이 없는 자료에는 미래 CUSTOM 순서 누락 표시를 붙이지 않는다. 다음날 동일 형식으로 갱신하는 회귀검사를 포함한다.
