# settings/time.py — Astra 1차 구현 기록 (2026-11-04)

대응 코드: [settings/time.py](time.py)

## 역할·실제 상태

KST, 일~토 계획 주간, KRX 세션·종가 시각. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

일요일 시작일 = reference − ((weekday+1) mod 7)일. next는 +7일. 관측은 available_at ≤ as-of, close_confirmed=true 조건. P1 close는 세션별 시각, P2 마감은 시세 입력 bar_end를 사용한다.

## 입력·출력 및 호출

ISO 시각/날짜, 휴장일 목록, 선택적 완전한 JSON 달력 → RunContext/MarketCalendar. 시간대 생략은 KST. JSON 달력은 start/end/sessions/known_at/source/(bool)verified 필요.

현재 공개/보조 진입점: `parse_date`, `parse_as_of`, `week_bounds`, `RunContext`, `build_context`, `MarketCalendar`, `date_range`.

## 변수·API·가용 시점·채택 이유

외생변수 없음. XKRX 달력은 규칙 정보이며 가격 특징량이 아니다. exchange_calendars 4.13.2 사용; 공식 KRX 대조/과거 공지 vintage는 자동 인증하지 않는다. 미설치 시 평일 가정 + scenario 경고. JSON verified=true여도 known_at이 as-of 이후면 거부. 백테스트는 공지 이전 origin을 제외한다. 요청 범위 처음이 휴장일이면 패키지 first_session 이전 날짜여도 정상 휴장 처리.

## 실제 검증과 한계

TimeTests 및 MarketTests: KST/UTC, 주간·연도 경계, 수능형 16:30 테스트 달력, 2018-05-07 휴장/05-08 개장, 2025-06-03 휴장 확인.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

## 근거·의존성·재시도

[exchange_calendars](https://github.com/gerrymanoim/exchange_calendars) · [KRX 거래일 안내](https://global.krx.co.kr/contents/GLB/06/0602/0602010201/GLB0602010201T1.jsp). 공식 문서/API 확인은 실가중치 실행 또는 변수 개선 검증과 별개다.

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.
