"""과거의 나였다면 — 라운드 첫날(11/01)부터 이 프로그램(수정본)이 직접 결정했다면 결과가 어땠을지.

운영 방식(실제 게임과 같게):
  - 매주 토요일 23:59: 다음 주(일~토) 생산 Jobs 확정 (계산 구간 = 지금 ~ 다음 주 일요일)
  - 매일 18:00(20시 정산 전): 그날 재고·입고 예정으로 다시 계산해 그날 발주만 넣음
  - 결과는 실제 수요(원장 판매+품절)와 게임 규칙(부분 생산 포함)으로 계산
제한: 수요모델은 이번 실행 선택(P1 timesfm+fx, P2 technical.trend)으로 고정, 할인 없음.
usage: python -I counterfactual.py IOG_ROOT OUT_JSON
"""
import json
import sys
import tempfile
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
import forecast as fc  # noqa: E402
import safety_stock as ssm  # noqa: E402
from demand.exogenous import fetch_sources  # noqa: E402
from load import load_market, load_status  # noqa: E402
from ordering import plan_supply  # noqa: E402
from rules import MATERIALS, PRODUCTS, _read_settings, load_policy, load_rules  # noqa: E402
from scheduling import load_tables, schedule  # noqa: E402
from settings.time import KST, MarketCalendar, date_range, parse_date  # noqa: E402
from simulate import ledger_daily, simulate  # noqa: E402

MODELS = {'P1': 'timesfm+fx', 'P2': 'technical.trend'}
S = root / "userinput/professor's files/IOG_program_setting.txt"
R, POL = load_rules(S), load_policy(root / 'settings/policy.json')
STATE = load_status(root / 'userinput/IOG_gamedata/status_raw.txt')
TABLES, _ = load_tables(root / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip", R)
ENDGAME = parse_date((root / 'userinput/IOG_gamedata/endgame_date').read_text().strip())
INIT = _read_settings(S)
first_day = min(r['date'] for r in STATE['ledger'])
last_day = STATE['snapshot_day']
now = datetime.now(KST)
history_days = 400
cal = MarketCalendar(now.date() - timedelta(days=history_days + 40), ENDGAME + timedelta(days=14))
obs, _ = load_market(R, cal, now, history_days, STATE)
with tempfile.TemporaryDirectory() as tmp:
    exo = fetch_sources(Path(tmp) / 'x.json', start=(now.date() - timedelta(days=history_days + 40)).isoformat(),
                        end=now.date().isoformat())
actual_demand = {p: {d: STATE['realized_demand'][p].get(d, 0) for d in date_range(first_day, last_day)}
                 for p in PRODUCTS}
ipj = R['items_per_job']


def at(day, hour, minute=0):
    return datetime.combine(day, dtime(hour, minute), tzinfo=KST)


def next_sunday(day):
    return day + timedelta(days=(6 - day.weekday()) % 7 or 7)


sigma_cache = {}


def sigma_rho(cutoff):
    """그 시점 토요일 23:59 기준 선택 모델 백테스트 오차로 σ·ρ (이후 정보 사용 안 함)."""
    if cutoff not in sigma_cache:
        res = {}
        for p in PRODUCTS:
            bt = fc.backtest(obs[p], p, [MODELS[p]], cutoff, R, cal, POL, exo, progress=lambda *_: None)
            res[p] = bt['models'][MODELS[p]]['residuals']
        sig = {p: ssm.forecast_sigma(list(res[p].values())) for p in PRODUCTS}
        sigma_cache[cutoff] = (sig, ssm.residual_correlation(res['P1'], res['P2']))
    return sigma_cache[cutoff]


def plan(as_of, start, inventory, pending, locked, sat_cutoff):
    # IOG --week next: 입력 주간 = 기준일 다음 주(일~토), 계산 구간 = ~ 그다음 일요일
    input_start = next_sunday(as_of.date())
    horizon = ENDGAME                                   # 롤링 호라이즌
    days = date_range(start, horizon)
    demand = {p: fc.final_forecast(MODELS[p], obs[p], p, as_of, days[0], days[-1], R, cal, POL, exo) for p in PRODUCTS}
    sig, rho = sigma_rho(sat_cutoff)
    fg_t = {p: ssm.fg_targets(ssm.fg_safety_stock(sig[p], R), days, ENDGAME,
                              POL['safety_stock']['endgame_residual_ratio'], R) for p in PRODUCTS}
    mat_t = ssm.material_targets(ssm.material_safety_stock(sig, rho, R), days, ENDGAME, R)
    return plan_supply(days, demand, inventory, pending, fg_t, mat_t, R, cal, locked), input_start


makespans = {}


def mk(p, d, jobs):
    if not jobs:
        return 0
    key = (p, d.weekday(), jobs)
    if key not in makespans:
        makespans[key] = schedule(TABLES[p][d.weekday()], jobs, POL, full=True, label=f'cf-{p}-{key}')['makespan']
    return makespans[key]


inventory = {**{m: int(INIT[f'{m}_INIT']) for m in MATERIALS}, **{p: 0 for p in PRODUCTS}}
pending, decided, rows, log = [], {}, [], []

# 라운드 전날 토요일 23:59: 첫 주 생산 확정
sat = first_day - timedelta(days=1)
supply, input_start = plan(at(sat, 23, 59), first_day, inventory, pending, {}, at(sat, 23, 59))
for d in date_range(first_day, first_day + timedelta(days=6)):
    for p in PRODUCTS:
        decided[(p, d)] = supply['jobs'][(p, d)]
log.append({'run': str(sat), 'week_jobs': {f'{p} {d}': decided[(p, d)] for (p, d) in sorted(decided)}})

for d in date_range(first_day, last_day):
    as_of = at(d, 18)
    last_sat = d - timedelta(days=(d.weekday() + 2) % 7)
    locked = {k: v for k, v in decided.items() if k[1] >= d}
    supply, input_start = plan(as_of, d, inventory, [o for o in pending if o['arrival'] >= d], locked,
                               at(last_sat, 23, 59))
    today_orders = [o for o in supply['orders'] if o['date'] == d]
    pending += today_orders
    if d.weekday() == 5:                        # 토요일 23:59: 다음 주 생산 확정 (그 시점 정보로 다시 계산)
        sat_supply, nxt = plan(at(d, 23, 59), d, inventory, [o for o in pending if o['arrival'] >= d],
                               {k: v for k, v in decided.items() if k[1] >= d}, at(d, 23, 59))
        for dd in date_range(nxt, nxt + timedelta(days=6)):
            for p in PRODUCTS:
                decided[(p, dd)] = sat_supply['jobs'][(p, dd)]
    production = {(p, d): {'jobs': decided[(p, d)], 'makespan': mk(p, d, decided[(p, d)])} for p in PRODUCTS}
    row = simulate([d], inventory, pending, production, {p: {d: actual_demand[p][d]} for p in PRODUCTS}, {}, R, 0.0)[0]
    if any(row[f'{p}_jobs'] != decided[(p, d)] for p in PRODUCTS):     # 부분 생산: 실제 생산 Job 기준 Makespan
        production = {(p, d): {'jobs': row[f'{p}_jobs'], 'makespan': mk(p, d, row[f'{p}_jobs'])} for p in PRODUCTS}
        row = simulate([d], inventory, pending, production, {p: {d: actual_demand[p][d]} for p in PRODUCTS}, {}, R, 0.0)[0]
    inventory = {k: row[f'{k}_close'] for k in (*PRODUCTS, *MATERIALS)}
    rows.append(row)
    log.append({'run': str(d), 'orders': [(o['material'], o['mode'], o['quantity'], str(o['arrival'])) for o in today_orders],
                'planned': {p: decided[(p, d)] for p in PRODUCTS}, 'produced': {p: row[f'{p}_jobs'] for p in PRODUCTS},
                'profit': row['profit']})
    print(d, 'P1', decided[('P1', d)], '→', row['P1_jobs'], 'P2', decided[('P2', d)], '→', row['P2_jobs'],
          'orders', [(o['material'], o['mode'], o['quantity']) for o in today_orders], f'profit {row["profit"]:,.0f}',
          flush=True)

actual = ledger_daily(STATE)
keys = ('revenue', 'purchase', 'ordering', 'setup', 'labor', 'ext', 'fg_holding', 'material_holding', 'stockout',
        'expense', 'profit')
out = {
    'cf_daily': [{k: (str(v) if k == 'date' else v) for k, v in r.items()} for r in rows],
    'actual_daily': [{k: (str(v) if k == 'date' else v) for k, v in r.items()} for r in actual],
    'cf_total': {k: sum(r[k] for r in rows) for k in keys},
    'actual_total': {k: sum(r[k] for r in actual) for k in keys},
    'cf_end_inventory': inventory, 'actual_end_inventory': {k: STATE['inventory'][k] for k in (*PRODUCTS, *MATERIALS)},
    'cf_pending_unpaid': [(o['material'], o['mode'], o['quantity'], str(o['arrival'])) for o in pending
                          if o['arrival'] > last_day],
    'cf_lost': {p: sum(r[f'{p}_lost'] for r in rows) for p in PRODUCTS},
    'log': log,
}
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
print(json.dumps({'cf_total': out['cf_total'], 'actual_total': out['actual_total'], 'cf_lost': out['cf_lost'],
                  'cf_end': inventory, 'actual_end': out['actual_end_inventory']}, ensure_ascii=False, indent=1))
