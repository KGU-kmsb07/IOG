import itertools
import random
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

import discount as dsc
import safety_stock as ssm
from load import actual_flow, load_status, parse_status, realized_demand
from ordering import _lot_sizing, optimize_orders, plan_supply
from rules import load_policy, load_rules, production_cost
from scheduling import _best_insertion, iterated_greedy, load_tables, lower_bound, makespan, neh
from settings.time import MarketCalendar, date_range
from rules import MATERIALS, PRODUCTS, _read_settings
from simulate import COST_KEYS, feasible_jobs, ledger_daily, reconcile_ledger, simulate

ROOT = Path(__file__).resolve().parents[1]
RULES = load_rules(ROOT / "userinput/professor's files/IOG_program_setting.txt")
POLICY = load_policy(ROOT / 'settings/policy.json')
STATE = load_status(ROOT / 'tests/fixtures/status_team2_1121.txt', POLICY['discount']['elasticity'])   # 2조 11/21 실데이터 스냅샷
TABLES, _ = load_tables(ROOT / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip", RULES)


# ── 규칙·원장 ────────────────────────────────────────────────────────────────

def test_production_cost_matches_pdf_example():
    c = production_cost('P1', 9466, RULES)          # PDF: 94시간 → 70×10만 + 24×20만 = 1,180만
    assert c['labor'] + c['ext'] == 11_800_000 and c['setup'] == 5_000_000


def test_rules_read_from_settings():
    assert RULES['bom'] == {'P1': {'M1': 1, 'M2': 2, 'M3': 0}, 'P2': {'M1': 0, 'M2': 2, 'M3': 1}}
    assert RULES['setup']['P2'] == 4_000_000 and RULES['lead']['M2'] == {'normal': 8, 'urgent': 2}
    assert RULES['weekend_demand'] == {'P1': False, 'P2': True}


def test_missing_setting_is_an_error(tmp_path):
    src = (ROOT / "userinput/professor's files/IOG_program_setting.txt").read_text(encoding='utf-8')
    bad = tmp_path / 's.txt'
    bad.write_text('\n'.join(l for l in src.splitlines() if not l.startswith('BACK_COST_UNIT')), encoding='utf-8')
    with pytest.raises(ValueError, match='BACK_COST_UNIT'):
        load_rules(bad)


def test_every_ledger_line_reproduces_from_rules():
    checks = reconcile_ledger(STATE, RULES)
    assert checks and all(c['matched'] for c in checks), [c for c in checks if not c['matched']][:3]


def test_status_requires_all_sections():
    with pytest.raises(ValueError, match='필수 섹션'):
        parse_status('[META]\nsys_today=2026-11-20\n')


def test_actual_flow_rebuilds_stock_back_from_current():
    rows = actual_flow(STATE)
    last = rows[-1]
    assert last['date'] == STATE['snapshot_day']
    assert all(last[f'{p}_close'] == STATE['inventory'][p] for p in ('P1', 'P2'))
    for a, b in zip(rows, rows[1:]):
        for p in ('P1', 'P2'):
            assert b[f'{p}_close'] == a[f'{p}_close'] + b[f'{p}_produced'] - b[f'{p}_sales'] >= 0


def test_replay_reproduces_game_history():
    """게임에 입력된 Jobs·실제 발주·실제 수요로 라운드 첫날부터 다시 돌리면 게임 원장과 매일 같아야 한다
    (부분 생산 규칙, 입고 당일 투입, 생산 당일 판매, 비용 시점을 한꺼번에 확인)."""
    days = date_range(min(r['date'] for r in STATE['ledger']), STATE['snapshot_day'])
    mv = STATE['sections']['MATERIAL_MOVEMENTS']['rows']
    # 초기 자재는 라운드 전날 입고 기록으로 들어온다
    opening = {m: sum(int(r['in_qty']) for r in mv if r['material'] == m and r['in_date'] != 'NULL'
                      and date.fromisoformat(r['in_date']) < days[0]) for m in MATERIALS}
    init = _read_settings(ROOT / "userinput/professor's files/IOG_program_setting.txt")
    assert opening == {m: int(init[f'{m}_INIT']) for m in MATERIALS}
    opening.update({p: 0 for p in PRODUCTS})
    orders = [{'material': o['material'], 'mode': o['order_type'].lower(), 'quantity': int(o['qty']),
               'arrival': date.fromisoformat(o['delivered_date'])}
              for o in STATE['sections']['MATERIAL_ORDERS']['rows'] if o['delivered_date'] not in ('None', 'NULL')]
    production = {(r['product'], r['date']): {'jobs': r['jobs'], 'makespan': r['makespan']} for r in STATE['produced']}
    demand = {p: {d: STATE['realized_demand'][p].get(d, 0) for d in days} for p in PRODUCTS}
    rows = simulate(days, opening, orders, production, demand, STATE['discount_rates'], RULES,
                    POLICY['discount']['elasticity'])                 # 팀원이 할인한 날도 게임 규칙대로
    produced = {(r['product'], r['date']): r['produced_qty'] for r in STATE['produced']}
    actual = {r['date']: r for r in actual_flow(STATE)}
    ledger = {r['date']: r for r in ledger_daily(STATE)}
    for r in rows:
        d = r['date']
        for p in PRODUCTS:
            assert r[f'{p}_jobs'] * 1000 == produced.get((p, d), 0), (d, p)
            assert r[f'{p}_close'] == actual[d][f'{p}_close'], (d, p)
        for k in ('revenue', *COST_KEYS):
            assert r[k] == pytest.approx(ledger[d][k]), (d, k)
    assert all(rows[-1][f'{k}_close'] == STATE['inventory'][k] for k in (*PRODUCTS, *MATERIALS))


def test_teammate_discount_is_restored_to_base_demand():
    """팀원이 할인한 날: 원장 단가는 할인가(⌊250×0.95⌋ = 237원), 판매량은 할인 전 수요로 되돌린다."""
    assert dsc.unit_price(250, 0.05) == 237 and dsc.unit_price(250, 0.2) == 200 and dsc.unit_price(350, 0) == 350
    ledger = [{'action': 'SALES_P1', 'date': date(2026, 11, 20), 'description': '192255 items * $237, dc 0.05'},
              {'action': 'SALES_P2', 'date': date(2026, 11, 20), 'description': '61907 items * $350, dc 0.00'}]
    demand = realized_demand(ledger, 1.0)
    assert demand['P1'][date(2026, 11, 20)] == 183_100 and demand['P2'][date(2026, 11, 20)] == 61_907
    assert dsc.effective_demand(183_100, 0.05, 1.0) == 192_255                 # 되돌린 값에 다시 할인을 걸면 원장 값
    for base in range(60_000, 60_200):                                           # 버림이 끼는 경우도 정확히 역산
        for rate in (0.01, 0.03, 0.05, 0.17):
            assert dsc.base_demand(dsc.effective_demand(base, rate, 1.0), rate, 1.0) == base


def test_realized_demand_is_sales_plus_stockout():
    assert STATE['realized_demand']['P1'][date(2026, 11, 19)] == 195_800
    assert date(2026, 11, 15) not in STATE['realized_demand']['P1']     # 일요일 P1 수요 없음


# ── 스케줄링 ─────────────────────────────────────────────────────────────────

def _slow_makespan(P, seq):
    c = [0] * P.shape[1]
    for j in seq:
        c[0] += int(P[j, 0])
        for k in range(1, P.shape[1]):
            c[k] = max(c[k], c[k - 1]) + int(P[j, k])
    return c[-1]


def test_makespan_and_taillard_insertion_match_brute_force():
    P, rng = TABLES['P1'][4], random.Random(7)
    for _ in range(10):
        seq = rng.sample(range(500), rng.randint(1, 30))
        assert makespan(P, seq) == _slow_makespan(P, seq)
        job = next(j for j in range(500) if j not in seq)
        _, c = _best_insertion(P, seq, job)
        assert c == min(_slow_makespan(P, seq[:k] + [job] + seq[k:]) for k in range(len(seq) + 1))


def test_neh_ig_never_worse_and_valid():
    P = TABLES['P2'][2]
    seq, c_neh = neh(P, list(range(40)))
    seq2, c_ig, _ = iterated_greedy(P, seq, 4, 0.4, 30, random.Random(1))
    assert c_ig <= c_neh
    assert sorted(seq2) == list(range(40)) and makespan(P, seq2) == c_ig


def test_ig_stop_is_deterministic_and_waits_patience():
    P = TABLES['P1'][0]
    seq, _ = neh(P, list(range(60)))
    a = iterated_greedy(P, seq, 4, 0.4, 10, random.Random(1))
    assert a == iterated_greedy(P, seq, 4, 0.4, 10, random.Random(1))   # 시간과 무관하게 같은 결과
    assert a[2] >= 10                                                     # 절감 없이도 patience회는 돈다


def test_ig_finds_optimum_on_small_instance():
    P = TABLES['P1'][0]
    jobs = list(range(6))
    best = min(_slow_makespan(P, list(p)) for p in itertools.permutations(jobs))
    seq, _ = neh(P, jobs)
    _, c, _ = iterated_greedy(P, seq, 4, 0.4, 30, random.Random(1))
    assert c == best


def test_lower_bound_never_exceeds_optimum():
    for p, wd in (('P1', 0), ('P2', 3)):
        P = TABLES[p][wd]
        jobs = list(range(7))
        best = min(_slow_makespan(P, list(q)) for q in itertools.permutations(jobs))
        assert lower_bound(P, jobs) <= best


# ── 안전재고·생산량 ──────────────────────────────────────────────────────────

def test_newsvendor_safety_stock():
    assert ssm.critical_ratio(RULES) == pytest.approx(250 / 280)
    assert ssm.z_star(RULES) == pytest.approx(1.2419, abs=1e-3)
    ss = ssm.fg_safety_stock(5000, RULES)
    assert ss % 1000 == 0 and ss == 9000            # ceil(1.2419·5000·√2 / 1000)·1000


def test_production_safety_stock_multiplier_rounds_up_to_jobs():
    assert ssm.scale_fg(35_000, 1.0, RULES) == 35_000
    assert ssm.scale_fg(35_000, 1.8, RULES) == 63_000      # 63000.000…01을 64,000으로 올리지 않음
    assert ssm.scale_fg(35_000, 1.3, RULES) == 46_000      # 45,500 → 1 Job 단위 올림
    assert ssm.scale_fg(4_000, 2.3, RULES) == 10_000       # 9,200 → 10,000
    assert ssm.FG_MULTIPLIERS[0] == 1.0                    # 첫 배수가 잔업 우려의 비교 기준


def test_sigma_needs_backtest_errors():
    with pytest.raises(ValueError):
        ssm.forecast_sigma([100.0])


def test_endgame_taper_reaches_ratio():
    end = date(2026, 12, 4)
    t = ssm.fg_targets(10_000, date_range(end - timedelta(days=4), end), end, 0.3, RULES)
    assert t[end - timedelta(days=4)] == 10_000 and t[end] == 3_000


def test_production_plan_respects_trading_days_and_formula():
    days = date_range(date(2026, 11, 20), date(2026, 11, 23))           # 금·토·일·월
    cal = MarketCalendar(days[0], days[-1])
    demand = {'P1': {d: (0 if d.weekday() >= 5 else 100_000) for d in days}, 'P2': {d: 50_000 for d in days}}
    targets = {p: {d: 5_000 for d in days} for p in demand}
    jobs = ssm.production_plan(days, demand, {'P1': 20_000, 'P2': 0}, targets, RULES, cal)
    assert jobs[('P1', days[0])] == 85 and jobs[('P1', days[1])] == 0 and jobs[('P1', days[2])] == 0
    assert jobs[('P2', days[0])] == 55 and jobs[('P2', days[1])] == 50


# ── 발주 DP ──────────────────────────────────────────────────────────────────

def test_orders_cover_requirement_and_safety_stock():
    days = date_range(date(2026, 11, 20), date(2026, 12, 4))
    jobs = {(p, d): (100 if p == 'P1' else 50) for p in ('P1', 'P2') for d in days}
    targets = {m: {d: 10_000 for d in days} for m in ('M1', 'M2', 'M3')}
    opening = {'M1': 2_000_000, 'M2': 4_000_000, 'M3': 1_000_000}
    orders, cuts = optimize_orders(days, jobs, opening, [], targets, RULES)
    assert not cuts
    stock = dict(opening)
    for i, d in enumerate(days):
        for o in orders:
            if o['arrival'] == d:
                stock[o['material']] += o['quantity']
        for m in stock:
            stock[m] -= sum(RULES['bom'][p][m] * 1000 * jobs[(p, d)] for p in ('P1', 'P2'))
            assert stock[m] >= 0
            if i >= RULES['lead'][m]['normal']:
                assert stock[m] >= 10_000


def test_orders_cut_only_when_material_cannot_arrive():
    days = date_range(date(2026, 11, 20), date(2026, 11, 30))
    jobs = {(p, d): (0 if p == 'P1' else 50) for p in ('P1', 'P2') for d in days}
    targets = {m: {d: 0 for d in days} for m in ('M1', 'M2', 'M3')}
    orders, cuts = optimize_orders(days, jobs, {'M1': 0, 'M2': 10_000_000, 'M3': 60_000}, [], targets, RULES)
    # M3 일반 리드타임 5일: 6만 개로 첫날 50 Jobs, 둘째 날 10 Jobs → 그 뒤 4일은 생산 불가
    assert sum(cuts.values()) == 40 + 50 * 3 and all(d < days[5] for _, d in cuts)


def test_no_urgent_order_when_normal_lead_covers():
    # M2 재고가 일반 리드(8일) 전까지 소요를 딱 맞추면, 안전재고 하한 때문에 긴급 발주를 사지 않는다
    days = date_range(date(2026, 11, 20), date(2026, 12, 4))
    jobs = {(p, d): (50 if p == 'P2' else 0) for p in ('P1', 'P2') for d in days}
    targets = {m: {d: 10_000 for d in days} for m in ('M1', 'M2', 'M3')}
    orders, cuts = optimize_orders(days, jobs, {'M1': 0, 'M2': 800_000, 'M3': 10**7}, [], targets, RULES)
    assert not cuts and not [o for o in orders if o['mode'] == 'urgent']


def _plan_cost(m, days, consume, opening, floors, orders):
    stock, cost = opening, 0.0
    for i, d in enumerate(days):
        stock += sum(o['quantity'] for o in orders if o['arrival'] == d) - consume[i]
        assert stock >= floors[i]
        cost += RULES['material_holding'][m] * stock
    return cost + sum(RULES['order_cost'][m][o['mode']] + RULES['unit_cost'][m][o['mode']] * o['quantity']
                      for o in orders)


def _milp_cost(m, consume, opening, floors):
    """기준 정답: 같은 자재 문제를 MILP로 정확히 푼 최소비용."""
    from scipy.optimize import Bounds, LinearConstraint, milp
    T, h = len(consume), RULES['material_holding'][m]
    arr = [(mode, t) for mode, lead in RULES['lead'][m].items() for t in range(lead, T)]
    n, big = 2 * len(arr) + T, sum(consume) + max(floors)
    cost = ([RULES['unit_cost'][m][mo] for mo, _ in arr] + [RULES['order_cost'][m][mo] for mo, _ in arr] + [h] * T)
    A, lo, hi = [], [], []
    for i in range(T):                      # 재고[i] − 재고[i−1] − Σ입고[i] = 기초(첫날) − 소요[i]
        row = [0.0] * n
        row[2 * len(arr) + i] = 1
        if i:
            row[2 * len(arr) + i - 1] = -1
        for k, (_, t) in enumerate(arr):
            if t == i:
                row[k] = -1
        rhs = (opening if i == 0 else 0) - consume[i]
        A.append(row); lo.append(rhs); hi.append(rhs)
    for k in range(len(arr)):               # 입고 ≤ M·발주여부
        row = [0.0] * n
        row[k], row[len(arr) + k] = 1, -big
        A.append(row); lo.append(-np.inf); hi.append(0)
    res = milp(cost, integrality=[1] * (2 * len(arr)) + [0] * T,
               bounds=Bounds([0] * (2 * len(arr)) + floors, [big] * len(arr) + [1] * len(arr) + [np.inf] * T),
               constraints=LinearConstraint(np.array(A), lo, hi))
    assert res.status == 0
    return res.fun


def test_order_dp_matches_exact_milp_on_random_cases():
    rng = random.Random(7)
    days = date_range(date(2026, 11, 1), date(2026, 11, 12))
    for _ in range(10):
        for m in ('M1', 'M2', 'M3'):
            consume = [rng.choice((0, rng.randrange(50_000, 400_000))) for _ in days]
            first = min(RULES['lead'][m].values())
            opening = sum(consume[:first]) + rng.randrange(0, 200_000)
            floors = [rng.randrange(0, 60_000) if i >= RULES['lead'][m]['normal'] else 0 for i in range(len(days))]
            orders = _lot_sizing(m, days, consume, [0] * len(days), opening, floors, RULES)
            assert _plan_cost(m, days, consume, opening, floors, orders) == pytest.approx(
                _milp_cost(m, consume, opening, floors), abs=1e-6)


def test_locked_days_keep_entered_jobs_and_consume_in_date_order():
    days = date_range(date(2026, 11, 20), date(2026, 11, 29))
    cal = MarketCalendar(days[0], days[-1])
    demand = {'P1': {d: 0 for d in days}, 'P2': {d: 50_000 for d in days}}
    zero = {p: {d: 0 for d in days} for p in demand}
    locked = {('P2', days[0]): 50, ('P2', days[1]): 50, ('P1', days[0]): 0, ('P1', days[1]): 0}
    supply = plan_supply(days, demand, {'P1': 0, 'P2': 0, 'M1': 0, 'M2': 10**7, 'M3': 66_000}, [], zero,
                         {m: {d: 0 for d in days} for m in ('M1', 'M2', 'M3')}, RULES, cal, locked)
    # 게임처럼 첫날 50 Jobs를 다 만들고 남은 M3 16,000개로 둘째 날 16 Jobs
    assert supply['jobs'][('P2', days[0])] == 50 and supply['jobs'][('P2', days[1])] == 16


# ── 할인 ─────────────────────────────────────────────────────────────────────

def _discount_case(elasticity, floor=0):
    policy = {**POLICY, 'discount': {**POLICY['discount'], 'elasticity': elasticity, 'rate_step': 0.05}}
    window = date_range(date(2026, 11, 30), date(2026, 12, 4))
    demand = {'P1': {d: 1000 for d in window}, 'P2': {d: 1000 for d in window}}
    units = {(p, d): 0 for p in demand for d in window}
    floors = {(p, d): floor for p in demand for d in window}
    return window, demand, units, policy, floors


def _replay(rates, p, window, opening, elasticity):
    stock, closes = opening, []
    for d in window:
        stock -= min(stock, dsc.effective_demand(1000, rates[(p, d)], elasticity))
        closes.append(stock)
    return closes


def test_zero_elasticity_means_no_discount():
    window, demand, units, policy, floors = _discount_case(0.0)
    rates = dsc.optimize(window, {'P1': 8000, 'P2': 8000}, units, demand, RULES, policy, {'P1': 0, 'P2': 0}, floors)
    assert set(rates.values()) == {0.0}


def test_discount_only_clears_surplus_above_floor():
    window, demand, units, policy, floors = _discount_case(1.0, floor=5000)
    rates = dsc.optimize(window, {'P1': 12000, 'P2': 12000}, units, demand, RULES, policy, {'P1': 0, 'P2': 0}, floors)
    for p in ('P1', 'P2'):
        assert min(_replay(rates, p, window, 12000, 1.0)) >= 5000


def test_endgame_mode_meets_terminal_target():
    window, demand, units, policy, floors = _discount_case(1.0)
    rates = dsc.optimize(window, {'P1': 8000, 'P2': 8000}, units, demand, RULES, policy,
                         {'P1': 0, 'P2': 0}, floors, {'P1': 1000, 'P2': 1000})
    for p in ('P1', 'P2'):
        assert _replay(rates, p, window, 8000, 1.0)[-1] <= 1000


def test_unreachable_endgame_target_is_an_error():
    window, demand, units, policy, floors = _discount_case(1.0)
    with pytest.raises(ValueError, match='달성할 수 없습니다'):
        dsc.optimize(window, {'P1': 50_000, 'P2': 50_000}, units, demand, RULES, policy,
                     {'P1': 0, 'P2': 0}, floors, {'P1': 0, 'P2': 0})


# ── 시뮬레이터 ───────────────────────────────────────────────────────────────

def test_simulator_partial_production_on_material_shortage():
    d = date(2026, 11, 23)                           # 게임 규칙: 자재가 닿는 Job 수만 생산 (M3 2,500개 → 2 Jobs)
    rows = simulate([d], {'P1': 0, 'P2': 0, 'M1': 0, 'M2': 10**7, 'M3': 2_500}, [],
                    {('P2', d): {'jobs': 5, 'makespan': 100}}, {'P1': {d: 0}, 'P2': {d: 0}}, {}, RULES, 1.0)
    assert rows[0]['P2_jobs'] == 2 and rows[0]['M3_close'] == 500 and rows[0]['P2_close'] == 2000


def test_shared_m2_shortage_splits_equally():
    stock = {'M1': 10**7, 'M2': 300_000, 'M3': 10**7}            # 2 Jobs당 M2 4,000 → 300,000이면 각 75 Jobs
    assert feasible_jobs({'P1': 200, 'P2': 200}, stock, RULES) == {'P1': 75, 'P2': 75}
    assert feasible_jobs({'P1': 200, 'P2': 30}, stock, RULES) == {'P1': 120, 'P2': 30}   # 남는 몫은 다른 쪽
    odd = {'M1': 10**7, 'M2': 6_001, 'M3': 10**7}   # 3,000·3,000으로 나누고 1은 버림 → 각 1 Job (2,000), 6,001 전부면 3 Jobs 가능
    assert feasible_jobs({'P1': 5, 'P2': 5}, odd, RULES) == {'P1': 1, 'P2': 1}
    assert feasible_jobs({'P1': 100, 'P2': 50}, stock, RULES) == {'P1': 100, 'P2': 50}   # 모자라지 않으면 그대로


def test_simulator_costs_follow_game_rules():
    d = date(2026, 11, 23)
    rows = simulate([d], {'P1': 0, 'P2': 0, 'M1': 0, 'M2': 10**7, 'M3': 10**6},
                    [{'material': 'M1', 'mode': 'normal', 'quantity': 100, 'arrival': d}],
                    {('P2', d): {'jobs': 2, 'makespan': 7100}}, {'P1': {d: 0}, 'P2': {d: 2500}}, {}, RULES, 1.0)
    r = rows[0]
    assert r['P2_sales'] == 2000 and r['P2_lost'] == 500 and r['stockout'] == 500 * 250
    assert r['revenue'] == 2000 * 350 and r['purchase'] == 100 * 30 and r['ordering'] == 1_000_000
    assert r['labor'] == 71 * 100_000 and r['ext'] == 1 * 100_000 and r['setup'] == 4_000_000

