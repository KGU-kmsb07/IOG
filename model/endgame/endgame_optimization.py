"""[모듈 5: Endgame 2-Way 청산 & Makespan 노무비 감사] 잔존가치 v=0 기반 Option A(이익 극대화) vs Option B(기말 재고 0 소진) 비교 모듈."""

from copy import deepcopy
from datetime import date, timedelta
import math
from time import perf_counter
from model.inventory import mrp, safety_stock
from model.ordering import normal_emergency
from model.production import lot_sizing
from model.production.makespan import WEEKDAYS
from result.profit import COST_KEYS, MATERIALS, PRODUCTS
from result.simulation import decision_signature, simulate
from settings.time import date_range


def makespan_labor_breakdown(production: list, rules: dict) -> dict:
    """Makespan 70시간(= 게임 7,000 Time Units) 기준 정규/잔업 노무비 수식 대입 내역을 산출한다."""
    cap_units = int(rules.get('regular_capacity', 7000))  # 7,000 Time Units = 70시간
    cap_hours = cap_units // 100                         # 70시간
    reg_rate = int(rules.get('labor_per_100', 100_000))  # 시간당 10만원
    ot_rate = int(reg_rate * rules.get('overtime_multiplier', 2))  # 잔업 시간당 20만원

    rows = []
    total_regular_hours = 0
    total_overtime_hours = 0
    total_labor_cost = 0
    total_setup_cost = 0

    for item in sorted(production or [], key=lambda r: (r['date'], r['product'])):
        if not item.get('jobs', 0):
            continue
        cmax = int(item.get('makespan', 0))
        hours = cmax // 100
        reg_h = min(hours, cap_hours)
        ot_h = max(0, hours - cap_hours)
        labor_cost = reg_h * reg_rate + ot_h * ot_rate
        setup_cost = int(rules['setup'][item['product']])

        total_regular_hours += reg_h
        total_overtime_hours += ot_h
        total_labor_cost += labor_cost
        total_setup_cost += setup_cost

        rows.append({
            'date': item['date'],
            'product': item['product'],
            'jobs': item['jobs'],
            'makespan_units': cmax,
            'hours_H': hours,
            'regular_hours': reg_h,
            'overtime_hours': ot_h,
            'labor_cost': labor_cost,
            'setup_cost': setup_cost,
            'substitution': (
                f"min({hours}, {cap_hours})×10만 + max(0, {hours}-{cap_hours})×20만 "
                f"= {reg_h}h×10만 + {ot_h}h×20만 = {labor_cost:,.0f}원"
            ),
        })

    return {
        'capacity_units': cap_units,
        'capacity_hours': cap_hours,
        'regular_rate': reg_rate,
        'overtime_rate': ot_rate,
        'formula': '노무비(Labor Cost) = min(H, 70)×100,000원 + max(0, H - 70)×200,000원  (단, H = ⌊Makespan / 100⌋ 시간)',
        'total_regular_hours': total_regular_hours,
        'total_overtime_hours': total_overtime_hours,
        'total_labor_cost': total_labor_cost,
        'total_setup_cost': total_setup_cost,
        'rows': rows,
    }


def build_two_way_liquidation_matrix(candidates: list) -> dict:
    """잔존가치 v=0에 따른 2가지 청산 옵션(Option A 이익 극대화 vs Option B 기말 전 재고 0 소진) 대조 매트릭스를 생성한다."""
    selectable = [c for c in candidates if c.get('selectable') and 'metrics' in c]
    if not selectable:
        return {'option_a': None, 'option_b': None, 'salvage_rule': '잔존가치 v = 0원 (기말 잔여 원자재·완제품 환급 없음)'}

    # Option A: 기대 순이익 극대화 (Profit Maximization)
    opt_a = max(selectable, key=lambda c: (c['metrics'].get('profit', -math.inf), c['id'] == 'keep'))

    # Option B: 기말 전 재고 0 소진 유도 (Zero-Inventory Exhaustion: 보유자재 소진·신규발주 억제 우선)
    def exhaustion_key(c):
        rem = c.get('remaining_inventory', {})
        fg_left = sum(rem.get(p, 0) for p in PRODUCTS)
        mat_left = sum(rem.get(m, 0) for m in MATERIALS)
        is_zero_policy = c['id'] in ('endgame_profit_max', 'no_new_orders', 'sell_inventory')
        return (not is_zero_policy, fg_left + mat_left, -c['metrics'].get('profit', -math.inf))

    opt_b = min(selectable, key=exhaustion_key)

    def summarize_option(code, title, desc, cand):
        rem = cand.get('remaining_inventory', {})
        metrics = cand.get('metrics', {})
        return {
            'option_code': code,
            'title': title,
            'strategy_id': cand['id'],
            'description': desc,
            'revenue': metrics.get('revenue', 0),
            'total_cost': metrics.get('total_cost', 0),
            'profit': metrics.get('profit', 0),
            'shortage_cost': metrics.get('shortage', 0),
            'holding_cost': metrics.get('fg_holding', 0) + metrics.get('material_holding', 0),
            'orders_count': len(cand.get('orders', [])),
            'production_jobs': sum(r.get('jobs', 0) for r in cand.get('production', [])),
            'ending_fg': {p: rem.get(p, 0) for p in PRODUCTS},
            'ending_materials': {m: rem.get(m, 0) for m in MATERIALS},
            'total_ending_units': sum(rem.values()),
        }

    return {
        'salvage_rule': '잔존가치 v = 0원 (게임 종료 시점 잔여 완제품·원자재 매각가치 0원)',
        'option_a': summarize_option(
            'Option A',
            'Option A (기대 순이익 극대화 · Profit Maximization)',
            '한계이익(P - Cv > 0)과 품절방지 이익이 기말 잔여자재 매몰비용보다 클 때 적극 조달·생산',
            opt_a,
        ),
        'option_b': summarize_option(
            'Option B',
            'Option B (기말 전 재고 0 소진 · Zero-Inventory Liquidation)',
            '신규 외부 자재발주를 전면 중단하고 보유 원자재·완제품을 종료일 전까지 최대한 0으로 소진',
            opt_b,
        ),
    }


def endgame_profit_max(state, demand, rules, calendar, tables, cutoff_date, cache=None, production_ids=None):
    """신규 발주 없이 보유 원자재만으로 종료일까지 한계이익이 높은 제품을 우선 생산해 재고를 소진한다."""
    last = date.fromisoformat(cutoff_date) if isinstance(cutoff_date, str) else cutoff_date
    dates = [d for d in sorted(demand['P1']) if state['date'] <= d <= str(last)]
    material = {m: state['inventory'][m] for m in MATERIALS}
    fg = {p: state['inventory'][p] for p in PRODUCTS}
    committed = {(row['date'], row['product']): row for row in state.get('production', [])}
    receipts = {m: {} for m in MATERIALS}
    for order in state.get('orders', []):
        usable = date.fromisoformat(order['arrival']) + timedelta(days=0 if rules['receipt_before_production'] else 1)
        receipts[order['material']][str(usable)] = receipts[order['material']].get(str(usable), 0) + order['quantity']
    plan = []
    for ds in dates:
        day = date.fromisoformat(ds)
        for m in MATERIALS:
            material[m] += receipts[m].get(ds, 0)
        priority = sorted(
            PRODUCTS,
            key=lambda p: -(rules['price'][p] - sum(rules['bom'][p][m] * rules['unit_cost'][m]['normal'] for m in MATERIALS)),
        )
        for p in priority:
            if (ds, p) in committed:
                qty = committed[(ds, p)]['jobs'] * rules['items_per_job']
                fg[p] += qty
                for m in MATERIALS:
                    material[m] -= qty * rules['bom'][p][m]
                continue
            if p == 'P1' and not calendar.is_session(day):
                continue
            remaining = sum(math.floor(demand[p][d]) for d in dates if d >= ds)
            future_committed = sum(
                row['jobs'] * rules['items_per_job']
                for row in state.get('production', [])
                if row['product'] == p and ds < row['date'] <= str(last)
            )
            need = min(max(0, math.floor(demand[p][ds]) - fg[p]), max(0, remaining - fg[p] - future_committed))
            jobs = min(
                [rules['max_jobs'], math.ceil(need / rules['items_per_job'])]
                + [max(0, material[m] // (rules['bom'][p][m] * rules['items_per_job'])) for m in MATERIALS if rules['bom'][p][m]]
            )
            if jobs:
                sequencer = production_ids[p].split(':')[1] if production_ids else 'neh'
                seq = lot_sizing.sequence_jobs(tables[p][WEEKDAYS[day.weekday()]], jobs, sequencer, cache, (p, day.weekday()))
                plan.append({'date': ds, 'product': p, 'jobs': jobs, 'sequencer': sequencer, **seq})
                qty = jobs * rules['items_per_job']
                fg[p] += qty
                for m in MATERIALS:
                    material[m] -= qty * rules['bom'][p][m]
        for p in PRODUCTS:
            fg[p] = max(0, fg[p] - math.floor(demand[p][ds]))
    return {'production': plan, 'orders': [], 'optimal': False, 'method': 'on-hand material seed; no new procurement'}


def recommended_id(candidates):
    eligible = [c for c in candidates if c.get('recommendable')]
    return max(eligible, key=lambda c: (c['metrics']['profit'], c['id'] == 'keep'))['id'] if eligible else None


def compare(state, demand, production, orders, rules, calendar, tables, endgame, *, discounts=None, replan=None, cache=None,
            search=False, max_seconds=30, maxiter=2, popsize=3, buffer=None,
            production_ids=None, procurement_method='milp', inventory_method='lfl'):
    started = perf_counter()
    state, demand, production, orders = deepcopy((state, demand, production, orders))
    last = date.fromisoformat(endgame) if isinstance(endgame, str) else endgame
    if not rules['end_inclusive']:
        last -= timedelta(days=1)
    if last < date.fromisoformat(state['date']):
        return [{'id': 'keep', 'status': 'insufficient_data', 'selectable': False, 'reason': '이미 종료된 게임'}]
    dates = list(map(str, date_range(date.fromisoformat(state['date']), last)))
    trimmed = {p: {d: v for d, v in demand[p].items() if state['date'] <= d <= str(last)} for p in PRODUCTS}
    if any(any(d not in trimmed[p] for d in dates) for p in PRODUCTS):
        return [{'id': 'keep', 'status': 'insufficient_data', 'selectable': False, 'reason': '종료일까지 모든 날짜의 예측이 필요합니다'}]
    cache = {} if cache is None else cache
    neutral = all(rules['salvage'][key] == 0 for key in rules['salvage'])
    terminal_verified = bool(rules.get('resolution_evidence', {}).get('terminal_settlement', '').strip())
    results = []
    simulations = {}

    def score(identifier, prod, purchase, method, solver=None):
        t0 = perf_counter()
        signature = decision_signature(prod, purchase, discounts)
        reused = signature in simulations
        if not reused:
            simulations[signature] = simulate(
                state, trimmed, prod, purchase, rules, calendar, end=last, discounts=discounts, tables=tables, terminal=True
            )
        sim = simulations[signature]
        safety = safety_stock.assess(sim['daily'], buffer or {})
        recovery, original_failure = None, None
        unusable = any(
            str(date.fromisoformat(o['arrival']) + timedelta(days=0 if rules['receipt_before_production'] else 1)) > str(last)
            for o in purchase
        )
        if search and identifier != 'keep' and tables is not None and (
            sim['status'] != 'feasible' or unusable or (solver and solver['status'] != 'feasible')
        ):
            original_failure = {'issues': sim['issues'] + ((solver or {}).get('issues', [])), 'diagnostic_profit': sim['totals']['profit']}
            recovery = lot_sizing.repair_plan(
                prod,
                state,
                trimmed,
                rules,
                calendar,
                tables,
                cache=cache,
                discounts=discounts,
                terminal=True,
                buffer=buffer,
                method=inventory_method,
                procurement_method=procurement_method,
                allow_urgent=procurement_method != 'normal_only',
                allow_new_orders=identifier not in ('no_new_orders', 'sell_inventory'),
            )
            if recovery['status'] == 'feasible':
                prod, purchase, sim, solver = recovery['production'], recovery['orders'], recovery['simulation'], recovery.get('solver')
                safety = safety_stock.assess(sim['daily'], buffer or {})
                method += '; existing-policy feasibility repair'
        late = [
            o for o in purchase
            if date.fromisoformat(o['arrival']) + timedelta(days=0 if rules['receipt_before_production'] else 1) > last
        ]
        mechanical = sim['status'] == 'feasible' and not late and (solver is None or solver['status'] == 'feasible')
        unavailable = bool((solver and solver['status'] == 'unavailable') or (recovery and recovery['status'] == 'unavailable'))
        row = {
            'id': identifier,
            'status': 'scenario_only' if mechanical else 'unavailable' if unavailable else 'infeasible',
            'selectable': mechanical,
            'production': deepcopy(prod),
            'orders': deepcopy(purchase),
            'demand': trimmed,
            'discounts': deepcopy(discounts or {}),
            'metrics': deepcopy(sim['totals']),
            'simulation': sim,
            'runtime_seconds': perf_counter() - t0,
            'terminal_date': str(last),
            'remaining_inventory': sim['closing_inventory'],
            'optimal': False,
            'global_optimal': False,
            'method': method,
            'solver': solver,
            'new_unusable_orders': late,
            'recommendable': False,
            'simulation_reused': reused,
            'labor_breakdown': makespan_labor_breakdown(prod, rules),
            'terminal_valuation': {
                'verified': terminal_verified,
                'neutral_default': neutral,
                'values': deepcopy(rules['salvage']),
                'basis': 'unverified neutral default, not documented free disposal' if not terminal_verified else rules['resolution_evidence']['terminal_settlement'],
            },
        }
        row['feasibility_status'] = 'repaired' if mechanical and recovery else 'feasible' if mechanical else 'unavailable' if unavailable else 'infeasible'
        if not mechanical:
            row['reason'] = str((solver or {}).get('issues', []) + sim['issues'] + ((recovery or {}).get('issues', [])))
        row['safety_deficits'] = safety['deficits']
        row['safety_assessment'] = safety
        if recovery:
            row.update(repair=recovery, original_failure=original_failure)
        if solver:
            row['procurement_optimal'] = solver.get('optimal', False)
            row['optimality_scope'] = 'ordering conditional on fixed production/net inputs only'
        else:
            row['optimality_scope'] = 'evaluated alternative; no joint global certificate'
        results.append(row)
        return row

    keep = score('keep', production, orders, 'preserved selected baseline')
    score('no_new_orders', production, [], 'cancel uncommitted new orders; committed orders unchanged')
    score('sell_inventory', [], [], 'no new production or orders; committed records unchanged')
    if tables is not None:
        seed = endgame_profit_max(state, trimmed, rules, calendar, tables, last, cache, production_ids)
        score('endgame_profit_max', seed['production'], seed['orders'], seed['method'])
    if replan is not None:
        try:
            plan = replan(deepcopy(trimmed))
            score('terminal_replan', plan['production'], plan['orders'], 'existing selected-policy replanning')
        except Exception as exc:
            results.append({'id': 'terminal_replan', 'status': 'failed', 'selectable': False, 'recommendable': False, 'optimal': False, 'reason': str(exc)})
    search_meta = {'enabled': search, 'executed': False, 'global_optimal': False, 'time_limit_reached': False, 'candidate_pairs': 0}
    if search and tables is not None:
        deadline = perf_counter() + max_seconds
        evaluated, plans, procurement_cache = {}, {}, {}
        all_ids = [f'{policy}:{seq}' for policy in lot_sizing.LOT_POLICIES for seq in lot_sizing.SEQUENCERS]
        ids = {
            p: ([f"{policy}:{production_ids[p].split(':')[1]}" for policy in lot_sizing.LOT_POLICIES] if production_ids else all_ids)
            for p in PRODUCTS
        }

        def procure(identifier, prod, method):
            req = mrp.requirements(prod, state, list(map(date.fromisoformat, dates)), rules, buffer)
            receipts = mrp.receipt_lots(req, state, rules, inventory_method)
            key = tuple((m, tuple((r['date'], r['quantity']) for r in receipts[m])) for m in MATERIALS)
            reused = key in procurement_cache
            if not reused:
                solver = normal_emergency.execute(
                    procurement_method, receipts, state, rules, last, time_limit=max(0.01, min(0.25, deadline - perf_counter()))
                )
                procurement_cache[key] = deepcopy(solver)
            solver = deepcopy(procurement_cache[key])
            solver['reused_identical_net'] = reused
            return score(identifier, prod, solver['orders'], method, solver)

        procure(
            'milp.procurement' if procurement_method == 'milp' else 'ordering.' + procurement_method,
            production,
            '선택한 생산계획·재고·발주 알고리즘으로 재계산',
        )

        def evaluate(values):
            pair = tuple(int(round(v)) for v in values)
            if pair in evaluated:
                return evaluated[pair]
            if perf_counter() > deadline:
                search_meta['time_limit_reached'] = True
                return None
            prod = []
            try:
                for p, index in zip(PRODUCTS, pair):
                    key = (p, index)
                    if key not in plans:
                        policy, seq = ids[p][index].split(':')
                        plans[key] = lot_sizing.make_plan(trimmed[p], state, p, rules, calendar, tables, policy, seq, cache=cache)[0]
                    prod += plans[key]
                row = procure('policy.' + '.'.join(map(str, pair)), prod, 'existing lot/sequencing policies + native ordering solver')
                row['policy_ids'] = {p: ids[p][i] for p, i in zip(PRODUCTS, pair)}
            except Exception as exc:
                row = {'id': 'policy.' + '.'.join(map(str, pair)), 'status': 'failed', 'selectable': False, 'recommendable': False, 'optimal': False, 'reason': str(exc)}
                results.append(row)
            evaluated[pair] = row
            return row

        for index in range(min(map(len, ids.values()))):
            if evaluate((index, index)) is None:
                break

        def objective(values):
            row = evaluate(values)
            return -row['metrics']['profit'] if row and row.get('selectable') else 1e30

        try:
            from scipy.optimize import differential_evolution

            if perf_counter() > deadline:
                raise TimeoutError('탐색 시간 제한 도달; 새 Solver 탐색 미실행')
            solved = differential_evolution(
                objective,
                [(0, len(ids[p]) - 1) for p in PRODUCTS],
                integrality=[True, True],
                rng=42,
                maxiter=maxiter,
                popsize=popsize,
                polish=False,
                callback=lambda x, convergence: perf_counter() > deadline,
            )
            search_meta.update(
                executed=True,
                method='기존 SciPy DE 생산 로트 조합 탐색 / 선택 발주 방식: ' + procurement_method,
                nfev=int(solved.nfev),
                message=str(solved.message),
            )
        except (ImportError, TimeoutError) as exc:
            search_meta['reason'] = str(exc)
        search_meta.update(
            candidate_pairs=len(evaluated),
            production_policy_count=max(map(len, ids.values())),
            unique_procurement_inputs=len(procurement_cache),
            full_pair_space=len(ids['P1']) * len(ids['P2']),
            time_limit_reached=search_meta['time_limit_reached'] or perf_counter() > deadline,
            max_seconds=max_seconds,
            policy_ids=ids,
        )
    base = keep['metrics']
    for row in results:
        if 'metrics' not in row:
            continue
        delta = row['metrics']['profit'] - base['profit']
        row['metrics']['profit_delta_vs_keep'] = delta
        row['cost_delta'] = {key: row['metrics'][key] - base[key] for key in COST_KEYS}
        row['revenue_delta'] = row['metrics']['revenue'] - base['revenue']
        row['terminal_inventory_equal_baseline'] = row['remaining_inventory'] == keep['remaining_inventory']
        valuation_comparable = terminal_verified or row['terminal_inventory_equal_baseline']
        row['recommendable'] = row['selectable'] and valuation_comparable and (row['id'] == 'keep' or delta > 0 or (not keep['selectable'] and delta == 0))
        row['loss_risk'] = delta < 0 or not valuation_comparable
        row['search'] = search_meta
    if search:
        from prove.prove_robustness import assess

        stress_base = assess(state, trimmed, production, orders, rules, calendar, tables, discounts=discounts, terminal=True)
        lookup = {r['scenario']: r for r in stress_base['scenarios']}
        shortlist = sorted(
            [row for row in results if row.get('recommendable') and row['id'] != 'keep'],
            key=lambda row: row['metrics']['profit'],
            reverse=True,
        )[:3]
        procurement = next((row for row in results if row['id'] == 'milp.procurement' and row.get('recommendable')), None)
        if procurement and procurement not in shortlist:
            shortlist.append(procurement)
        for row in results:
            if row['id'] != 'keep':
                row['recommendable'] = False
        for row in shortlist:
            stress = assess(state, trimmed, row['production'], row['orders'], rules, calendar, tables, discounts=discounts, terminal=True)
            pairs = [
                {
                    'scenario': r['scenario'],
                    'delta_profit': r['profit'] - lookup[r['scenario']]['profit'],
                    'feasible': r['status'] == 'feasible' and lookup[r['scenario']]['status'] == 'feasible',
                }
                for r in stress['scenarios']
                if r['scenario'] in ('base', 'demand_minus_10pct', 'demand_plus_10pct')
            ]
            row['demand_stress_comparison'] = pairs
            row['recommendable'] = all(r['feasible'] and r['delta_profit'] > 0 for r in pairs)
            row['loss_risk'] = not row['recommendable']
        search_meta['recommendation_scope'] = 'nominal top three plus fixed-production procurement; paired existing demand stress scenarios, not probabilities'
    selected = recommended_id(results)
    two_way_matrix = build_two_way_liquidation_matrix(results)
    seen = {}
    for row in results:
        row['recommended'] = row['id'] == selected
        row['two_way_liquidation'] = two_way_matrix
        if row.get('selectable'):
            signature = decision_signature(row['production'], row['orders'], row['discounts'])
            if signature in seen:
                row['identical_plan_as'] = seen[signature]
            else:
                seen[signature] = row['id']
    search_meta['unique_simulations'] = len(simulations)
    keep['comparison_runtime_seconds'] = perf_counter() - started
    return results
