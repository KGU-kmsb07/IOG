import itertools
import random
from datetime import date, timedelta
from pathlib import Path

import pytest

import discount as dsc
import safety_stock as ssm
from load import actual_flow, load_status, parse_status
from ordering import optimize_orders
from rules import load_policy, load_rules, production_cost
from scheduling import _best_insertion, iterated_greedy, load_tables, makespan, neh
from settings.time import MarketCalendar, date_range
from simulate import reconcile_ledger, simulate

ROOT = Path(__file__).resolve().parents[1]
RULES = load_rules(ROOT / "userinput/professor's files/IOG_program_setting.txt")
POLICY = load_policy(ROOT / 'settings/policy.json')
STATE = load_status(ROOT / 'userinput/IOG_gamedata/status_raw.txt')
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
    seq2, c_ig, _ = iterated_greedy(P, seq, 4, 0.4, 1.0, random.Random(1))
    assert c_ig <= c_neh
    assert sorted(seq2) == list(range(40)) and makespan(P, seq2) == c_ig


def test_ig_finds_optimum_on_small_instance():
    P = TABLES['P1'][0]
    jobs = list(range(6))
    best = min(_slow_makespan(P, list(p)) for p in itertools.permutations(jobs))
    seq, _ = neh(P, jobs)
    _, c, _ = iterated_greedy(P, seq, 4, 0.4, 1.0, random.Random(1))
    assert c == best


# ── 안전재고·생산량 ──────────────────────────────────────────────────────────

def test_newsvendor_safety_stock():
    assert ssm.critical_ratio(RULES) == pytest.approx(250 / 280)
    assert ssm.z_star(RULES) == pytest.approx(1.2419, abs=1e-3)
    ss = ssm.fg_safety_stock(5000, RULES)
    assert ss % 1000 == 0 and ss == 9000            # ceil(1.2419·5000·√2 / 1000)·1000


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


# ── 발주 MILP ────────────────────────────────────────────────────────────────

def test_order_milp_covers_requirement_and_safety_stock():
    days = date_range(date(2026, 11, 20), date(2026, 12, 4))
    jobs = {(p, d): (100 if p == 'P1' else 50) for p in ('P1', 'P2') for d in days}
    targets = {m: {d: 10_000 for d in days} for m in ('M1', 'M2', 'M3')}
    opening = {'M1': 2_000_000, 'M2': 4_000_000, 'M3': 1_000_000}
    orders, cuts, _ = optimize_orders(days, jobs, opening, [], targets, RULES)
    assert not cuts
    stock = dict(opening)
    for i, d in enumerate(days):
        for o in orders:
            if o['arrival'] == d:
                stock[o['material']] += o['quantity']
        for m in stock:
            stock[m] -= sum(RULES['bom'][p][m] * 1000 * jobs[(p, d)] for p in ('P1', 'P2'))
            assert stock[m] >= 0
            if i >= min(RULES['lead'][m].values()):
                assert stock[m] >= 10_000


def test_order_milp_cuts_only_when_material_cannot_arrive():
    days = date_range(date(2026, 11, 20), date(2026, 11, 30))
    jobs = {(p, d): (0 if p == 'P1' else 50) for p in ('P1', 'P2') for d in days}
    targets = {m: {d: 0 for d in days} for m in ('M1', 'M2', 'M3')}
    orders, cuts, _ = optimize_orders(days, jobs, {'M1': 0, 'M2': 10_000_000, 'M3': 60_000}, [], targets, RULES)
    # M3 일반 리드타임 5일: 6만 개로 첫날 50 Jobs, 둘째 날 10 Jobs → 그 뒤 4일은 생산 불가
    assert sum(cuts.values()) == 40 + 50 * 3 and all(d < days[5] for _, d in cuts)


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

def test_simulator_stops_on_material_shortage():
    d = date(2026, 11, 23)
    with pytest.raises(RuntimeError, match='M3'):
        simulate([d], {'P1': 0, 'P2': 0, 'M1': 0, 'M2': 10**7, 'M3': 0}, [],
                 {('P2', d): {'jobs': 1, 'makespan': 100}}, {'P1': {d: 0}, 'P2': {d: 0}}, {}, RULES, 1.0)


def test_simulator_costs_follow_game_rules():
    d = date(2026, 11, 23)
    rows = simulate([d], {'P1': 0, 'P2': 0, 'M1': 0, 'M2': 10**7, 'M3': 10**6},
                    [{'material': 'M1', 'mode': 'normal', 'quantity': 100, 'arrival': d}],
                    {('P2', d): {'jobs': 2, 'makespan': 7100}}, {'P1': {d: 0}, 'P2': {d: 2500}}, {}, RULES, 1.0)
    r = rows[0]
    assert r['P2_sales'] == 2000 and r['P2_lost'] == 500 and r['stockout'] == 500 * 250
    assert r['revenue'] == 2000 * 350 and r['purchase'] == 100 * 30 and r['ordering'] == 1_000_000
    assert r['labor'] == 71 * 100_000 and r['ext'] == 1 * 100_000 and r['setup'] == 4_000_000
