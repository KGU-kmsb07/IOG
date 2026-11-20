# 인수인계 — IOG 5.0.4 작업 (2026-11-20)

다음 작업자(사람)가 이 파일만 읽고 이어갈 수 있게 정리했습니다. **커밋은 하지 않은 상태**입니다(`git status`로 변경 확인).

## 1. 상태 요약

| 항목 | 상태 |
| :--- | :--- |
| 코드 수정 | 완료 |
| `pytest` | 26/26 통과 (`python -m pytest -q tests/`) |
| 오늘 STATUS 실행 | 통과 — `python IOG.py --yes --discount none` → `outputs/20261120_154434_879f07da/` |
| 과거 재현 (종료일까지 계산 방식) | **미검증** — 라운드 첫날(34일 구간) 계산이 30분 넘게 끝나지 않아 중단 |
| 커밋 | 안 함 |

## 2. 이번에 바꾼 것 (피드백 대응)

1. **자재 하한 시작일** (`ordering.py`): M2 안전재고 하한을 일반 리드(8일)부터. 긴급 발주는 생산이 끊길 때만.
2. **입력 완료 생산일 고정** (`IOG.py`, `safety_stock.production_plan`, `ordering.plan_supply`): 입력 주간 이전 Planned 행은 입력값으로 고정.
   Planned 행이 빠진 날은 오류로 중단(추정 안 함).
3. **부분 생산** (`simulate.feasible_jobs`): 자재가 닿는 Job 수만 생산. M2 공용 부족 시 **두 제품에 똑같이 분할, 나머지는 버림(1001 → 500·500)**,
   한쪽이 몫보다 덜 쓰면 남는 양은 다른 쪽이 씀 — 교수님 확인 규칙. 시뮬레이터는 자재 부족에도 멈추지 않음.
   발주 MILP는 삭감을 앞날일수록 비싸게(`penalty × (1+T−i)`) 둬 게임처럼 날짜 순서로 자재를 쓰게 함.
4. **발주 입력일 구분** (`report.instruction_rows`, `entry_quantity`): 오늘 발주만 "지금 입력", 이후는 "예정".
   같은 날 이미 입력된 발주가 STATUS에 있으면 합계를 안내(게임은 덮어씀).
5. **롤링 호라이즌** (`IOG.py`): 매 실행 지금 ~ 종료일 전체 계획, 입력은 오늘 발주 + 입력 주간 생산. 보고서는 전체 날짜를 한 표로.
6. **손익 탭**: 원장 실적 + 계획을 이어 붙인 엑셀형 누적표, 누적 흑자 전환일 카드. (`simulate.ledger_daily`)
7. **과거 게임 재현 테스트** (`tests/test_core.py::test_replay_reproduces_game_history`): 실제 입력값으로 11/01~11/19를 다시 돌려
   매일 생산량·재고·금액이 원장과 전부 일치.
8. **죽은 코드 정리**: 없는 모듈 `prove.prove_validator` import·BTC 거래량 수집, 감사용 미사용 함수, `MarketCalendar` 미사용 인자,
   `RunContext.to_dict`, `MIN_STOCK`, 모델 파일의 `checkpoint`/`drop_dispersion`/`STRATEGIES`, `optimize_orders` 목적함수 반환값,
   `userinput/safestocksetting.txt`.
9. **README**: 5.0.4 반영 + 하단 `===== 보고서 대비 =====` (SCM 9조 양식 00~05).

## 3. 남은 일 (우선순위 순)

1. **[중요] 긴 구간 발주 MILP 속도 확인.** 라운드 초반(종료일까지 30일 이상)에 `optimize_orders`가 매우 느릴 수 있음.
   오늘(15일 구간)은 문제없음. 확인 방법:
   ```bash
   cd IOG && python -u -c "...optimize_orders를 15/22/34일로 시간 측정..."
   ```
   느리면 대안: HiGHS `options={'time_limit': 60, 'mip_rel_gap': 0.01}`을 `milp()`에 전달(결과 품질 확인 필요),
   또는 발주 MILP만 `오늘 + M2 일반 리드 + 7일`까지로 제한(이전에 논의한 안).
2. **과거 재현을 종료일까지 방식으로 다시 실행** → README 04절 숫자 갱신.
   ```bash
   cd IOG && python -I handoff/counterfactual.py . /tmp/cf.json > /tmp/cf.log 2>&1
   ```
   (1번이 해결되지 않으면 끝나지 않음. 현재 README 04절 숫자는 "다음 주 일요일까지" 방식 결과이며 그렇게 표기해 둠 —
   원본: `handoff/counterfactual_result_next_sunday.json`)
3. **JobID 골라 담기 구현 여부 결정** (사용자 결정 대기). 측정: 차주 인건비 1,270만 원 절감(`handoff/jobid_result.txt`,
   재측정 `python -I handoff/jobid_measure.py . 'P1:0:113,P2:0:65,...'`). 구현 시 `scheduling.schedule`에서 `jobs = range(n)` 대신
   후보 선택 + 보고서 JobID 출력이 1-based 원래 ID를 쓰도록.
4. 커밋 (사용자 확인 후).

## 4. 확정된 게임 규칙 (코드·PDF로 확인, 다시 묻지 말 것)

- 설정 파일(`IOG_program_setting.txt`)이 기준. 문제소개 PDF의 P2 셋업 200만 원은 개정 전 값 → 400만 원이 맞음.
- 부분 생산: 그날 생산 직전 자재 ÷ Job당 소요를 내림. 과거 6건(11/03·05·06·10 M1, 11/13·14 M3) 전부 일치.
- 초기 자재는 라운드 전날(10/31) NORMAL 입고 기록으로 들어옴.
- 게임은 임의 JobID를 받음(1..n 아니어도 됨).
- 발주는 당일 하루분만 입력, 재입력 시 덮어씀. 과거 입고는 전부 전량·예정일.
- 처리시간표는 제품(t=P1, t2=P2) × 요일 7개 = 14개, 날짜마다 `tables[제품][요일]` 사용.

## 5. 다음 세션 시작 문구 예시

> IOG/handoff/HANDOFF.md 읽고 "3. 남은 일" 1번부터 이어서 해줘.
