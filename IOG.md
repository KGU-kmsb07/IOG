# IOG.py 1:1 상세 설명 문서

## 사용자 흐름 순서 교정 (2026-11-06)

사용자 의사결정 순서는 수요예측 → 재고 확인·자재발주 → 생산계획 → 할인 → Endgame → 최종 입력이다. STAGES는 demand.P1/P2, inventory, ordering, production.P1/P2, discount, endgame 순으로 유지한다. 자재 소요를 구하는 내부 가생산은 기존 선택 또는 명시된 daily:neh를 쓰며 최종 사용자 선택으로 기록하지 않는다. 발주 검토 뒤 선택한 재고·발주 정책으로 생산 후보를 비교하고, 최종 생산 선택 뒤 같은 정책으로 수량·입고·손익을 재계산한다. 생산 변경은 재고·발주 정책 선택을 지우지 않으며 실제 수량은 입력이 바뀌므로 캐시 키에 따라 재계산한다. 재고/발주 정책 변경은 이후 생산·할인·Endgame 선택을 무효화한다. 아래 이전 기록의 생산 우선 순서보다 이 절이 우선한다.

## 2026-11-06 구조 교정 · 현재 적용 기준

Naive는 평가 전용이며 번호·CLI·저장 선택·자동 추천에서 제외한다. 수요 변경 시 두 생산 비교와 모든 후속 선택을 무효화하고, P1 생산 변경 시 상대 제품 계획에 의존하는 P2도 재검토한다. 생산 메뉴는 순서 알고리즘 9개(SPT 2종 포함)를 먼저 비교하고 로트 4종을 별도로 선택한다. 실전 생산 순위는 공통 상태·전체 수요·동일 상대 제품 계획·공통 MRP/일반·긴급 조달 조건의 시뮬레이션 순이익이다. 재고 단계 이전 비교의 조달 조건은 명시된 공통 기준이며, 이후 사용자 발주 선택에 따라 다시 계산한다. 원래/조정 생산량·날짜·정확한 JobID를 출력한다. 재계획과 Endgame에 선택한 생산·재고·발주 ID를 전달한다. HTML은 기존 기능만 유지하고 생성 실패가 CSV 저장·터미널 입력값을 막지 않게 했다.

기존 실험 기록은 아래에 보존한다. 현재 동작은 이 절과 Python을 기준으로 확인한다.


## 시세 표시와 예측 cutoff 분리

마지막 상태 검토에서는 load_auto_market의 quote_as_of로 원래 실행시각을 전달한다. 따라서 P1/P2 최근 거래가격은 실행 시점의 API에서 확인하되 예측 입력 병합은 context.as_of의 과거 cutoff를 유지한다. 최근 quote는 별도 표시용이며 생산·손익에 직접 주입하지 않는다. 자세한 수신/주말/UTC 일봉 규칙은 prove/market_fetcher.md를 참조한다.

## 자정 이후 마지막 상태의 전체 검토 유지 (2026-11-06)

실제 검증: as-of 옵션 없이11/6 현재 시각으로 실행해 자동 검토 모드에서8개 선택창을 전부 통과했다. 원본 게임 데이터·시장 CSV와 기존 가중치/전략을 사용했으며 데모가 아니다. 수요 각11개/생산 각37개/재고9개/발주4개/할인3개/Endgame17개 후보를 비교했다. all_stages_selected/prove.passed=True, game_inputs_ready=False, scenario CSV/HTML 생성·manual CSV 미생성 확인. 기존 관측 순이익95,335,270원 보존, 검토안 모의 이익406,312,050원. 결과는 outputs/html_validation/automatic_snapshot_review/20261106T013126234064_37ff2885/review_validation.json, 상위 폴더 terminal.log. 날짜/기존 선택/CLI/표시 관련16개 테스트29.473초 통과 후 추가 검토 경고 테스트를 포함한 HTML7개 재확인으로 관련17개 사례를 검증했다.

일반 run에서 상태 날짜가 실행 날짜보다 이전이라는 이유만으로 유효한 원본 상태를 None으로 버리던 처리를 수정했다. state_planning_context는 원본 상태/재고를 그대로 보존하고, 그 상태 날짜 말일시각(23:59:59.999999 KST)을 **회고적 검토의 정보 cutoff**로 사용한다. 이는 원본의 실측 관측시각을 새로 주장하는 것이 아니다. requested_as_of/state_date/forecast_as_of/basis를 snapshot_review에 기록하고 게임 달력 및 시장 입력도 해당 cutoff로 처리한다. 현재 날짜의 미확정/이후 관측을 과거 계획에 넣지 않는다. 기존 모델/생산/재고/발주/할인/Endgame 알고리즘은 같은 방식으로 실행한다.

검토 결과는 all_stages_selected가 되어도 game_inputs_ready=False, stale_status_review_only로 표시해 scenario_instructions.csv와 검토용 HTML만 생성한다. 오늘 재고로 임의 승격하거나 실제 입력용 manual_instructions.csv를 생성하지 않는다. HTML에도 실제 실행 시각·마지막 상태 기준 및 최신 실적 미반영을 표시한다. 최신 상태가 입력되면 context를 바꾸지 않는 기존 정상 경로로 동작한다. backtest 등 다른 모드는 기존 날짜 검증을 유지한다. 날짜 보정/원본 불변/최신 상태 무변경 및 검토용 HTML의 확정 입력 차단을 회귀 테스트했다.

## 실제 원본의 전체 선택 흐름 확인 (2026-11-06 후속)

11/6 실행에서 수요만 표시되던 직접 원인은 11/5 STATUS를 오래된 것으로 판정해 state=None으로 만들고 pipeline이 수요 선택 직후 반환했기 때문이다. 이후 기능은 삭제되지 않았다. 입력 부족일 때도 각 생산·재고·발주·할인·Endgame의 보류 사유를 출력하고, 계산을 시작하는 단계명을 먼저 표시하도록 보완했다. 오래된 상태를 최신 재고로 변조하거나 제약을 완화하지 않았다.

원본 상태와 맞는 as-of=2026-11-05T21:57:59.634962+09:00으로 실제 대화형 CLI를 실행했다(데모 아님). P1/P2 수요 각11개, P1/P2 생산 각37개, 재고9개, 발주4개, 할인3개, Endgame17개 비교표를 거쳐8개 선택창을 실제 통과했다. 명시적 검증 선택은 naive/naive, daily:ils/daily:annealing, ww.none, milp, none, keep이었다. all_stages_selected/game_inputs_ready/prove.passed 모두True, 최종 CSV와HTML 생성 성공. 모의 잔여 이익406,312,050원으로 실현 이익이나 최고 전략 선정 결과로 주장하지 않는다. 결과: outputs/html_validation/original_snapshot_review/20261106T005402237227_45a619fa/review_validation.json 및 같은 상위 폴더 terminal.log. 관련 선택/재계산11개 테스트4.216초 통과. 11/6 현재 기준 전체 실행은 여전히 최신 실제 게임 상태가 필요하다.

## 원래 터미널 흐름 복원 및 P1 실패 수정 (2026-11-06)

사용자 요청에 따라 make_parser/main/Decisions를 HTML 추가 전 Windows 백업과 함수 단위로 정확히 복원했다. 직전 추가했던 기본 대화형 변경·reviewed 상태·저장 선택 재확인 로직과 --no-interactive 옵션은 철회했다. 무인자 python IOG.py는 원래처럼 대화형이며 옵션 실행은 기존 --interactive로 선택한다. HTML은 기존 최종 저장 이후의 보고서로만 유지한다. 할인·발주의 날짜별 보고 기능은 보존한다.

실제 11/6 00:09 및 00:18 실행 결과에서 P1 전9개가 유한 양수 관측 오류로 실패해 P1 선택창이 생략됐다. 원인은 실제 yfinance의 11/5 P1 Close=NaN이 확정 입력으로 통과한 것이며 HTML 생성 자체의 영향으로 확인된 것은 아니다. prove.market_fetcher에서 비유한/비양수 종가를 제외·기록·알림하도록 최소 수정했다. 실제 API/CSV 로드 후 P1 naive/sma3/wma3.recursive의 예측 성공, 해당 후보의 실제 터미널 번호1 선택을 확인했다. 모델 코드 변경·결측 보간 없음. 관련24개 테스트5.609초 통과. 증거: outputs/html_validation/p1_actual_recovery.json 및 p1_selection.log.

원본 STATUS가 11/5 기준인 상태에서는 11/6 시작 재고로 확정하지 않는다. 최신 게임 상태가 없으므로 이번에 11/6 원본 기반 전체6단계 성공을 주장하지 않는다.

## 날짜별 할인 사전 계획 연결 (2026-11-05)

일반 pipeline의 할인 단계는 기존 다음 날 단일 `optimize` 대신 같은 모듈의 `optimize_schedule`을 호출한다. 현재 예측·기본 계획을 보존하고 내일부터 다음 주 일요일까지 날짜별 탐색 및 결합 일정 시뮬레이션/재계획을 수행한다. 선택한 전체 할인 경로를 기존 Endgame 캐시·시뮬레이션·CSV에 전달한다. 터미널은 적용일·입력일·제품별 값을 나열하고 HTML은 오늘부터 해당 일요일까지 별도 펼친 표를 제공한다. 게임에 자동 제출하지 않는다. 기존 validate-discount 단일 날짜 모드는 유지한다.

실제 기존 실행 입력을 재사용한 검증은 `outputs/20261105_discount_schedule_1793888822640476853`에 저장했다. 11/6~15 각 날짜 탐색 및 5% 전 기간 재계획 후에도 손익 개선이 없어 무할인 유지399,199,810원(모의 잔여 이익, Δ0원)이다. Endgame keep·최종 CSV/HTML 연결과 손익 검증 통과. 할인·HTML·기존 통합 UI30개 테스트 통과. 이번 보완에서 시장 API/수요 모델을 새로 실행한 것으로 주장하지 않는다.

## 1. Python 파일 정보
- **대응 Python 경로**: `IOG.py`
- **역할**: IOG 2.0 중앙 의사결정지원시스템(DSS) 파이프라인 조율, 단계별 전략 비교·추천·선택 및 재계산 엔진
- **구현 상태**: COMPLETE (완전 구현)
- **마지막 검증 결과**: 최신 구조 교정 및 실제 실행 검증은 상단 현재 적용 기준과 README의 실행 기록 참조

## 2. 알고리즘 개요
- **알고리즘 이름**: Multi-Stage Interactive DSS Pipeline & Dependency Invalidation Engine
- **목적**: 수요예측부터 생산, 재고, 발주, 할인, Endgame까지 8개 단계의 의사결정을 연쇄적으로 비교·평가하고, 사용자의 선택에 따라 하위 단계를 일관성 있게 자동 갱신
- **해결하는 문제**: 단계 간 의존성 불일치(예: 수요예측 변경 시 하위 생산/발주 계획 미반영) 방지 및 전체 공급망 손익의 단일 뷰 제공
- **적용 대상**: 전체 IOG 게임 시스템

## 3. 수학적 공식 및 파이프라인 DAG
- **8단계 파이프라인 흐름**:
  $$\text{Data} \rightarrow \text{Demand(P1, P2)} \rightarrow \text{Production(P1, P2)} \rightarrow \text{Inventory} \rightarrow \text{Ordering} \rightarrow \text{Discount} \rightarrow \text{Endgame} \rightarrow \text{Prove}$$
- **의존성 무효화 (Dependency Invalidation)**:
  - $\text{demand.P1}$ 변경 시 $\rightarrow$ `production.P1`, `production.P2`, `inventory`, `ordering`, `discount`, `endgame` 무효화 (두 제품의 공통 제약 비교를 갱신)
  - $\text{demand.P2}$ 변경 시 $\rightarrow$ `production.P1`, `production.P2`, `inventory`, `ordering`, `discount`, `endgame` 무효화 (두 제품의 공통 제약 비교를 갱신)
- **추천 기준 (Recommendation Criteria)**:
  - 수요 단계: Walk-forward validation 구간 최소 MAE 모델 자동 추천
  - 생산 단계: 전체 수요·자재·동일 조달 조건의 시뮬레이션 예상 순이익 최대 전략 추천
  - 재고/발주/엔드게임: IOG 게임 전체 누적 순이익(Profit) 최대 전략 자동 추천
  - 할인 단계: 탄력성 불확실성을 고려하여 기본값으로 `none` 추천 (사용자 명시 선택 유도)
- **코드 대응 클래스 및 함수**: `Decisions`, `pipeline`, `inventory_candidates`, `ordering_candidates`, `best_id`, `run_application`

## 4. 사용 라이브러리
- **라이브러리 이름**: Python Standard Library (`argparse`, `csv`, `datetime`, `hashlib`, `json`, `pathlib`, `tempfile`)
- **실제 사용 버전**: Python 3.10+
- **설치 방법**: 기본 내장 (추가 설치 불필요)
- **실행 환경**: CLI 대화형(interactive) 및 배치(batch) 모드 완전 지원

## 5. 외생변수·특징량·운영 입력
| 변수명 | 구분 | 출처 | 선정 사유 | 적용 목적 | 적용 방식 | 가용 시각 | 검증 결과 | 채택 여부 |
|---|---|---|---|---|---|---|---|---|
| `--mode` | 운영 인자 | CLI 인수 | 실행 모드 선택 | audit / run / backtest / fetch-btc 제어 | 명령행 인자 | 실행 시 | 다목적 CLI 제공 | 채택 |
| `--as-of` | 운영 제약 | CLI 인수 | 시간 여행 방지 기준시각 | 미래 정보 누출 차단 | KST ISO 타임스탬프 | 실행 시 | Point-in-time 강제 | 채택 |
| `--status-file` | 운영 입력 | `userinput/IOG_gamedata/status_raw.txt` | 실제 게임 상태 원천 | 기초 재고/미입고/확정생산 파악 | 정규화 파서 연동 | 게임 당일 | 실게임 상태 로드 | 채택 |
| `--rules-file` | 운영 입력 | `IOG_program_setting.txt`| 게임 비용 및 제약 규칙 | 시뮬레이션 원가 산출 | 정규화 dict | 게임 룰 확정 | 일관된 규칙 적용 | 채택 |
| `--processing-zip`| 운영 입력 | `ProcessingTimeTable_P1_P2.zip`| 실제 플로우숍 시간표 | Makespan 정밀 산출 | ZIP 내 CSV 직접 파싱 | 게임 룰 확정 | 14개 표 해시 검증 | 채택 |

## 6. 모델 실행 방법
- **입력 데이터 형식**: CLI 옵션 및 userinput 파일
- **주요 실행 명령**:
  ```bash
  # 0. 직접 실행 (더블클릭 또는 IDE 실행 버튼): 인자 없이 실행 시 대화형 전략 선택 기본 모드로 자동 진입
  python3 IOG.py

  # 1. 입력 무결성 감사 (Audit 모드)
  python3 IOG.py --as-of 2026-11-04T18:00:00+09:00

  # 2. 전체 전략 비교 및 데모 기준 세트 실행 (Run 모드)
  python3 IOG.py --mode run --demo --demo-select --as-of 2026-11-04T18:00:00+09:00 --backtest-weeks 2

  # 3. 대화형 전략 선택 모드 (Interactive 모드)
  python3 IOG.py --mode run --demo --interactive --as-of 2026-11-04T18:00:00+09:00
  ```

## 7. 실험 및 성능
- **의존성 무효화 및 캐시 재사용 검증**:
  - `demand.P1`을 `wma3.recursive`에서 `naive`로 변경 시, `production.P2`의 연산 결과가 캐시에서 즉시 재사용되어 95% 이상의 연산 시간 절감 확인.
- **보고서 발행**: 실행 완료 시 `result.json`, `comparisons.csv`, `backtest.csv`, `manual_instructions.csv` 자동 생성.

## 8. 한계와 미완성 항목
- 게임 AUTO 모드 및 Streamlit UI는 교수님 규칙 및 수동 의사결정 원칙에 따라 명시적으로 배제하고 CLI 및 구조화된 JSON/CSV 출력을 유지함.

## 베타 통합 기록 (2026-11-05)

베타 --mode ablate / --exogenous-file / --experiment-family를 추가. 전체24개 후보/제품과 실패 모델군 재시도를 지원하며 기존모델은 보존. 결과지표와 원시예측 CSV출력. run에서 exogenous-file을 명시하면 베타 후보도 비교/선택 가능하다. 외생데이터·모델 옵션·평가 주수를 입력 해시에 포함해 resume 선택의 잘못된 재사용을 막는다. --mode validate-game은 실제 STATUS재현 경로. 게임 검증을 run에도 첨부하되 미래 순서/정확한 타임스탬프 부재를 경고한다.

2026-11-05 베타 실험. as-of 2026-11-04 18:00 KST, origin 2026-08-08~10-24 토요일12개, 다음 일~토7일. 앞6주는 validation, 뒤6주는 test. P1은 XKRX 거래일55개(검증29/시험26), P2는 매일84개(42/42). 모든 후보는 제품별 같은 원시 관측 최대1024개와 같은 origin/목표84개 셀을 사용했다. 휴장0은 주 오차 지표에서 제외한다. 마지막 가용 관측부터 계획일까지 bridge 예측을 먼저 수행한다.

입력 종가는 Investing 참고 CSV이다. 현재 자료로 실제 게임 수요의 장기 성능을 인증하지 않는다. 외생변수는 공식 API에서 확보했지만 역사적 vintage/실제 발표시각이 완전히 보존된 데이터는 아니다. 모든 후보가 같은 보수적 가용성 정책을 사용한다. 단일 홀드아웃에서 관찰한 변화이며 통계적 유의성/실전 수익 개선은 검증하지 않았다.

변수 선택은 validation MAE만 사용한다. 선택된 후보의 test MAE가 개선되고 RMSE가 기준의105% 이하, |Bias|가125% 이하일 때만 베타 채택 후보로 등록한다. 실패하면 기존 모델을 유지하며 test가 더 좋은 다른 후보로 바꾸지 않는다. 기존 모델 ID와 사용자 선택 권한을 유지한다.

재현 명령은 README의 베타 실험 항목. 실제 검증·실패·추론 버전/가중치/선정 근거는 outputs/beta_features/final/result.json과 각 수요 모델 MD에 기록했다.

## 현재 Python/MD 대응 (32개)

현재 문서는 Python과 같은 폴더의 같은 이름 MD에 기록한다. 이전 임시 보관소를 재생성하지 않는다.

| Python | 대응 MD |
|---|---|
| `IOG.py` | [IOG.md](IOG.md) |
| `Lib_installer.py` | [Lib_installer.md](Lib_installer.md) |
| `model/demand/chronos2.py` | [model/demand/chronos2.md](model/demand/chronos2.md) |
| `model/demand/exogenous.py` | [model/demand/exogenous.md](model/demand/exogenous.md) |
| `model/demand/lightgbm.py` | [model/demand/lightgbm.md](model/demand/lightgbm.md) |
| `model/demand/technical.py` | [model/demand/technical.md](model/demand/technical.md) |
| `model/demand/timesfm.py` | [model/demand/timesfm.md](model/demand/timesfm.md) |
| `model/demand/wma3.py` | [model/demand/wma3.md](model/demand/wma3.md) |
| `model/discount/demend_response.py` | [model/discount/demend_response.md](model/discount/demend_response.md) |
| `model/discount/discount_optimization.py` | [model/discount/discount_optimization.md](model/discount/discount_optimization.md) |
| `model/endgame/endgame_optimization.py` | [model/endgame/endgame_optimization.md](model/endgame/endgame_optimization.md) |
| `model/inventory/dynamic_lot.py` | [model/inventory/dynamic_lot.md](model/inventory/dynamic_lot.md) |
| `model/inventory/eoq_rop.py` | [model/inventory/eoq_rop.md](model/inventory/eoq_rop.md) |
| `model/inventory/mrp.py` | [model/inventory/mrp.md](model/inventory/mrp.md) |
| `model/inventory/safety_stock.py` | [model/inventory/safety_stock.md](model/inventory/safety_stock.md) |
| `model/ordering/normal_emergency.py` | [model/ordering/normal_emergency.md](model/ordering/normal_emergency.md) |
| `model/ordering/ordering_optimization.py` | [model/ordering/ordering_optimization.md](model/ordering/ordering_optimization.md) |
| `model/production/dispatching.py` | [model/production/dispatching.md](model/production/dispatching.md) |
| `model/production/local_search.py` | [model/production/local_search.md](model/production/local_search.md) |
| `model/production/lot_sizing.py` | [model/production/lot_sizing.md](model/production/lot_sizing.md) |
| `model/production/makespan.py` | [model/production/makespan.md](model/production/makespan.md) |
| `model/production/metaheuristics.py` | [model/production/metaheuristics.md](model/production/metaheuristics.md) |
| `model/production/neh.py` | [model/production/neh.md](model/production/neh.md) |
| `model/production/spt.py` | [model/production/spt.md](model/production/spt.md) |
| `prove/benchmark.py` | [prove/benchmark.md](prove/benchmark.md) |
| `prove/market_fetcher.py` | [prove/market_fetcher.md](prove/market_fetcher.md) |
| `prove/prove_robustness.py` | [prove/prove_robustness.md](prove/prove_robustness.md) |
| `prove/prove_simulator.py` | [prove/prove_simulator.md](prove/prove_simulator.md) |
| `prove/prove_validator.py` | [prove/prove_validator.md](prove/prove_validator.md) |
| `result/profit.py` | [result/profit.md](result/profit.md) |
| `result/simulation.py` | [result/simulation.md](result/simulation.md) |
| `settings/time.py` | [settings/time.md](settings/time.md) |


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

증거: [전체 결과](outputs/context_optimization/final/result.json), [후보별 점수](outputs/context_optimization/final/context_scores.csv), [전체 지표](outputs/context_optimization/final/phase_metrics.csv), [최종 테스트](outputs/context_optimization/all_tests_final.log).


## 생산관리 검증 연결 (2026-11-05)

`IOG.py --mode validate-production`은 새 예측을 수행하지 않고 실제 STATUS를 기존 파서로 읽어 `validate_production_strategies(document,rules,tables)`를 호출한다. 원본 실제 장부 검증, 생산량 고정 순서 비교, 동일 판매 작업부하의 로트 비교를 기존 simulate/verify로 실행한다. 제품별 기존 Decisions.choose 선택과 선택 계획의 전체 재계산을 연결했다. `--interactive` 또는 `--select production.P1=... --select production.P2=...`를 지원한다. 미선택은 comparison_preview이고 명시 선택도 관측 판매 작업부하의 모의 결과다. 출력은 result.json, production_sequences.csv, production_lots.csv 및 기존 comparisons.csv이다.

검증 자료는 `userinput/IOG_gamedata/status_raw.txt`의 2026-11-01~04 실적이다. 시작 완제품은 최초 기말재고·생산·판매로 재구성한 0/0이고, 초기 자재는 원본 이동 기록의 M1=300,000/M2=3,000,000/M3=500,000이다. M1 815,000개의 11/03 입고 및 나머지 고정 발주 내역을 모든 비교에서 동일하게 유지했다. 비용은 실제 장부와 일치한 입고일 구매/주문비 인식 규칙을 사용했다.

① 순서 비교는 날짜별 실제 생산량을 고정하고 FCFS, SPT(설비1/총합), LPT, NEH, Local Search, SA, GA, ILS를 각각 실행했다. 제품·요일별 표와 Job 집합 1..N은 같고 순서만 달라진다. 9전략×8개 날짜/제품 행=72행이며, 양수 생산 7건×9=63개 순서를 실제 계산했다. 실제 CUSTOM 순서가 없어 관측 Makespan을 독립 재현했다고 주장하지 않는다.

② 로트 비교는 같은 일별 실현 판매량을 고정 작업부하로 넣고 4개 기존 로트 정책×9개 시퀀서를 제품별 36개씩 실행했다. 양제품에 같은 조합을 적용한 36개 전체 장부를 계산했고, 18개는 feasible, cycle3/weekly 18개는 자재 부족으로 infeasible이었다. 부족을 숨기거나 발주·기초재고를 늘려 해결하지 않았다. 불가능 조합의 장부는 실패 경로 진단이며 실행 가능한 이익 순위에서 제외한다. 제품별 서로 다른 조합의 최종 선택도 기존 `Decisions`와 단일 `simulate`로 다시 검증한다.

생산비는 U=floor(Cmax/100), R=floor(7000/100)=70일 때 `setup[p] + 100000*(min(U,R)+2*max(0,U-R))`이며, 생산하지 않으면 0이다. P1 셋업 5,000,000원/P2 4,000,000원이다. 두 라인은 별도 Cmax로 계산한다. Cmax>7000은 생산 불가가 아니라 잔업 대상이다. 원시 잔업시간과 비용을 매기는 100단위 버림 잔업을 별도로 기록했다. 외주비나 8시간 기준 계산은 사용하지 않는다.

1 Job=1,000개, 0~500 Jobs/제품/일, Job 1..N 순열, P1 XKRX 개장일/P2 주말 포함을 적용했다. BOM은 P1=(M1 1,M2 2), P2=(M2 2,M3 1)/완제품 1개이다. 당일 입고→생산→판매→기말 재고비 순서를 기존 시뮬레이터에서 재사용했다. 예측 성능이나 과거 공개 빈티지의 미검증은 이번 생산 검증을 막지 않으며 수요예측 Python은 수정하지 않았다.

관측 장부 재현: 매출 275,101,500원/비용 179,766,230원/순이익 95,335,270원으로 정확히 일치했다. 고정량 비교의 9개 장부는 자재 소모·판매·기말 재고가 관측 재현과 같고, 생산비만 달라졌다. 가능한 로트 18개 모두 생산단계 비용(셋업+노무+완제품 보관+결품)과 전체 장부의 같은 비용 소계가 일치했다.

동일 실제 생산량에서 NEH 계열의 생산비는 143,000,000원으로 FCFS 158,800,000원보다 15,800,000원 낮았다. 다만 실제 관측 생산비 140,600,000원보다는 2,400,000원 높다. 이번 유한 예산 탐색으로 게임의 과거 CUSTOM 성과를 이겼다고 표시하지 않는다. Local Search/ILS가 Cmax를 추가로 줄였지만 100단위 버림 때문에 생산비는 NEH와 같았다.

로트 비교의 최고 모의 순이익은 daily:NEH/Local Search/SA/GA/ILS의 99,084,270원으로 동률이었다. 이 경우 생산량은 P1 666,000/P2 311,000개로 관측 685,000/320,000개와 다르다. 관측 대비 +3,749,000원은 같은 관측 판매량을 작업부하로 쓴 모의 차이이며 실제 수요 미관측·4일의 짧은 기간 때문에 실현 개선이나 미래 최적 정책으로 주장하지 않는다. 최종 사용자는 비교 후 직접 선택한다.

순서 함수의 기존 예산은 LS=32 job 재삽입 평가, SA=64 이웃, GA=64 fitness 평가(초기 population 20 포함), ILS=64 재삽입 평가, seed=42이다. 서로 다른 알고리즘의 평가 단위가 같다는 뜻이 아니며 예산·하이퍼파라미터는 이번에 최적화하지 않았다. 전체 실제 CLI 검증은 21.65초였다. 시간은 해당 CPU 실행 측정값이고 100ms 보장이나 전역 최적성 보장이 아니다.

매뉴얼 15~18쪽 예시 숫자는 현재 ZIP과 일부 다르다. P1 월요일 1..5 FCFS는 1649로 같지만 SPT 3,5,4,2,1은 현재 표에서 1474(문서1395), 5,2,4,3,1은 1252(문서1362)이다. 제공 ZIP의 값을 변경하지 않고 20공정 점화식의 독립 계산으로 확인했다. 또한 PDF P2 셋업 200만원과 현 설정/관측 장부 400만원은 현 관측 조건에 따라 후자를 적용했다.

테스트는 전체 108개, 이번 생산 전용 7개 통과했다. 14개 표 모두 500 Job×20공정의 완료행렬을 독립적인 열 우선 DP로 대조하고, 기존 9개 시퀀서·seed 재현성·1,000개 올림/500 상한·제품별 생산일·BOM·실측 7개 생산비를 확인했다. 실제 게임의 과거 CUSTOM 순서, 실제 일별 수요와 결품, 11/05 이후 계획 실행은 미검증으로 유지한다. 새 알고리즘·새 조달 정책은 추가하지 않았다.

[검증 결과](outputs/production_validation/summary.md), [원본 실행](outputs/production_validation/20261105T013325417328_125fc400/result.json), [108개 테스트](outputs/production_validation/all_tests.log).


## 동결 후 재고관리 연동 검증 (2026-11-05)

`--mode validate-inventory`에서 현재 실측 재고/생산 수량과 같은 공통 가정으로 기존 4개 모듈을 실행했다. `inventory_candidates`가 이미 계산하던 comparison_order_plan/comparison_simulation/comparison_status를 출력에 보존하고 UI에 기준 발주 실행 가능 여부를 표시한다. 검증 모드에서는 lead/버퍼 목표 미충족 후보를 선택에서 제외하지만 일반 전체 프로세스의 공급 재계획 연결은 유지한다. `verify_inventory_plan(candidate,state,production,rules)`는 BOM·일별 netting·계획입고 누적 커버리지·발주 경계·실제 시뮬레이션 재고/손익 대사를 검증한다. 발주 최적화나 생산 재계획은 실행하지 않는다.

검증 기준은 실제 STATUS의 2026-11-04 기말재고를 11/05 시작재고로 사용한 **11/05~07의 기존 계획**이다. 원자재 M1 430,000/M2 990,000/M3 180,000개, 완제품 P1 19,000/P2 9,710개를 그대로 연결했다. 생산계획도 P1 220+210 Jobs/P2 81+269 Jobs로 고정했다. 이미 재고에 반영된 과거 생산을 다시 더하지 않았고, 확정 생산은 state.production에서 한 번만 MRP에 반영했다.

BOM은 P1 1개당 M1=1/M2=2, P2 1개당 M2=2/M3=1이며 1 Job=1,000개이다. 총소요량 M1=430,000/M2=1,560,000/M3=350,000개를 확인했다. 11/06 입고 예정 M2 876,000/M3 318,000개를 당일 생산 전에 사용할 수 있다는 기존 규칙으로 반영했다. M2 2,094,000개(11/09)는 outstanding_orders로 남고 3일 장부의 입고·비용에 넣지 않는다. 입고가 예정대로 된다는 조건부 시나리오이며 미래 실제 입고 실적 검증이 아니다.

일반 리드타임은 M1 3일/M2 8일/M3 5일, M2 긴급 2일(주말 포함 달력일)이다. 자재 유지비는 M1 1원/M2 1원/M3 2원/개/일, 완제품은 30원/개/일이다. 추가 소요량→기존 normal_emergency.plan(모든 후보에 같은 mixed 정책)→기존 simulate/verify 순서만 사용했다. 자재발주 최적화 함수와 supply_replan은 호출하지 않았다. 다음 단계 입력은 `{material:{필요사용일:추가수량}}`이며 사용일과 주문일을 혼동하지 않고 기존 입고를 다시 신규 주문에 넣지 않았다.

실행한 4개 모듈은 MRP 총/순소요 전개, EOQ/ROP 계산 및 EOQ 로트, Safety Stock(none/ratio/normal), Dynamic Lot(Wagner-Whitin)이다. 독립적인 4개 동일 형태 모델이 아니라 공통 MRP 위에 3개 로트 정책(LFL/EOQ/WW)×3개 안전재고 대안=9개 조합으로 비교한다. 날짜·생산·재고·입고·기준 발주 정책·수요 경로·순서 가정은 모든 후보에 같다.

안전재고 없음은 모든 자재 순소요량이 0이어서 LFL/EOQ/WW 모두 신규 요청/발주가 없고 비용이 같다. 이번 입력만으로 EOQ 또는 WW의 비용 우위를 주장하지 않는다. 종료 원자재는 M1=0/M2=306,000/M3=148,000개이다. 이는 이번 계획기간에 사용되지 않은 잔량이지 이후 생산까지 고려한 경제적 과잉이라는 뜻이 아니다.

ratio는 userinput/safestocksetting.txt의 0.05×평균 일별 총소요량을 올림한 M1=7,167/M2=26,000/M3=5,834개이다. normal은 저장된 WMA3 공통 validation 잔차 42건(2026-08-09~09-19)을 기존 파이프라인과 같이 BOM으로 변환해 사용했다. 버퍼는 M1=37,958/M2=121,092/M3=14,354개이다. 새 예측·변수 선정·학습을 수행하지 않았다. 95% IID 정규근사이며 실제 게임 수요 오차나 서비스 수준 보장이 아니다. 잔차 20건 미만일 때는 기존 unavailable 처리를 유지했고 별도 테스트했다.

ratio/normal은 11/06부터 M1 버퍼가 필요하지만 기준 상태일 11/05 이후 주문하면 M1의 최초 입고는 11/08이다. 따라서 안전재고 조합 6개는 **고정 생산/리드타임에서 정책 목표 달성 불가**로 표시하고 선택·이익 순위에서 제외했다. 이는 실제 생산에 필요한 자재가 모자라다는 뜻과 다르다. 주어진 생산은 4건 모두 가능하고 생산 차질은 0개이다. Ratio M1 요청은 LFL/WW 7,167개, EOQ 69,124개(최소 필요 대비 추가 61,957개)이다. Normal 요청은 LFL/WW 37,958개, EOQ 159,077개이다. 모두 납기에 도착하지 못하므로 해당 요청을 받은 것으로 가정해 재고·손익을 계산하지 않았다. JSON/CSV의 불가능 후보 장부는 미실행 요청을 제외한 진단값일 뿐 실현 가능한 전략 성과가 아니다.

계획기간의 수요 경로는 저장된 outputs/beta_holdout_audit/evaluation.json의 wma3.recursive 예측(10/31 origin)에서 11/05~07만 재사용했다. 과거 평가 점수로 수요모델을 다시 선택하거나 구현을 바꾸지 않았다. 원래 미래 CUSTOM 순서는 미공개이므로 **수량·날짜는 유지하고 공통 NEH 순서를 비용 비교 가정으로만 사용**했다. 원본 state에는 sequence가 없음을 그대로 남기고 scenario_state의 가정에만 순서를 더했다. 이는 실제 CUSTOM Makespan 재현이나 미래 실측 장부가 아니다.

실행 가능한 3개 후보 공통 결과: 매출 194,050,950원, 총비용 151,555,360원, 순이익 42,495,590원. 원자재 유지비 2,000,000원+완제품 유지비 10,583,610원=재고유지비 12,583,610원이다. 정해진 생산·공통 예측에서 P1 판매 미충족 8,687개/기회비용 2,171,750원이 발생한다. 원자재 부족에 의한 생산 차질은 없으며 재고 전략 변경으로 이 수요 부족을 해소했다고 주장하지 않는다. 종료 완제품 P1=0/P2=125,993개이다.

비용 내역은 구매 37,800,000원, 주문비 5,000,000원, 셋업 18,000,000원, 노무 76,000,000원, 원자재 유지 2,000,000원, 완제품 유지 10,583,610원, 기회비용 2,171,750원이다. 구매/주문비는 과거 관측 장부와 맞는 입고일 인식을 유지한 조건이며 미지급 여부 자체는 아직 미확인이다. 기간은 3일 증분 손익으로 과거 11/01~04 순이익 95,335,270원과 직접 비교하지 않는다. 과거 장부 275,101,500−179,766,230=95,335,270원의 정확한 재현은 별도로 유지했다.

전체 116개 테스트와 재고 연동 전용 8개가 통과했다. 정확한 현재 재고/BOM/확정 입고/날짜별 소모, 동일 입력, 안전재고 목표 미달과 생산 차질 구분, 누적 입고 계약의 부족 검출, 발주 입력 round-trip, 사용자 선택/불가 차단을 확인했다. 수요예측·생산관리·발주 최적화·손익 엔진의 Python과 원본 STATUS는 수정하지 않았다. 새 재고 알고리즘도 추가하지 않았다.

[비용·재고·손익 비교](outputs/inventory_validation/summary.md) · [실제 CLI 출력](outputs/inventory_validation/final_cli.log) · [전체 테스트](outputs/inventory_validation/all_tests.log).


## 자재발주 검증·할인 인계 (2026-11-05)

`--mode validate-ordering`은 기존 재고 result.json과 STATUS 해시를 확인하고, 현재 고정 계획 및 과거 M1 결정의 전체 제공 계획을 비교한다. `ordering_candidates(...,fixed_production=True)`는 기존 일반/혼합/MILP만 사용하고 생산 변경 supply_replan은 이번 비교에서 제외한다. 기본 전체 프로세스의 기존 재계획 기능은 보존한다. `validate_ordering_strategies`는 실제 장부·MRP/EOQ/WW·기존 Solver·시뮬레이터를 재사용하며 새 최적화 알고리즘을 만들지 않았다. 출력은 result.json, ordering_comparison.csv, ordering_orders.csv와 기존 comparisons.csv이다. 선택 변경은 기존 Decisions의 할인/Endgame 무효화 및 후속 인자 전달로 연결했다.

수요예측·생산관리·재고관리의 Python과 기존 검증 결과를 보존했다. `outputs/inventory_validation/manifest.json`이 가리키는 동결 결과를 읽고 현재 STATUS 원본 해시가 같은지 확인했다. 현재 재고·확정 생산·입고 예정·BOM·저장 WMA3 수요·공통 NEH 순서 가정을 그대로 재사용했다. 새 수요모델·생산전략·재고전략을 만들거나 재학습하지 않았다. AUTO는 비교하지 않는다. `supply_replan`은 생산계획을 바꾸므로 이번 동일 생산 비교에서는 제외하고 기존 전체 프로세스 기능 자체는 보존했다.

현재 11/05~07 조건에서 무안전 MRP/LFL·EOQ·WW의 순소요량은 0이다. 일반 전용·혼합·MILP 모두 추가 주문 없이 같은 장부를 낸다. 확정 M2 두 주문(876,000개11/06,2,094,000개11/09), M3 318,000개11/06은 취소/중복 발주하지 않는다. 11/09 입고는 이번 3일 계획 밖의 outstanding이며 실제 게임 종료일12/04 이후 입고가 아니다. 현재 9개 재고 조합×3발주 전략=27건 중 무안전 3×3=9건은 가능, ratio/normal 6×3=18건은 M1 안전재고 납기 불가로 추천·선택에서 제외한다. 불가능 경로에서 미실행 요청이 제외된 장부는 진단값이며 이익 순위에 쓰지 않는다.

Solver 양수 실행은 **원래 10/31 M1 수동발주 결정을 되돌려 보는 후향 비교**에서 확인했다. 현재 확정 주문을 실제로 취소한 것이 아니다. 원래 결정 직전의 자재 초기재고(10/31 초기 이동 기록), 실제11/01~04 생산량/Makespan/판매, 이미 주어진11/05~07 생산 수량·예측·NEH 가정을 고정하고 당시 M1 주문만 변수로 둔다. 당시 알려진 예측이라는 뜻이 아니며, 후향적으로 고정한 전체 제공 작업부하에 대한 계산 검증이다. 이후 계획을 빼서 주문이 불필요하다고 판정하지 않았다.

M1 순소요는11/03 170,000,11/04 215,000,11/05 220,000,11/06 210,000개로 합815,000개다. LFL의 단순 역산은 같은 총량을4번 주문하지만 MILP/기존WW는10/31 발주→11/03 입고815,000개1회를 선택했다. 이는 제공된 실제 M1 주문의 날짜·수량과 같다. 고정 LFL 입력에서 주문비3,000,000원 절감−추가 보유비1,285,000원=총비용1,715,000원 감소다. 실제 게임의 원래 수동발주보다 개선됐다고 주장하지 않는다. EOQ는 같은 기간 최소 필요보다150,106개 많은965,106개를 요구하며, 발주 최적화는 동결된 그 재고 입력을 임의로 줄이지 않았다.

초기 11/01~04 진단에서는385,000개만 필요해 보였지만 기말 M1 430,000개가 이후11/05~06 생산에 전량 필요했다. 최초4일 진단은 outputs/ordering_validation의 초기 실행과 첫 final_cli 실행에 보존했다. **최종 비교는 전체 제공 계획11/01~07**을 포함한 최신 final_cli 결과이다. 4일 진단을 실제 불필요 주문/개선 성과로 승격하지 않는다. 이후11/08~12/04의 미제공 생산까지 고려한 전역 최적 주문이라는 뜻도 아니다.

게임 규칙: M1 normal3일/단가30원/주문비1,000,000원/일보유비1원, M2 normal8일·25원/urgent2일·50원/공통 주문비 설정3,000,000원/일보유비1원, M3 normal5일·50원/주문비2,000,000원/일보유비2원. 주말 포함 달력일이며 당일 입고 생산 투입 가능이다. M1/M3 긴급 모드는 없다. M1 실제 주문815,000개×30+1,000,000=25,450,000원은 발주일10/31이 아닌 입고일11/03 장부에 일치한다. 원자재 보유비와 실제11/01~04 매출275,101,500−비용179,766,230=이익95,335,270원의 재현도 유지했다. M2/M3 normal 가격·수수료는 현재 게임 설정과 입고 예정에 따른 값이며 제공 장부에 해당 입고 구매 실적이 없다. M2 urgent 고정비3,000,000원은 공유 설정값을 적용한 것으로 실제 긴급 구매 장부 대조는 미검증이다.

M2 일반/긴급 선택은 동일 게임 규칙의 별도 **단위 fixture**로 검증했다. 11/05에 추가 순소요2,000개가11/07 필요하면 일반은 불가, 혼합/MILP는 urgent11/05발주→11/07입고를 선택한다. 필요일11/14이면 일반11/06발주→11/14입고가 단가상 더 싸서 선택된다. 이는 실제 M2 부족 사건이나 실제 긴급 구매 비용 실측이 아니다.

SciPy1.18.1의 HiGHS MILP가 양수 과거 입력3개와 M2 fixture2개에서 실제 호출됐다. 과거3개 모두 status0/gap0으로 종료했고 직접 실행한 기존 DP의 주문·목적함수도 일치했다. LFL/WW 목적값29,525,000원, EOQ34,778,710원이다. 목적값 자체는 전체 장부 총비용이 아니라 고정 생산/초기재고/확정 입고에 따른 상수항을 제외한 추가 조달 목표이다. 과거3개에서 구매+주문비+원자재보유비−Solver목적값=52,166,000원이 같아 장부 비교와 일치함을 확인했다. 생산/할인/서비스 수준까지 포함한 전체 게임 전역 최적해라고 표시하지 않는다.

종료일 밖 양수 Net을 무시하던 오류를 사전 infeasible로 수정했다. Solver를 호출하지 않은0소요에서 빈 certificate에 all()을 적용해 optimal=True가 되던 오류도 수정했다. 이제 solver_executed=False/optimal=False이고, 양수 Solver status1의 유효 incumbent는 feasible일 수 있어도 optimal=False이다. 신규 입고가 계획/게임 종료 밖인 안은 IOG 발주 비교에서 불가능으로 처리한다. 기확정 미래 입고는 별도로 보존한다. 정상 전략/최적화 알고리즘 자체를 새로 구현하지 않았다.

후속 전달: 현재 명시 선택의 발주·생산이 기존 할인 compare로 전달되고 무할인 기준 장부가 같은지 확인했다. 발주 변경 시 기존 Decisions는 discount/endgame 선택을 무효화한다. 추가 M2 urgent2,000개11/07입고라는 전달 전용 fixture를 넣으면 할인 none과 Endgame keep 양쪽 이익이3,102,000원(구매100,000+주문비3,000,000+일보유2,000)만큼 같게 감소했다. fixture Endgame 경계는11/07로 제한했다. 실제 게임 종료12/04까지는 저장 수요가11/07까지만 있어 insufficient_data로 정직하게 남겼다. 이번에 할인/Endgame 최적화 성능을 검증 완료했다고 표시하지 않는다.

전체 테스트127개/발주 전용11개 통과. 실제 CLI에서 선택·추천·장부·수량·입고일을 출력했고 동결 원본/모듈 해시를 확인했다. Solver 시간 제한 fixture는 종료 상태 계약을 시험한 모의 상태이며 실제 실행에서 시간 제한 실패를 관측했다는 뜻이 아니다.

[세부 결과·다음 단계](outputs/ordering_validation/summary.md) · [최종 CLI](outputs/ordering_validation/final_cli.log) · [전체 테스트](outputs/ordering_validation/all_tests.log).


## 할인 최적화·일별 재계산 검증 (2026-11-05)

기본 순서는 기존 수요예측 실행→사용자가 선택했던 생산 정책→재고 정책→발주 정책→무할인 기본 장부→할인 대안 및 재조정→기간 손익 비교→사용자 할인 선택이다. 앞선 기본 계획을 deep copy로 저장하고 할인 대안이 이를 덮어쓰지 않는다. 원래 수요/생산/재고/발주 모듈 Python은 변경하지 않았다. 기존 검증 결과도 변경하지 않았다.

실행 시 STATUS를 다시 읽고 실제11/01~04 장부를 별도로 검증한다. 게임 수동 입력 원칙을 유지하며 AUTO는 사용하지 않는다. 현재11/04 기말/11/05 시작재고와 확정 생산4건·입고 예정3건을 읽었다. 연결된 로컬 시세는 11/04까지이며 as-of 이전 confirmed/available_at 필터를 거친 WMA3.recursive를 기존 함수로 다시 실행했다. 수요 범위는11/05~12/04 전체이고 원본 시세는 Investing 참조자료여서 게임 실수요 실측으로 바꾸지 않는다. 원래 검증의 저장 정책 daily:NEH(P1/P2), lfl.none, normal_only를 재사용해 새로운 날짜/데이터로 기본 계획을 계산했다. 전 단계의 정책을 바꾸려면 --select로 명시하며, 과거 보고서의 짧은 기간 계획/이익을 이번30일 예상 이익과 직접 비교하지 않는다.

미래 CUSTOM 순서는 없으므로 확정 생산 수량·날짜는 보존하고 이전 검증과 같은 NEH 비용 proxy를 명시했다. 이 때문에 data_ready=False이며 실제 게임의 미래 Cmax·이익을 검증했다고 표시하지 않는다. 기본 계획은 원래 확정 생산에 추가46개 신규 생산 행과66개 신규 주문을 계산했으며, 모든 예정 물량·BOM·리드타임·잔업/셋업·입고일 주문/구매비는 기존 시뮬레이터/단일 손익 함수로 처리한다.

매뉴얼21~22쪽에서 판매일별 할인율과 다음날 계획 입력, 0.0~1.0 실수 범위, 매일20:00 운영 안내를 확인했다. 입력 화면 원본을 manual_discount_form.png로 보존했다. 최소 입력 단위는 명시되지 않아 임의의1% 격자를 공식 게임 단위라고 가정하지 않았다. 수치 출력은 소수8자리 정밀도이며 서버의 허용 정밀도/통화 반올림은 미검증이다. 문서의6% 할인/판매 증가 예시는 일반적인 수요함수나 P1/P2별 탄력성의 식별 증거로 승격하지 않는다.

할인은 as-of KST 날짜의 다음날 **한 날짜에만** 적용한다. 실제 실행 as-of는2026-11-05T02:50:12.648465+09:00, 적용일은11/06이다. 수요/가격 변경은11/06뿐이고 재조정 비용/재고/판매 영향은12/04까지 계산한다. 확정 과거는 원본 게임 재현 기록으로 보존한다. STATUS가 오래됐거나20:00 운영 이후 최신 처리일 스냅샷이 없으면 부족 항목을 표시하고 비제로 추천을 차단한다. 오늘 처리된 스냅샷의 다음날 시작재고도 인정하되 운영 전 당일 완료 기록의 공개 시각은 미확인으로 표시한다.

실제 SALES_PROMOTIONS는0행이다. 실제 판매와 확정된 과거 할인 정보는 읽되, 판매량은 재고에 의해 잘릴 수 있고 실제 일별 무할인 수요가 없으므로 탄력성을 추정/검증했다고 표시하지 않는다. 원래 linear/isoelastic/exponential을 유지했다. D'=D(1+εd), D'=D(1−d)^(-ε), D'=D exp(εd), 가격=P(1−d)이다. P1/P2는 별도 할인율·별도 탄력성 인자를 사용한다. isoelastic의 d=1,ε>0은 미정의로 실패 표시하고 값을 임의로 잘라내지 않는다. linear/exponential 및0반응에서는 문서 범위의100%와 가격0을 지원한다. 이는 실제 서버100% 주문 실적 확인이 아니라 문서 범위/모형 경계 테스트이다.

최적화는 SciPy1.18.1 differential_evolution을 실제 호출했다. 공동2차원 할인율과 P1/P2 각각의 축을 같은 시뮬레이터 목적함수로 탐색했다. locked 생산으로 실행 가능 영역이 축/경계에 놓일 수 있기 때문이다. 기존0/5/10%와0/100% 경계도 같이 평가한다. 실제67회 함수 호출,69개 할인율 쌍, 고정/재조정 포함139개 후보를 계산했다. seed/rng42,popsize4,maxiter3,polish=False,평가 시작 전 점검하는30초 soft budget이다. joint/P1 탐색은 반복 예산으로 종료됐고 P2 축은 수치 수렴했으나 최선 후보는 기존10% seed였다. 수렴/최선 발견을 전역 최적 인증으로 승격하지 않았다. global_optimal=False이며 공동 할인·생산·발주 전역해가 아니다.

주 목적함수는 εP1=2,εP2=2 선형 반응이라는 명시적인 낙관 가정의 전체 예상 순이익이다. 실제 데이터를 근거 없이 선형이라고 확정한 것이 아니다. 같은 oracle에 response_model/elasticity_assumption을 지정하면 정확한 비선형 수요 계산도 탐색하며 isoelastic 직접 Solver 실행 테스트를 추가했다. 후보마다 무반응 εP1=εP2=0을 평가하고 최선 발견안에는 제품별0/2 및1/1을 원래3개 곡선으로 추가 평가했다. 확률분포나 손실 확률을 추정한 것이 아니며 worst_tested_delta는 시험한 가정 중 최저이지 현실의 보장 최악값이 아니다.

재조정은 IOG의 기존 replan 경로를 replan_discount로 재사용해 선택된 생산/재고/발주 함수를 호출한다. 할인0% 또는 반응0으로 수요가 같으면 기본 계획을 정확히 유지한다. 무할인에서도 가능한 별도 재계획 이익을 할인 효과로 오인하지 않도록 한다. 기준일 이전 신규 주문/생산 변경, 기존 확정 생산 중복, 추가 할인 수요의 미충족, 자재/리드타임 불가능은 후보 실패/불가능으로 분리한다. 추가 판매 미충족은 기본 계획의 원래 손실과 비교해 증가분으로 판단하며, 기본 계획 적자를 할인 손실로 혼동하지 않는다.

전체 ΔProfit=할인후 전체 이익−기준 전체 이익이다. 추천은 실행 가능·자료/전체기간 충족·명목Δ>0·시험한 보수Δ>0을 모두 요구한다. 음수Δ는 추천하지 않으며0이면 기준0%를 우선한다. 과거 할인 이력이 없어 무반응도 포함하는 현재 조건에서 추천은 P1/P2 모두0%이다. 낙관 후보의 높은 매출만으로 추천하지 않는다. 사용자는 위험이 표시된 실행 가능 대안을 명시 선택할 수 있고, 시스템은 앞선 선택을 덮어쓰거나 게임에 입력하지 않는다.

143개 전체 테스트와 할인 전용16개 테스트가 통과했다.0%와 기본 장부 완전 일치, 가격/수량 분리,100%/비선형 경계, 음수 기준 이익과Δ구분, 미래 일반/긴급 주문비·추가 생산·재고비, 불가능/과거 주문 차단, 입력 불변, 업데이트마다 재계산, 사용자 비추천 대안 명시 선택 및 Endgame keep 전달을 검증했다. STATUS 미래 계획269→270 Jobs 변경 fixture에서 원본 과거 기록은 같고 input_signature·새 기본 이익이 달라졌다.20시 이후 오래된 스냅샷은 미갱신으로 표시했다. 실제 원본 STATUS는 변경하지 않았다.

수리 최적화의 한계/실패:139개 후보 중11개는 모델 내 실행 가능,108개는 추가 수요/물류 제약 불가,20개는 재계획 납기 실패였다. 양의 명목 이익은 반응 가정이 바뀌면 손실로 전환됐다. 기본계획·할인평가 측정 구간은 45.28초(후속 Endgame/저장 제외), 할인 탐색/위험평가는 9.11초였다. 나머지는 기존 생산/기본 계획 계산 등이며 응답시간 보장이 아니다.0% 추천도 미래 실제 순이익의 비음수나 실현 이익 증가를 보장하지 않는다.

## 수정한 실제 오류/누락

1. 모든 예측 날짜에 할인하던 동작을 다음날 한 날짜로 제한했다.
2. 같은 할인율 위주의 임의 소수 후보만 보던 경로에 제품별 연속 Solver 탐색과 검증 수준 표시를 연결했다.
3. `50*50000/items_per_job`로 임의 노무비를 넣던 이론 할인율은 실제 marginal_cost_not_identified로 표시한다. 정확한 비용 평가는 Makespan·잔업·셋업을 포함한 공통 시뮬레이터로 한다. 선택적 unit_cost 인자가 있을 때만 선형 무제약 진단식을 반환한다.
4. 재조정이 고정 할인안보다 이익이면 무조건 추천하던 부분을 기본 계획 대비Δ 및 보수 손실 검증으로 대체했다.
5. 추가 수요를 생산하지 못하는 할인, 판단일 이전으로 소급하는 주문/생산 변경을 불가능으로 구분했다.
6. 매뉴얼0..1 범위와 맞지 않던100% 가격0 경계를 공통 규칙/시뮬레이터에 반영했고 등탄력성 특이점은 별도 표시했다.
7. 관측 할인 장부가 입력되면 판매가격에 할인율을 한 번만 반영하도록 game_ledger/실측 재현을 확장했다. 양수 이력 검증은 합성 fixture이며 현재 실측 할인 이력은0건이다.
8. 할인 캐시/입력 서명에 KST 판단 시각·새 STATUS/예측/기본 계획을 반영하고 원본과 대안을 분리했다.

9. Endgame 캐시에 실제 할인 날짜/가격 스케줄과 할인 단계 잔차 입력을 포함했다. 수요가 같아도 적용일 변경 시 오래된 가격 일정을 재사용하지 않는다.
10. 서로 다른8자리 소수 할인율이6자리 후보 ID로 겹치던 오류를 수정해 사용자 선택의 할인율을 보존했다.

[비교·실행·Endgame 인계](outputs/discount_validation/summary.md) · [당일 직접 실행](outputs/discount_validation/final_cli.log) · [전체 테스트](outputs/discount_validation/all_tests.log).

## 2026-11-05 Endgame 및 최종 통합 검증

기존 Python/원본 STATUS를 보존하며 중단된 Endgame 검증을 이어갔다. `--mode validate-endgame`은 최신 STATUS/설정/시세와 기존 할인 검증 경로를 새로 읽고 원래 사용자 선택을 보존한다. 사용자가 명시한 Endgame 선택은 시스템 추천과 따로 기록한다. normal `pipeline`에도 기존 Endgame Solver 검색을 연결했다(soft budget10초; 별도 검증120초). 소요가 같은 정책은 비교 호출 안에서 발주 결과를 재사용하며 기존 MILP가 시간 제한으로 인증하지 못한 경우 기존 정확DP를 재사용한다. 동결한 수요/생산/재고/발주/할인 Python은 수정하지 않았다.

무인 stdin EOF를 Enter 동의로 처리하던 오류를 수정했다. 실제 Enter는 추천을 선택한 사용자 동작이고 EOF는 비교 미리보기로 남는다. 입력 종료만으로 전체 사용자 선택 완료가 되지 않는다. 이미 받은 명시적 CLI 옵션은 유지한다.

인자 없는 직접 실행은 기존 가중치가 로컬에 있으면 해당 공식 snapshot 경로를 우선 사용하여 오프라인 Hub 재시도 반복을 줄인다. 없으면 기존 모델 어댑터의 다운로드/실패 처리를 유지한다. `Lib_installer.inspect()`의 Python/설치 버전/CPU·CUDA 판정을 시작 시 표시하고 결과에도 기록한다. 모델 알고리즘·외생변수·기본 Context는 변경하지 않았다. 베타 외생변수 사용은 기존 `--exogenous-file`로 명시해야 하며 no-argument 경로가 채택 프로필을 자동 적용한다고 주장하지 않는다.

원본의 예정 CUSTOM 순서는 없는 상태로 보존한다. 누락된 날짜/제품을 시작 시 표시하고 임의 NEH로 치환하지 않는다. 기준 재고 후보의 실패 사유도 실제 시뮬레이터 이슈를 출력한다. 따라서 이 원본만으로 생산/자재/최종 입력이 완성됐다고 판정하지 않는다. 별도 검증 모드의 NEH 가정과 원본 실제 게임 데이터를 구분한다.

기존 최종 CSV에 `input_timing`을 추가했다. 생산/발주가 KST 판단 당일이면 today_decision, 다음날 할인은 today_for_next_day, 그 밖의 계획은 future_plan, 수요예측은 forecast_reference_only다. 전체 예상 손익은 scenario_daily.csv, 재고 흐름은 inventory_flow.csv에 일치한다. 가정/미확정 상태의 파일은 scenario_instructions.csv이며 실제 확정으로 오인할 manual_instructions.csv를 생성하지 않는다. 날짜별 예측은 게임 종료일까지 공유하고 백테스트는7일로 별도 유지한다.

현재 종료일12/04, 포함 설정으로11/05~12/04 30일(P1 XKRX22일+비거래일0수요8일, P2 매일30일)이다. 정확한 마지막 서버 시각/종료일 포함/자산정산은 아직 문서로 확정되지 않았다. 기본 미래 이익340,456,960원 대비 Endgame 추천 daily:local_search×2+조건부 발주안417,632,960원(Δ77,176,000원), 명시 선택 fixed-production 발주안415,632,960원(Δ75,176,000원)이다. 모두 NEH로 보완한 미래 확정 생산 가정에 따른 모의 값이다. 실제 확정 장부 순이익95,335,270원은 별도다. 재고가 같은 경우에만 미확인 잔존가치 효과가 비교에서 상쇄된다고 취급했다.

정확한 실행 경로/후보표/실패 이력/테스트/실전 차단 사유는 `outputs/endgame_validation/summary.md`, `outputs/final_integration/summary.md`와 각 manifest 및 로그에 남긴다. 기존 기록의 완전 구현/최적해/0원 공식 잔존가치 문구보다 이 실제 검증 상태를 우선한다.

최종 CSV에는 기존 확정 생산/입고도 읽기 전용 committed_* 행으로 포함하며 existing_record_do_not_resubmit로 재입력/중복발주를 방지한다. 기준→할인→Endgame 및 전체 ΔProfit을 profit_comparison에 나누어 기록하고, 과거 관측 장부와 합친 게임말 예상값은 expected_round_profit으로 별도 표시한다. 실행 가능한 발주 기준이 없으면 할인/Endgame이 실행되지 않은 사유도 표시한다.

TimesFM 설치 그룹을 현재 실제 추론 검증한 패키지3.0.2/torch extra로 정정했다(가중치2.5와 구분). 새 패키지를 설치하지 않았으며 신규 환경의 전체 설치는 미검증이다.

최종 수정 후 전체156개 테스트가55.735초에 통과했다. 원본 직접 실행은 순서 누락으로 최종 계획이 없고, 가정 상태의6단계 실행/후속 재계산/최종CSV 검증 결과와 구분한다. 최종 판정은 베타 유지다.

## 최종 실전 차단 요인 후속 보완 (2026-11-05)

대응 수정은 IOG.py의 기존 입출력 연결/상태 표시뿐이다. 수요·생산·재고·발주·할인·Endgame 알고리즘 Python과 원본 데이터는 변경하지 않았다.

원본 PRODUCTION_PLANS에는 date/status/type/product/algo/planned_jobs/produced_qty/target_ratio_pct/makespan만 있고 Job sequence 컬럼이 없다. 11/05 P1=220/P2=81 Jobs, 11/06 P1=210/P2=269 Jobs의 순서·Makespan은 제공되지 않았다. 매뉴얼13쪽은 CUSTOM 작업순서를 별도로 직접 입력하고14쪽은 JobID1..N을 사용한다고 설명한다. 기존90개 결과JSON에서 같은 날짜/수량의 순서를 찾았으나 전부 NEH proxy 또는 common_NEH_assumption_not_observed_CUSTOM이라는 출처였다. 이를 실제 CUSTOM으로 복원하지 않았다. 원본 누락을 파서가 버린 코드 오류로 판단할 근거는 없다.

발주 후보의 시뮬레이터 invalid_sequence는 이 입력 누락으로 발생한다. 순서 미제공을 확정적인 납기 불가능과 혼동하지 않도록 ordering_candidates와 상위 결과를 insufficient_data/selectable=False/input_gaps로 표시한다. 모의 중간 손익은 진단값일 뿐 추천·최종 게임 입력으로 내보내지 않는다. 실제 리드타임/자재 제약은 완화하지 않았다. 과거 관측 장부 재현은 별도로 유지한다.

무인자 실제 run은 adopted_demand_settings에서 기존 frozen_plan.json의 retained_model과 exogenous.json을 자동 로딩한다. 원래 선정 보고서 SHA256이 동결 기록과 같은지 검증한다. 기본9개 후보를 보존하고 P1 chronos2+fx/timesfm+fx, P2 lightgbm+calendar,funding/chronos2+calendar만 추가한다. 탈락한 Nasdaq/TimesFM funding 등을 다시 선정하지 않는다. 총11개씩이며 기존 explicit --exogenous-file/ablate/backtest/demo 경로는 유지한다. 모델 기본Context1024도 유지한다.

기존12주 Walk-forward 선정 점수는 원래 보고서에서 해당11개만 읽어 역사적 선정 점수임을 명시하고 재사용한다. 이를 새 백테스트/독립 홀드아웃/오늘의 실측 성과로 표시하지 않는다. 별도로 --backtest-weeks를 바꾸면 기존 검증 함수로 요청한 기간을 실행한다. 과거 as-of가 설정 확정(created_at)보다 이르면 해당 채택 프로필/점수를 적용하지 않는다. 금융 공변량의 가용 시각/미래 값 처리와 stale 검사는 기존 Covariates/predict_candidate를 그대로 사용한다. 부족한 외부값을0이나 미래 실측값으로 대체하지 않는다.

과거 MAE가 좋더라도 현재 추론 실패인 모델은 추천하지 않는다. 가용 모델의 기존 점수에서 추천을 계산하며 실제 실패 사유를 출력한다. 현재 실행 Python에는 JAX/scikit-learn이 없어 TimesFM+FX 공변량 후보가 실패한다. 기존 timesfm[xreg]==3.0.2 의존성 설치 시도는 자동 승인 검토가 사용자의 새 의존성 금지와 충돌한다고 거부했다. 설치/환경 변경/간접 우회는 하지 않았다. CPU의 일반 TimesFM, Chronos+FX/달력 및 LightGBM+달력·펀딩 경로와 구분한다.

현재 종료일 파일은12/04다. end_inclusive=True와 salvage=0은 result/profit.py 기본 가정이며 제공 문서로 최종 정산이 확정됐다는 뜻이 아니다. PDF5개/현재 설정을 재확인했으나 종료 시각·잔여 자산 환급/폐기 등은 확인하지 못했다. 새 비용/가치를 만들지 않았다.

기존156개에 이번6개 회귀 테스트를 추가해162개가 통과했다. 실제 무인자 실행·원본 보존·남은 문제 및 실행 파일 경로는 outputs/final_blockers/summary.md 및 manifest.json을 참조한다. 원본 CUSTOM이 없으므로 원본만으로 전체6단계 및 최종 게임 입력값 완성을 주장하지 않는다.

최종 후속 직접 실행 결과는 outputs/20261105T121356290797_0064080a/result.json이다. 상태 insufficient_data/live_ready=False/final=null로 실제 전체6단계 완성을 보류했다. 전체162개 테스트60.504초 통과 및 원본/모든 모델Python 보존은 outputs/final_blockers/manifest.json에 기록했다.

## 중단 작업 복구 및 v1.0 실전 판정 (2026-11-05)

이전 final_blockers의 코드·원본·162개 테스트·직접 실행 기록을 복구해 재사용했다. 기존 입력 파일의 해시가 같아 CUSTOM 원본 검색90개JSON, 문서5개PDF 점검, 기존 Context 실험과 Endgame 비교를 처음부터 반복하지 않았다. 모든 채택 모델의 Context1024 유지 결과도 그대로다. 원본4건의 CUSTOM 순서는 새로 제공되지 않았으며 임의 순서로 채우지 않았다.

이번 명시적 사용자 지시에 따라 실제 실행 Python에 누락된 TimesFM CPU xreg 의존성을 추가했다. TimesFM3.0.2/모델2.5/공식 가중치와 기존 핵심 패키지는 유지했다. IOG.py 및6개 영역의 Python은 수정하지 않았고, Lib_installer.py의 기존 TimesFM 설치 그룹과 환경 버전 출력만 보완했다. 예전 자동 승인 거부는 당시 제한에 따른 이력이며 이번 허용 후 설치가 승인·완료됐다.

기본 스레드 설정 그대로 `python IOG.py`를 인자 없이 직접 실행했다. 별도 PYTHONPATH·OMP/MKL 설정 없이 P1 timesfm+fx가 실제 공식 가중치로 available이 되어 선택했다. P2는 기존 lightgbm+calendar,funding을 선택했다. 기존 동결 검증 점수는 재사용하고 현재30일 미래 경로만 추론한다. 미래 실제 가격/환율/펀딩을 삽입하거나 모델 학습·변수 재선정·홀드아웃 재사용을 추가하지 않았다.

11/05~06 고정 계획의 BOM 소요량은 M1 430,000/M2 1,560,000/M3 350,000개이고, 현재 재고/기주문 입고로 추가 순소요0이다. 이는 기록된 수량이 실행된다는 조건부 수량 계산이다. 순서가 없어 실제 Makespan/잔업비/생산비를 검산할 수 없으며 이를 완전한 손익/실행 가능 검증으로 표시하지 않는다. 필요한 실제 입력은11/05 P1 JobID1..220 순서, P2 1..81 순서,11/06 P1 1..210 순서, P2 1..269 순서다.

종료일 파일12/04는 확인했고 문서/설정이 바뀌지 않아 이전 검증을 재사용했다. 종료일 포함·최종 자산정산은 미확인 가정이며 임의 비용/잔존가치를 추가하지 않는다. 기존 Endgame의 같은 조건 ΔProfit/손실 방지/조건부 인증과 전체162개 회귀 테스트를 재확인한다. 현재 원본에 없는 순서를 넣어 새 Endgame 이익이나 최종 게임 입력값을 만들어내지 않는다.

v1.0 판정에서는 원본6단계 실행·필수 입력·최종 게임 입력의 검증 여부를 본다. 과거 빈티지, 미래 수요 정확도, 할인 반응 장기 검증만을 이유로 개발 완료를 차단하지 않는다. 현재 베타 유지 원인은 필수 CUSTOM4건 미확보와 그로 인한 원본6단계/최종 입력 검증 미완료다. 실행별 상세 결과와 판정표는 outputs/v1_readiness/summary.md 및 manifest.json에 기록한다.


## v1.0 최종 마감: 미래 계획 재계획 연결

후속 사용자 지시에 따라 과거 CUSTOM 복원은 중단했다. 원본 Planned 미래 생산을 변경 불가능한 확정 생산으로 취급했던 run 연결을 수정했다. editable_planning_state는 명시적 editable=True/status=Planned이고 상태일 이후인 행만 replaced_future_production에 보관한다. 기존 생산 비교 함수가 현재 재고와 같은 수요에서 새 수량·날짜·JobID 순서를 생성하며 선택 후 기존 시뮬레이터/재고/발주/할인/Endgame에 전달한다. 과거 장부와 잠긴 생산·기존 발주는 유지한다. 원본 수량·CUSTOM 순서의 실제 재현이라는 주장을 하지 않는다.

사용자 전체 선택과 최종 시뮬레이터 실행 가능 검증/관측 장부 정합성이 충족되면 game_inputs_ready=True로 게임 입력용 manual_instructions.csv를 생성한다. 기존 live_ready의 엄격한 출처·연구 인증과 구분하며 미확인 규칙·예측 위험은 limitations에 그대로 남긴다. CSV는 user_selected_forecast_plan으로 표시하고 기존 확정 발주는 재입력 금지로 표시한다. 미선택 미리보기·데모·제약 위반은 이 파일을 생성하지 않는다.

검증 결과·실행 로그·최종 계획은 outputs/v1_closeout에 기록한다. 이전 베타 차단 보고서는 당시 변경 불가 취급에 따른 이력이며 이번 미래 계획 재계획 정책이 최신 지시다. 추가 알고리즘/성능 실험/라이브러리는 도입하지 않았다.

최종 무인자 원본 실행 결과: outputs/20261105T144534263431_6c726ce5/result.json. 전체 6단계 명시 선택, game_inputs_ready=True, 최종 feasible/prove.passed=True, manual_instructions.csv 생성. P1 timesfm+fx/P2 naive, P1 daily:ils/P2 daily:annealing, ww.none/milp/none/keep를 선택했다. 미래 예상 순이익399,198,840원/기준 대비Δ0이며 실제 장부95,335,270원과 구분한다. 52개 미래 생산의 JobID/20공정 Makespan 검산과 원본 해시 보존을 확인했다. 전체163개 테스트67.876초 통과. 새 다음날 원본은 없으므로 갱신/선택 변경은 기존 fixture 회귀 검증 범위다. 현재 PC의 전 기능 접근·실행 가능 선택·최종 입력 생성 기준으로 v1.0 마감하며 상세는 outputs/v1_closeout/summary.md 및 manifest.json을 참조한다.


## 설치·실행환경 자동 처리 (2026-11-05)

알고리즘 변경 없이 시작 시 configure_runtime을 호출한다. Linux MKL INTEL/libgomp 충돌은 GNU threading으로 처리하고 현재 Conda의 C++ 런타임을 먼저 로딩해 GPU Chronos의 시스템 libstdc++ CXXABI 충돌을 방지한다. 모델 spawn/in-process 양쪽에도 적용한다. 설치는 IOG 실행 시 자동 수행하지 않으며 사용자가 먼저 python Lib_installer.py를 실행한다. 이 설치기는 현재 Python의 누락 패키지만 설치·import 검증하고 기존 호환 CUDA를 보존한다. 실제 dev Python3.11/Torch2.11+cu128/GTX1650Ti에서 기존 가중치의 Chronos-2·TimesFM2.5 FX 추론 성공을 확인했다. 6단계 최적화 알고리즘과 원본 데이터는 변경하지 않았다. outputs/installer_validation/summary.md 참조.

대화형 비교표에 1부터 번호를 표시하며 번호 또는 기존 전략 ID로 선택할 수 있다. Enter 추천 선택과 실행 불가 후보 차단은 유지한다. 공통 Decisions.choose를 사용하므로 수요 모델 및 후속 단계 전략 선택에 동일하게 적용된다. 번호 선택/실행 불가 번호 거부/ID/Enter 경로를 확인했다.

선택 비교표는 수요의 검증 MAE 오름차순, 생산의 production_fg_shortage_cost 오름차순, 재고·발주·할인·Endgame의 예상 profit 내림차순으로 표시하고 선택 번호를 이 순서에 대응시킨다. 위험·비추천 할인/Endgame, 평가 부족/기준 실행 미충족 및 선택 불가 후보는 후순위로 구분하며 이들에 성능 등수를 부여하지 않는다. 추천/손실 방지 판단과 알고리즘은 변경하지 않는다. 수요에는 RMSE/WAPE/Bias/방향 적중률도 기존 점수에서 함께 표시한다. 후보 총수와 선택 가능 수를 구분한다. 현재 자동 채택 구성은 P1/P2 모두 기본9+채택 변형2=11개이며 제품별 채택 외생변수의 종류는 다르다. 예전 P1 TimesFM+FX의 누락 JAX 실패는 당시 선택 가능 수만10개로 줄였으며 후보를 제거한 것이 아니다. 최신 실제 저장 결과의 전체 단계 비교표 재표시와 선택 UI 회귀7개(3.429초)를 확인했으며 모델/최적화 재실행은 하지 않았다.


## 자동 재계획 및 outputs 소실 후 실행 복구 (2026-11-05)

기존 재고·발주 기준 시뮬레이션이 실패하면 lot_sizing.repair_plan으로 기존 MRP/로트/일반·긴급발주/MILP와 생산 이동을 재사용해 대안을 평가한다. 재고 단계에서 복구된 production·requirements·receipts를 선택 후 발주로 전달한다. 공급 재계획은 원래 생산의 재발주도 함께 평가해 기존 일괄 긴급조달보다 손익이 악화되는 대안만 남지 않게 했다. 할인 재계획도 납기 실패 시 같은 함수를 호출한다. 과거 확정 기록을 이동하거나 소급 발주하지 않는다.

status의 기존 API는 유지하고 feasibility_status=feasible/repaired/infeasible/unavailable로 실제 제약 검증과 입력 부족을 구분한다. UI도 이를 표시한다. original_failure와 repair.attempts에 복구 전 사유 및 대안별 전체 모의 손익을 남긴다. 판매 손실은 비용/매출 감소로 평가하며 물리적 실행 불가와 구분한다.

작업 중 outputs가 외부에서 삭제됐다. 기존 Codex 작업 로그의 전체 JSON에서 frozen_plan을 복원했고, 채택 설정은 settings/demand_profile.json으로 보관한다. 과거 점수 원문은 복구하지 못했으므로 새 점수·잔차와 기존 검증 산출물은 재생성으로 명시했다. 공식 API 외생변수는 다시 수집했다. 수요 모델 Python·원본 게임 데이터·공식 가중치는 변경하지 않았다.

기본 run은 매 실행 시작마다 외생변수 API를 갱신 요청하고 소스 실패 시 이전 유효 자료를 보존한다. 캐시 경과 시간으로 조회를 생략하지 않는다. 조회 시각과 소스 오류를 기록하고 과거 as-of 실행에서 현재 API 값을 새로 조회하지 않는다. 모델별 기존 가용 시각 필터/미래 외생변수 유지 규칙은 그대로다. 원본 공개 빈티지 인증을 새로 주장하지 않는다.

점수 보고서가 없거나 무결성 확인에 실패해도 추론을 막지 않는다. 정상 run에서 고정된 기존 모델·12주 검증으로 점수/잔차를 자동 재생성하고 해시·생성 시각·새 결과 경로를 설정에 기록한다. 새 생성시각 이전 as-of에서는 읽지 않는다. 재생성 기간에 다른 모델 변수를 선정하지 않고 기존 Context1024를 유지한다. 검증 후 GPU 캐시를 비워 후속 bounded worker와의 메모리 충돌을 피한다.

실제 검증은 outputs/repair_validation/summary.md와 manifest.json을 참조한다. 성적 파일을 별도 이름으로 백업해 누락을 만든 뒤 무인자 python IOG.py가 API 갱신·성적 복구·6단계 사용자 선택·manual_instructions.csv·제작자 문구/y 종료까지 완료했다. 전체181개 테스트71.371초 통과.

## 최종 입력 HTML 표시

모든 단계 선택 후 publish가 기존 CSV를 저장한 다음 result.manual_report로 manual_instructions.html을 생성한다. 최종 화면에도 같은 CSV에서 오늘 생산/전체 JobID/발주/다음 날 할인을 요약한다. 대화형 일반 실행은 브라우저 열기를 요청하고 실패해도 종료된다. 미선택 미리보기는 입력 HTML을 생성하지 않으며 선택 완료된 검토안은 미확정 경고를 표시한다. 기존 계산/선택/시뮬레이션은 변경하지 않았다. 실제 사용자 실행 outputs/20261105T215759634997_1fc86666에서 CSV195행/순서52건, 손익/재고 및 Windows Chrome 표시를 확인했다. 표시 테스트4개·기존 UI7개 통과. 세부 사항은 result/manual_report.md와 outputs/html_validation/browser_check.json 참조.

## 최신 AUTO 자료·오늘 계획 연결 수정 (2026-11-06)

이 절은 이전의 과거 상태 기준시각 되돌리기 설명을 대체한다. 시장 as-of는 실제 실행 시각을 유지한다. 시스템11/6·장부11/5 자료는11/6 계획을 시작하고 당일 입고를 포함한다. AUTO의 예정 Job 수와 실제 생산 Job 수를 분리하고 STOCKOUT 장부를 반영했다. 두 제품의 생산 선택 후 기존 MRP/수급 재계획으로 자재 가능 계획을 만들고 재고 비교에 전달한다. 요청 계획은 production_supply_alignment.requested_production으로 보존한다. 재계획에서도 선택한 순서 알고리즘을 유지한다.

첫날 재고보다 높은 안전재고 목표가 최초 입고 전까지 충족되지 않는 경우, 데이터 누락이 아니라 해당 전략 목표 조건으로 표시한다. 물리적으로 가능한 무안전재고 대안과 별도로 비교하며 목표를 몰래 완화하지 않는다. 과거 AUTO 실적이 있다고 모든 미래 생산/안전재고 목표가 충족되는 것으로 간주하지 않는다.

최신 실제 실행 근거: `outputs/20261106T032451168012_e6b5a5b3/validation_summary.md`. 전체204개 테스트 통과,6단계 선택 및 최종 입력표 생성 성공. 원본 데이터 변경 없음.

## 비교 설명 문구 정리 (2026-11-06)

계산·추천·선택 가능 조건은 변경하지 않았다. 초기 안전재고 미달은 게임 규칙 위반이 아닌 현재 구현의 매일 목표 유지 조건에 의한 제외임을 표시한다. 발주는 Solver 실행·최적성 확인 결과에 따라 고정/재계획 생산 기준 발주비용 최적해와 최적성 확인 전 실행 가능안을 구분한다. 재계획 대안에는 일반적인 공동 전역 최적성 경고 대신 실제 탐색 결과를 설명한다.

## 부족 상태의 전략 비교 수정 (2026-11-06)

이전 '매일 목표 유지 미충족 후보 제외' 설명은 폐기한다. 안전재고는 사용자 운영 목표이며 실제 생산 자재 부족과 구분한다. 초기 미달 후보를 제외하던 분기와 중복 진단을 제거하고 공통 safety_stock.assess를 재고·재계획·발주·Endgame에 사용한다. 터미널 비교에는 목표·미달 일수·최대 부족·지속 회복일을 표시한다. 선택·추천 순서는 기존 손익 기준이고, 임의 목표미달 벌점은 추가하지 않는다. 원본과 수요 모델은 변경하지 않는다.

이번 수정의 실제 실행·전체207개 테스트·9개 재고 후보·설정 변경 검증: `outputs/20261106T080428768397_b59cd955/validation_summary.md`.

## Naive의 실전 자동 추천 제외 (2026-11-06)

Naive의 예측·백테스트 점수는 변경하지 않는다. 실전 수요 비교표에서는 비교 기준으로 별도 표시하고 자동 추천·Enter 기본 적용·비대화형 미리보기 대체 대상에서 제외한다. 기존 동결 점수의 추천이 Naive이면 다른 실행 가능한 모델 중 검증 MAE로 실전 추천을 정한다. 추천 모델의 MAE가 Naive보다 나쁘면 해당 수치를 표시한다. 다른 모델이 모두 실패하면 Naive로 자동 대체하지 않는다. 번호/ID 또는 기존 명시 선택으로 사용자가 직접 Naive를 지정하는 기능은 유지한다. 다른 다섯 영역의 계산은 변경하지 않았다.

## 할인 기간·손익 설명 보완 (2026-11-06)

할인 탐색을 다음 주 일요일에서 전체 예측 종료일까지 확장했다. 선택 직후 터미널에 오늘을 포함한 전체 할인 경로와 입력일을 출력한다. 오늘은 이미 적용 중으로 구분하고 나머지 날짜는 전날 입력한다. 후보의 대표 다음날 할인율만 보여주던 설명을 전체 일정의 기간·전체 기간 ΔProfit으로 바꾸었다. 선택한 전체 일정은 기존 Endgame·공통 시뮬레이터·CSV에 그대로 전달한다. 수요·생산·재고·발주 알고리즘은 변경하지 않았다.

검증: 할인/HTML27개 테스트 통과. 기존 실제 실행의 상태·예측·명시 선택을 재사용해11/7~12/4의28일 탐색과 전체0% 장부 동일성을 확인했다. 새 시장 조회/수요 모델 재실행은 하지 않았다. `outputs/20261106_discount_full_horizon/discount_scope_validation.json` 및 `discount_tests.log` 참조.

GitHub 준비 정리: 과거 검증 manifest의 result는 PROJECT_ROOT 기준으로 해석해 기존 절대경로와 이동 가능한 상대경로를 모두 지원한다. 검증 manifest 3개는 상대경로로 정리했다. 일반 실행·전략·시뮬레이션은 변경하지 않았다.
