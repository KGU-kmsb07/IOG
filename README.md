# IOG 5.0.3 — Lean DSS

IOG(재고·주문·생산 경영 게임)용 의사결정 지원 프로그램입니다. 4.x를 새로 짠 경량판으로,
**게임 원장을 읽고 → 수요를 예측하고 → 생산·발주·순서·할인을 계획해 → 게임에 입력할 값을 출력**합니다.

- 팀: KGU / 26_KGU_Team2 · 라운드 R2602C
- 실행 중 사용자가 고르는 것은 **수요모델**과 **할인 모드** 두 가지뿐이고, 나머지는 계산 결과를 그대로 씁니다.
- 입력이나 계산이 실패하면 추정값으로 대체하지 않고 오류로 멈춥니다.

## 실행

```bash
pip install -r requirements.txt          # Python 3.11
python IOG.py                            # 대화형 (Enter = 추천값)
python IOG.py --yes --discount none      # 묻지 않고 추천값으로 실행
python -m pytest -q tests/               # 테스트
```

| 옵션 | 설명 |
| :--- | :--- |
| `--as-of ISO` | 기준시각 (기본: 지금, KST) |
| `--week current\|next` | 입력 대상 주간 (기본: 다음 주) |
| `--model P1=ID` | 수요모델 직접 지정 (백테스트를 통과한 후보만) |
| `--discount none\|optimize\|endgame` | 할인 모드 |
| `--yes` | 묻지 않고 추천값 사용 |

입력 파일
- `userinput/professor's files/IOG_program_setting.txt` — 게임 설정 (모든 비용·리드타임·BOM의 출처)
- `userinput/professor's files/ProcessingTimeTable_P1_P2.zip` — 제품×요일 처리시간표
- `userinput/IOG_gamedata/status_raw.txt` — 게임 STATUS (매일 새로 받아 교체)
- `userinput/IOG_gamedata/endgame_date` — 게임 종료일
- `settings/policy.json` — 운영 파라미터 (학습기간, 종료일 안전재고 비율, IG, 할인 탄력도)

## 계산 방법

| 단계 | 방법 |
| :--- | :--- |
| 검증 | 게임 원장 전 줄을 설정 규칙으로 다시 계산해 대조. 한 건이라도 다르면 중단 |
| 시세 | yfinance — P1 = 삼성전자(005930.KS) 당일 종가, P2 = BTC-USD 전날(UTC) 종가. 원장에 실현수요가 있는 날은 원장 값 |
| 수요예측 | WMA3 · Technical(Trend/RSI) · LightGBM · Chronos2 · TimesFM (4.x 승계). 토요일 23:59 기준 walk-forward 백테스트, MAE 최소 모델 추천 |
| 안전재고 | Newsvendor: CR = 250/(250+30), Z* ≈ 1.2419, σ = 선택 모델의 백테스트 RMSE, L = M2 긴급 리드타임. M2는 P1·P2 예측오차 상관으로 리스크 풀링. 종료일 직전에는 SS* × 0.3까지 축소 |
| 생산량 | Jobs = min(500, ⌈max(0, 수요 − 기초재고 + 안전재고) / 1,000⌉). P1은 거래일만, P2는 매일 |
| 발주 | 자재 수지 MILP(HiGHS) — 구매비+발주비+자재유지비 최소화, 자재 안전재고 하한, M2 일반/긴급 선택 |
| 생산 순서 | 20대 기계 순열 플로우숍 Makespan 최소화: NEH → Iterated Greedy (Ruiz & Stützle 2007) |
| 할인 | 안 함 / 날짜별 최적 할인율 / 엔드게임(종료일 재고를 안전재고 × 0.3 이하로 소진) — MILP |

## 산출물 (`outputs/<실행ID>/`)

| 파일 | 내용 |
| :--- | :--- |
| `manual_instructions.html` | 보고서 — 수요예측 · 재고·발주 · 생산(JobID 복사) · 할인 / 재고 흐름(엑셀형, 실적+계획, 안전재고 열) · 손익 · 선택·이론 · 원본 입력값 |
| `manual_instructions.csv` / `weekly_instructions.csv` | 전체 / 이번 입력 주간 지침 |
| `forecast.csv`, `backtest.csv` | 수요예측, 후보 모델 성적 |
| `scenario_daily.csv`, `inventory_flow.csv` | 일별 손익, 재고 흐름 |
| `game_checks.csv` | 원장 대조 결과 |
| `result.json` | 전체 결과 |

실행할 때마다 새 폴더를 만들고, 기존 결과를 덮어쓰지 않습니다.

## 파일 구성

```
IOG.py            전체 흐름
rules.py          설정 파일 읽기, 생산비 계산
load.py           STATUS·원장 파싱, 시세 수집
forecast.py       수요예측 백테스트·예측
safety_stock.py   안전재고, 생산량
ordering.py       발주 MILP
scheduling.py     NEH, Iterated Greedy
discount.py       할인 MILP
simulate.py       일별 시뮬레이터, 원장 대조
report.py         CSV·JSON·HTML 출력
demand/           수요예측 모델 (4.x 승계)
settings/         달력·수요 프로파일 (4.x 승계), policy.json
tests/            테스트
```

## 버전

- **5.0.3** — 재고 흐름 표에 그날 안전재고 열 표시
- **5.0.1** — 새판 첫 버전. CP-SAT 단계는 IG 결과를 개선하지 못해 제거
- 4.x — `4.2` 브랜치

made by kgu-kmsb07
