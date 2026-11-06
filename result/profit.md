# result/profit.py — Astra 1차 구현 기록 (2026-11-04)

대응 코드: [result/profit.py](profit.py)

## 역할·실제 상태

규칙 출처·충돌과 단일 손익 계산. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

profit=revenue−purchase−ordering−setup−labor−fg_holding−material_holding−shortage−terminal. 노동시간 단위 h=floor(Cmax/100), regular=floor(7000/100), labor=100000*(min(h,70)+overtime_multiplier*max(h−70,0)). setup은 가동일에만. 초기 보유자산 구매비는 다시 비용 처리하지 않는 증분 손익.

## 입력·출력 및 호출

TXT 설정 + 명시적 JSON overrides → rules. order_cost/production_cost/summarize → 원장항목/합계/기초·기말잔액. AUTO와 공통 BOM은 사용자 지시에 따라 채택하지 않음.

현재 공개/보조 진입점: `load_rules`, `validate_rules`, `production_cost`, `order_cost`, `summarize`.

## 변수·API·가용 시점·채택 이유

외생변수/API 없음. P2 setup TXT400만원/PDF200만원, overtime multiplier2 가정, BACK_COST250/PDF사례125, 이벤트/긴급비/종료처리/할인은 unresolved. JSON resolution_evidence의 근거가 있는 항목만 해제, unresolved 배열 직접 덮어쓰기 금지. 이 기능은 외부 사실을 자동 검증하는 인증이 아님.

## 실제 검증과 한계

PDF 노동비 예시6680→660만원,8850→1060만원,9466→1180만원,9363→1160만원. 모든 시나리오에서 동일 비용 함수 사용.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

전체 연결 실험은 [합성 데모 결과](<../outputs/v2_evidence/20261104T153002040328_16092935/result.json>). 시작 2026-11-05, 종료 2026-12-04 포함 가정, 가상의 초기재고·시세와 실제 처리시간표. 같은 선택 세트의 증분 손익 -257,821,720, prove=True, live_ready=False. 이 수치는 실제 게임 손익이 아니다.

## 근거·의존성·재시도

게임 근거: 교수님 문제소개13쪽 BOM,14쪽 자재비/납기,17쪽 준비비·노동비,22~24쪽 비용/할인 사례; 매뉴얼8~9쪽 입고당일 투입·달력일,14쪽 Job1..N,24쪽 장부. 실제 TXT와 충돌하는 항목은 rules.unresolved 및 공통 충돌 문서에 유지. 연구 알고리즘 선택과 게임 규칙의 증거를 구분한다.

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.

## 재개 검증·오류 수정 (2026-11-04)

규칙 `resolution_evidence` 값에 False/True/null/숫자/목록/객체가 들어오면 ValueError로 거부한다. 이전 코드의 str(False)=="False"가 비어 있지 않아 P2 setup 충돌을 해결된 것으로 간주하는 오류를 재현 후 수정했다. 빈 문자열/공백 문자열은 미확정 상태를 유지한다. 명시적 근거 문자열은 사용자 기록이며 외부 사실 자동 인증은 아니다.

전체75개 테스트 통과(CPU 선택 의존성 환경). 정상 데모와 JSON 예제의 손익/보존식 검증을 다시 실행했고 기존 손익과 같았다. 최신 근거는 [재개 검증 manifest](<../outputs/v2_review/manifest.json>), [테스트 로그](<../outputs/v2_review/tests_optional.log>).

## 실제 게임 기록 연결 (2026-11-05)

기존 비용 공식은 유지. ordering_timing=order/receipt 옵션을 추가하고 일반 기본값은order를 보존. 실제 game replay에서는 M1 입고11/3의24450000원 구매비와1000000원 발주비가 함께 인식된 근거로 둘 다receipt를 적용한다. 전역 미확정 규칙을 임의로 해결 처리하지 않는다.

실제 회귀검증: `tests/test_actual_game.py`. `python -B IOG.py --mode validate-game --as-of 2026-11-04T18:00:00+09:00`으로 재현한다. 원본status_raw.txt 해시는 변경하지 않았다.


## 할인 경계·손익 재사용 검증 (2026-11-05)

매뉴얼22쪽0.0~1.0 실수 범위에 따라 할인율1.0/가격0을 허용하도록 경계 검사만 수정했다. 생산/BOM/잔업/입고일 비용/재고비 공식은 유지한다. discounted revenue는 min(stock,floor(response_demand))×price×(1−discount)로 계산하고 할인 적용일 외는0을 사용한다. 과거 관측 판매는 이미 실현된 수량이므로 수요반응을 다시 곱하지 않고 기록된 할인 가격만 한 번 적용한다.0%의 일별/전체 장부가 원래 기본 계획과 완전히 같고 실제 원본 게임 이익95,335,270원도 유지됐다. 기존 입력은 변경하지 않았으며 양수 관측 할인 재현 테스트는 별도 합성 fixture이다.

할인 평가의 기본 미래 이익340,456,960원과 P2 10% 낙관Δ+851,270원/무반응Δ−2,697,135원은 공통 엔진의 모의값이다. 매출이 아닌 최종Δ와 모든 비용 변화를 비교한다. 다음날 적용/종료일까지 평가·미래 일반/긴급 발주·입력 갱신·이중 계산 검증을 포함해143개 전체 테스트,16개 할인 테스트가 통과했다.

[전체 할인 결과](../outputs/discount_validation/summary.md) · [전체 테스트](../outputs/discount_validation/all_tests.log).

## 설정 연결 정리 (2026-11-06)

제품별 자재 사용 관계는 PDF BOM을 유지하고 비영(非零) 소요량은 M1/M2/M3_QTY_PER_ITEM에서 읽는다. EXT_PROD_COST는 정규 대비 추가 비율로 해석하여 overtime_multiplier=1+EXT_PROD_COST로 연결한다(현재1.0→PDF2배). PROD_JOB_CHANGE_COST도 읽어 같은 날 P1/P2 실제 생산이 모두 양수이면 공통 장부 setup에 하루 한 번 반영한다. 현재0이므로 기존 장부 결과는 변하지 않는다. 정수 설정은 소수점을 조용히 버리지 않고 검증한다. SAFETY_SERVICE_LEVEL은 정규근사 별도 설정, 생략 시0.95 가정이며 사용자 안전재고 비율과 다르다. 할인 반응·종료 정산 가정과 시장 종목 지원 범위는 이번에 바꾸지 않았다.

이번 수정의 실제 실행·전체207개 테스트·9개 재고 후보·설정 변경 검증: `outputs/20261106T080428768397_b59cd955/validation_summary.md`.
