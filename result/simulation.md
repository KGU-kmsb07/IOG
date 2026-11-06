# result/simulation.py — Astra 1차 구현 기록 (2026-11-04)

## 2026-11-06 구조 교정 · 현재 적용 기준

decision_signature는 ID나 같은 이익이 아니라 실제 생산 날짜·제품·Jobs·순서 및 발주 날짜·입고·유형·수량·지급 상태·할인을 비교한다. production_changes는 원래/수정 생산량과 전체 JobID를 남긴다. 입고일 변경은 committed이고 확정 근거가 있는 지연만 허용하며 신규 주문의 리드타임 변경은 허용하지 않는다. 장부 계산식은 유지한다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


대응 코드: [result/simulation.py](simulation.py)

## 역할·실제 상태

유일한 날짜별 상태 전이 엔진. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

기본 이벤트: 입고→생산/BOM소모→판매→일말보유비. FG_end=FG_start+production−sales; material_end=start+receipts−consumption. sales=min(FG,demand), lost=demand−sales(이월 backorder 아님). 재료부족 생산은 실행하지 않고 infeasible 표시. 옵션으로 입고/생산/판매 순서와 구매비 인식일 변경.

## 입력·출력 및 호출

명시적 시작재고/확정주문·생산, 일별 demand, 신규 production/orders, rules/calendar/tables → daily/ledger/totals/issues/미입고. 입력 불변. 실제 ZIP을 전달하면 sequence/Cmax를 다시 계산한다.

현재 공개/보조 진입점: `simulate`.

## 변수·API·가용 시점·채택 이유

외생변수/API 없음. 생산/주문 중복·날짜·리드타임·휴장·Job정수·1..N·최대재고·수요누락 검사. 수요누락은0으로 간주하지 않음. paid/ordering_paid로 기존 지출 중복 방지. lost-sales/event timing/종료 가치는 미확정 규칙으로 별도 표시.

## 실제 검증과 한계

SimulationTests: 단위/BOM·입고 당일 사용·부족·원장 합계·종료/할인, 시작자산 중복과 intraday 재고용량 검사. 현실 장부는 제공되지 않아 실현 이익 검증 미실시.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

전체 연결 실험은 [합성 데모 결과](<../outputs/v2_evidence/20261104T153002040328_16092935/result.json>). 시작 2026-11-05, 종료 2026-12-04 포함 가정, 가상의 초기재고·시세와 실제 처리시간표. 같은 선택 세트의 증분 손익 -257,821,720, prove=True, live_ready=False. 이 수치는 실제 게임 손익이 아니다.

## 근거·의존성·재시도

게임 근거: 교수님 문제소개13쪽 BOM,14쪽 자재비/납기,17쪽 준비비·노동비,22~24쪽 비용/할인 사례; 매뉴얼8~9쪽 입고당일 투입·달력일,14쪽 Job1..N,24쪽 장부. 실제 TXT와 충돌하는 항목은 rules.unresolved 및 공통 충돌 문서에 유지. 연구 알고리즘 선택과 게임 규칙의 증거를 구분한다.

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.

## 재개 검증·오류 수정 (2026-11-04)

미등록 product=P3의 생산을 정상 feasible로 통과시키는 오류와 계획 종료 후 신규 주문을 비용 없이 정상 처리하는 오류를 재현 후 수정했다. 미등록 생산은 invalid_product, 범위 밖 신규 주문은 invalid_order로 보고한다. 계획 안에 주문했지만 종료 후 도착하는 정상 미입고와 구분하며, 기존 Endgame 미입고 테스트도 유지했다.

전체75개 테스트 통과(CPU 선택 의존성 환경). 정상 데모와 JSON 예제의 손익/보존식 검증을 다시 실행했고 기존 손익과 같았다. 최신 근거는 [재개 검증 manifest](<../outputs/v2_review/manifest.json>), [테스트 로그](<../outputs/v2_review/tests_optional.log>).

## 실제 게임 기록 연결 (2026-11-05)

observed_execution=True인 실제 기록 재현에서만 produced_qty/jobs 일치와 양수 보고 Cmax를 사용한다. 계획용 기본 경로는 실제 순열과표를 요구한다. CUSTOM 순서를 FCFS로 대체하지 않았다. 재고/판매/생산/원가는 기존 단일 엔진을 재사용. 주문비 인식일 옵션을 지원한다.

실제 회귀검증: `tests/test_actual_game.py`. `python -B IOG.py --mode validate-game --as-of 2026-11-04T18:00:00+09:00`으로 재현한다. 원본status_raw.txt 해시는 변경하지 않았다.


## 할인 경계·손익 재사용 검증 (2026-11-05)

매뉴얼22쪽0.0~1.0 실수 범위에 따라 할인율1.0/가격0을 허용하도록 경계 검사만 수정했다. 생산/BOM/잔업/입고일 비용/재고비 공식은 유지한다. discounted revenue는 min(stock,floor(response_demand))×price×(1−discount)로 계산하고 할인 적용일 외는0을 사용한다. 과거 관측 판매는 이미 실현된 수량이므로 수요반응을 다시 곱하지 않고 기록된 할인 가격만 한 번 적용한다.0%의 일별/전체 장부가 원래 기본 계획과 완전히 같고 실제 원본 게임 이익95,335,270원도 유지됐다. 기존 입력은 변경하지 않았으며 양수 관측 할인 재현 테스트는 별도 합성 fixture이다.

할인 평가의 기본 미래 이익340,456,960원과 P2 10% 낙관Δ+851,270원/무반응Δ−2,697,135원은 공통 엔진의 모의값이다. 매출이 아닌 최종Δ와 모든 비용 변화를 비교한다. 다음날 적용/종료일까지 평가·미래 일반/긴급 발주·입력 갱신·이중 계산 검증을 포함해143개 전체 테스트,16개 할인 테스트가 통과했다.

[전체 할인 결과](../outputs/discount_validation/summary.md) · [전체 테스트](../outputs/discount_validation/all_tests.log).

## 동시 생산 설정 연결 (2026-11-06)

PROD_JOB_CHANGE_COST를 joint_production_cost로 읽고 실제 made P1/P2가 모두 양수인 날에만 setup에 한 번 추가한다. 실패/수량0 생산에는 동시 생산비를 부과하지 않는다. 기존 품절비·입고일 비용·보유비 계산은 유지한다. 현재 설정0의 원본 장부 재현은 불변이다.

이번 수정의 실제 실행·전체207개 테스트·9개 재고 후보·설정 변경 검증: `outputs/20261106T080428768397_b59cd955/validation_summary.md`.
