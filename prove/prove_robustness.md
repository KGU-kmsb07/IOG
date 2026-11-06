# prove/prove_robustness.py — Astra 1차 구현 기록 (2026-11-04)

## 2026-11-06 구조 교정 · 현재 적용 기준

기존 스트레스는 hypothetical_stress로 구분한다. 최종 계획의 수요±10% 두 시나리오는 전달받은 선택 알고리즘 재계획을 실제 호출해 생산/발주 전후·비용·순이익 차이·불가피 판매 미충족을 비교한다. 호출은 2건으로 제한하며 실측 충격/확률/전역 최적성으로 표시하지 않는다. 물리적 자재 부족·확정 지연은 일일 실제 state를 사용하는 기존 생산/발주 재계획에서 처리한다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


대응 코드: [prove/prove_robustness.py](prove_robustness.py)

## 역할·실제 상태

결정론적 규칙·수요 스트레스. 코드 구현 완료. 대형 모델 어댑터의 실가중치 실행 상태는 아래에서 별도로 구분한다.

## 실제 공식·알고리즘

기준,수요±10%,P2setup200/400만원,OT1배,부족비125,입고후생산,입고일구매비인식,lead+1일의10시나리오. min/mean/median 손익과 infeasible_fraction 계산.

## 입력·출력 및 호출

고정 선택 계획/상태/규칙 → 시나리오별 비용·품절·위반, 하방 손익. 리드타임 충격은 신규/확정 주문의 도착일도 함께 이동.

현재 공개/보조 진입점: `assess`.

## 변수·API·가용 시점·채택 이유

외생변수/API 없음. 임의 분포의 Monte Carlo가 아니라 명시한 스트레스 집합, 평균/중앙값은 확률적 기대값·VaR가 아니다. 규칙 시나리오의 상대 이익은 참고용.

## 실제 검증과 한계

동일 입력의 완전 동일 결과 테스트. 전체 선택 데모10시나리오 실행, 제약 위반과 최소 손익을 결과 JSON에 기록.

자동 테스트: `python -B -m unittest discover -s tests -v` 또는 CPU 패키지를 설치한 동일 Python. 전체 실험 로그는 [선택 의존성 환경 테스트](<../outputs/v2_evidence/tests_optional.log>)와 [기본 환경 테스트](<../outputs/v2_evidence/tests_stdlib.log>)에서 확인한다. 테스트 함수 위치는 [tests/test_dss.py](<../tests/test_dss.py>)이며 기존 입력 감사는 [tests/test_input_validation.py](<../tests/test_input_validation.py>)를 유지한다.

전체 연결 실험은 [합성 데모 결과](<../outputs/v2_evidence/20261104T153002040328_16092935/result.json>). 시작 2026-11-05, 종료 2026-12-04 포함 가정, 가상의 초기재고·시세와 실제 처리시간표. 같은 선택 세트의 증분 손익 -257,821,720, prove=True, live_ready=False. 이 수치는 실제 게임 손익이 아니다.

## 근거·의존성·재시도

검증 환경 Python3.14.7. 핵심 로컬 경로는 표준 라이브러리로 동작한다. 선택 CPU 환경 numpy2.5.4 / pandas3.1.0 / scipy1.18.1 / lightgbm4.7.0 / exchange_calendars4.13.2. 없는 선택 의존성은 해당 후보만 unavailable이며 설치 후 같은 명령으로 재시도. 원본 userinput 파일은 변경하지 않았다.
