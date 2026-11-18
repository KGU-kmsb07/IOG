"""생산 로트 정책(daily/cycle3/weekly/dynamic) 및 4대 핵심 스케줄링 알고리즘(SPT, NEH, Local Search, Metaheuristic)."""

from datetime import date, timedelta
import math
from time import perf_counter
from model.production import dispatching, local_search, metaheuristics, neh, spt
from model.production.makespan import WEEKDAYS, makespan
from result.profit import MATERIALS, production_cost

# 핵심 4대 작업순서 알고리즘 (SPT, NEH, Local Search, Metaheuristic)
SEQUENCERS = ('spt.total', 'neh', 'local_search', 'annealing')
ALL_SEQUENCERS = ('spt', 'spt.total', 'spt.machine1', 'neh', 'local_search', 'metaheuristic', 'annealing', 'ga', 'ils', 'fcfs', 'lpt')
LOT_POLICIES = ('daily', 'cycle3', 'weekly', 'dynamic')


def sequence_jobs(table, jobs, strategy, cache=None, cache_key=None):
    """선택된 스케줄링 규칙(SPT, NEH, Local Search, Metaheuristic)으로 Job 작업순서와 Makespan을 산출한다."""
    normalized = {'spt': 'spt.total', 'metaheuristic': 'annealing'}.get(strategy, strategy)
    key = (cache_key, jobs, normalized)
    if cache is not None and key in cache:
        return cache[key]
    ids = list(range(1, jobs + 1))
    if normalized in ('fcfs', 'lpt'):
        order = dispatching.sequence(table, ids, normalized)
    elif normalized == 'spt.machine1':
        order = spt.sequence(table, ids, machine=0)
    elif normalized == 'spt.total':
        order = spt.sequence(table, ids)
    elif normalized == 'neh':
        order = neh.sequence(table, ids)
    elif normalized in ('local_search', 'annealing', 'ga', 'ils'):
        initial = sequence_jobs(table, jobs, 'neh', cache, cache_key)['sequence']
        _n = len(ids)
        if normalized == 'local_search':
            order = local_search.improve(table, initial, budget=80 if _n >= 100 else 32)['sequence']
        elif normalized == 'annealing':
            order = metaheuristics.anneal(table, initial, budget=200 if _n >= 100 else 64)['sequence']
        elif normalized == 'ga':
            order = metaheuristics.genetic_algorithm(table, initial, budget=64)['sequence']
        else:
            order = metaheuristics.iterated_local_search(table, initial, budget=64)['sequence']
    else:
        raise ValueError(f'미등록 생산순서 전략: {strategy}')
    result = {'sequence': order, 'makespan': makespan(table, order, validate=False)}
    if cache is not None:
        cache[key] = result
    return result


def make_plan(demand, state, product, rules, calendar, tables, policy='daily', sequencer='neh', *, cache=None, buffer=0):
    if policy not in LOT_POLICIES:
        raise ValueError('미등록 생산 로트 전략')
    dates = sorted(demand)
    stock = state['inventory'][product]
    result, costs, missed = [], 0, 0
    committed = {r['date']: r for r in state.get('production', []) if r['product'] == product}
    setup_cost = rules['setup'][product]
    fg_holding = rules.get('fg_holding', 30)

    for i, ds in enumerate(dates):
        day = date.fromisoformat(ds)
        allowed = product == 'P2' or calendar.is_session(day)
        if ds in committed:
            stock += committed[ds]['jobs'] * rules['items_per_job']
        elif allowed:
            if policy == 'dynamic':
                best_k = 1
                cum_holding = 0
                for k in range(2, min(8, len(dates) - i + 1)):
                    future_demand = math.floor(demand[dates[i + k - 1]])
                    days_held = (date.fromisoformat(dates[i + k - 1]) - day).days
                    add_holding = future_demand * days_held * fg_holding
                    if cum_holding + add_holding < setup_cost:
                        tot_qty = sum(math.floor(demand[dates[i + step]]) for step in range(k))
                        if math.ceil(tot_qty / rules['items_per_job']) <= rules['max_jobs']:
                            cum_holding += add_holding
                            best_k = k
                    else:
                        break
                period = best_k
            else:
                period = {'daily': 1, 'cycle3': 3, 'weekly': 7}[policy]

            target = sum(math.floor(demand[d]) for d in dates[i:i + period]) + buffer
            if stock < math.floor(demand[ds]) + buffer:
                jobs = min(rules['max_jobs'], math.ceil(max(0, target - stock) / rules['items_per_job']))
                # Makespan 7,000 경계 인식: 잔업비가 다음날 셋업비를 초과하면 Jobs 감량
                # 단, 감량 후에도 당일 수요(+buffer)를 충족할 수 있는 경우에만 적용
                if jobs > 1:
                    _reg_cap = rules.get('regular_capacity', 7000)
                    _labor_cost = rules.get('labor_per_100', 100000)
                    _seq_check = sequence_jobs(
                        tables[product][WEEKDAYS[day.weekday()]],
                        jobs, sequencer, cache, (product, day.weekday()),
                    )
                    if _seq_check['makespan'] > _reg_cap:
                        _overtime_add = ((_seq_check['makespan'] - _reg_cap) // 100) * _labor_cost
                        if _overtime_add > setup_cost:
                            lo, hi = 1, jobs - 1
                            while lo < hi:
                                mid = (lo + hi + 1) // 2
                                _ms_mid = sequence_jobs(
                                    tables[product][WEEKDAYS[day.weekday()]],
                                    mid, sequencer, cache, (product, day.weekday()),
                                )['makespan']
                                if _ms_mid <= _reg_cap:
                                    lo = mid
                                else:
                                    hi = mid - 1
                            # 감량 후 당일 수요+buffer 미충족 시 감량 취소
                            _min_jobs = math.ceil(max(0, math.floor(demand[ds]) + buffer - stock) / rules['items_per_job'])
                            if lo >= _min_jobs:
                                jobs = lo
                if jobs:
                    seq = sequence_jobs(
                        tables[product][WEEKDAYS[day.weekday()]],
                        jobs,
                        sequencer,
                        cache,
                        (product, day.weekday()),
                    )
                    row = {'date': ds, 'product': product, 'jobs': jobs, 'sequencer': sequencer, 'lot_policy': policy, **seq}
                    result.append(row)
                    stock += jobs * rules['items_per_job']
                    costs += sum(production_cost(product, seq['makespan'], rules).values())
        need = math.floor(demand[ds])
        shortage = max(0, need - stock)
        stock = max(0, stock - need)
        costs += stock * rules['fg_holding'] + shortage * rules['shortage_unit']
        missed += shortage
    return result, {
        'production_fg_shortage_cost': costs,
        'lost_sales_without_material_constraints': missed,
        'ending_fg': stock,
        'jobs': sum(r['jobs'] for r in result),
        'makespan_sum': sum(r['makespan'] for r in result),
        'scope': 'stage score excludes procurement; full feasibility/profit checked downstream',
    }


def compare(demand, state, product, rules, calendar, tables, cache=None, *,
            demand_all=None, companion_production=None, inventory_method='lfl',
            buffer=None, procurement_method='mixed', release_at_end=False, fg_buffer=0):
    """4대 생산 순서 알고리즘(SPT, NEH, Local Search, Metaheuristic)과 로트 정책을 비교 평가한다."""
    cache = {} if cache is None else cache
    result = []
    for policy in LOT_POLICIES:
        for strategy in SEQUENCERS:
            start = perf_counter()
            try:
                plan, metrics = make_plan(demand, state, product, rules, calendar, tables, policy, strategy, cache=cache, buffer=fg_buffer)
                candidate = {
                    'id': f'{policy}:{strategy}',
                    'target': product,
                    'status': 'available',
                    'selectable': True,
                    'production': plan,
                    'requested_production': plan,
                    'sequencer': strategy,
                    'lot_policy': policy,
                    'metrics': metrics,
                }
                if demand_all is not None:
                    from model.inventory import mrp
                    from model.ordering import normal_emergency
                    from result.simulation import production_changes, simulate

                    dates = [date.fromisoformat(d) for d in sorted(demand_all['P1'])]
                    joint = list(companion_production or []) + plan
                    req = mrp.requirements(joint, state, dates, rules, buffer, release_at_end=release_at_end)
                    purchase = normal_emergency.execute(
                        procurement_method,
                        mrp.receipt_lots(req, state, rules, inventory_method),
                        state,
                        rules,
                        max(demand_all['P1']),
                    )
                    sim = simulate(state, demand_all, joint, purchase['orders'], rules, calendar, tables=tables)
                    feasible = purchase['status'] == 'feasible' and sim['status'] == 'feasible'
                    unavailable = purchase['status'] == 'unavailable'
                    if not feasible:
                        candidate['original_failure'] = {'issues': purchase.get('issues', []) + sim['issues']}
                        repaired = repair_plan(
                            joint,
                            state,
                            demand_all,
                            rules,
                            calendar,
                            tables,
                            cache=cache,
                            method=inventory_method,
                            buffer=buffer,
                            procurement_method=procurement_method,
                            allow_urgent=procurement_method != 'normal_only',
                            release_at_end=release_at_end,
                        )
                        candidate['repair'] = repaired
                        unavailable = repaired['status'] == 'unavailable'
                        if repaired['status'] == 'feasible':
                            joint, purchase, sim = repaired['production'], repaired['solver'], repaired['simulation']
                            feasible = True
                    candidate.update(
                        joint_production=joint,
                        production=[r for r in joint if r['product'] == product],
                        comparison_simulation=sim,
                        comparison_feasible=feasible,
                        comparison_order_plan=purchase,
                        plan_changes=production_changes(list(companion_production or []) + plan, joint),
                        selectable=feasible,
                        status='available' if feasible else 'unavailable' if unavailable else 'infeasible',
                        reason=None if feasible else str(purchase.get('issues', []) + sim['issues']),
                        comparison_basis=f'동일 상태·수요·상대 제품 계획 / 선택 재고 {inventory_method} / 선택 발주 {procurement_method}',
                        stage_metrics=metrics,
                        metrics=dict(sim['totals']),
                    )
                    candidate['metrics']['makespan_sum'] = sum(r['makespan'] for r in candidate['production'])
                    candidate['metrics']['overtime_units'] = sum(
                        max(0, r['makespan'] // 100 - rules['regular_capacity'] // 100) for r in candidate['production']
                    )
                candidate['runtime_seconds'] = perf_counter() - start
                result.append(candidate)
            except Exception as exc:
                result.append({
                    'id': f'{policy}:{strategy}',
                    'target': product,
                    'status': 'failed',
                    'selectable': False,
                    'reason': str(exc),
                    'runtime_seconds': perf_counter() - start,
                })
    return result


def supply_replan(production, state, rules, calendar, tables, end, *, cache=None, buffer=None,
                  demand=None, priority=('P1', 'P2'), allow_urgent=True, allow_new_orders=True,
                  reserve_safety=False):
    """자재 수급 제약 하에서 부족 자재를 당일 발주하고 생산 일정을 순연 재조정한다."""
    start = date.fromisoformat(state['date'])
    end = date.fromisoformat(end) if isinstance(end, str) else end
    total = {m: (buffer or {}).get(m, 0) for m in MATERIALS}
    for row in [*state.get('production', []), *production]:
        for m in MATERIALS:
            total[m] += row['jobs'] * rules['items_per_job'] * rules['bom'][row['product']][m]
    orders, stock = [], {m: state['inventory'][m] for m in MATERIALS}
    if any(r.get('sequencer') not in ALL_SEQUENCERS for r in production):
        raise ValueError('생산 재계획의 선택 알고리즘 정보 누락; NEH로 대체하지 않습니다.')
    sequencers = {p: next((r['sequencer'] for r in production if r['product'] == p), None) for p in ('P1', 'P2')}
    for m in MATERIALS:
        committed = sum(o['quantity'] for o in state.get('orders', []) if o['material'] == m and o['arrival'] <= str(end))
        qty = max(0, total[m] - stock[m] - committed)
        if qty and allow_new_orders:
            modes = [k for k in rules['lead'][m] if allow_urgent or k != 'urgent']
            mode = min(modes, key=lambda k: (rules['lead'][m][k], rules['unit_cost'][m][k]))
            orders.append({
                'id': 'repair-' + m,
                'material': m,
                'mode': mode,
                'quantity': qty,
                'date': str(start),
                'arrival': str(start + timedelta(days=rules['lead'][m][mode])),
            })
    pending, output, issues = {'P1': 0, 'P2': 0}, [], []
    fg = {p: state['inventory'][p] for p in ('P1', 'P2')}
    reserve = (buffer or {}) if reserve_safety else {}
    receipts_by_day, committed_by_day, requested_by_day = {}, {}, {}
    committed_dates = set()
    for order in [*state.get('orders', []), *orders]:
        usable = date.fromisoformat(order['arrival']) + timedelta(days=0 if rules['receipt_before_production'] else 1)
        receipts_by_day.setdefault(str(usable), []).append(order)
    for row in state.get('production', []):
        committed_by_day.setdefault(row['date'], []).append(row)
        committed_dates.add((row['date'], row['product']))
    for row in production:
        requested_by_day.setdefault(row['date'], []).append(row)
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        ds = str(day)
        for order in receipts_by_day.get(ds, []):
            stock[order['material']] += order['quantity']
        for row in committed_by_day.get(ds, []):
            for m in MATERIALS:
                stock[m] -= row['jobs'] * rules['items_per_job'] * rules['bom'][row['product']][m]
            fg[row['product']] += row['jobs'] * rules['items_per_job']
        for row in requested_by_day.get(ds, []):
            pending[row['product']] += row['jobs']
        if demand and not rules['production_before_sales']:
            for p in fg:
                fg[p] = max(0, fg[p] - math.floor(demand[p].get(ds, 0)))
        for p in priority:
            if (p == 'P1' and not calendar.is_session(day)) or (ds, p) in committed_dates:
                continue
            allowed = min(
                [pending[p], rules['max_jobs']]
                + [
                    max(0, (stock[m] - (reserve or {}).get(m, 0)) // (rules['bom'][p][m] * rules['items_per_job']))
                    for m in MATERIALS
                    if rules['bom'][p][m]
                ]
            )
            if demand:
                remaining = sum(math.floor(v) for d, v in demand[p].items() if ds <= d <= str(end))
                committed_fg = sum(
                    r['jobs'] * rules['items_per_job']
                    for r in state.get('production', [])
                    if r['product'] == p and ds < r['date'] <= str(end)
                )
                allowed = min(
                    allowed,
                    math.ceil(max(0, remaining - fg[p] - committed_fg) / rules['items_per_job']),
                    max(0, (rules['max_stock'] - fg[p]) // rules['items_per_job']),
                )
            if allowed:
                seq = sequence_jobs(tables[p][WEEKDAYS[day.weekday()]], allowed, sequencers[p], cache, (p, day.weekday()))
                output.append({
                    'date': ds,
                    'product': p,
                    'jobs': allowed,
                    'sequencer': sequencers[p],
                    'material_adjusted': True,
                    **seq,
                })
                for m in MATERIALS:
                    stock[m] -= allowed * rules['items_per_job'] * rules['bom'][p][m]
                pending[p] -= allowed
                fg[p] += allowed * rules['items_per_job']
        if demand and rules['production_before_sales']:
            for p in fg:
                fg[p] = max(0, fg[p] - math.floor(demand[p].get(ds, 0)))
    if any(pending.values()):
        issues.append({'code': 'jobs_not_produced_before_end', 'jobs': pending})
    return {
        'production': output,
        'orders': orders,
        'changes': 'material-constrained delay/resequence using the recorded product priority',
        'issues': issues,
        'optimal': False,
        'priority': list(priority),
        'reserve_safety': reserve_safety,
    }


def repair_plan(production, state, demand, rules, calendar, tables, *, buffer=None, method='lfl',
                allow_urgent=True, allow_new_orders=True, cache=None, discounts=None, terminal=False,
                procurement_method='mixed', release_at_end=False):
    """제약 위반 생산계획을 자재 피드백과 로트사이징/발주 솔버로 재계획한다."""
    from copy import deepcopy
    import hashlib
    import json
    from model.inventory import mrp, safety_stock
    from model.ordering import normal_emergency
    from result.simulation import simulate

    cache = {} if cache is None else cache
    buffer = buffer or {m: 0 for m in MATERIALS}
    key = (
        'repair',
        hashlib.sha256(
            json.dumps(
                [production, state, demand, rules, buffer, method, allow_urgent, allow_new_orders, discounts, terminal, procurement_method, release_at_end],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest(),
    )
    if key in cache:
        return deepcopy(cache[key])
    missing = [r for r in state.get('production', []) if 'sequence' not in r]
    missing_algorithm = [r for r in production if r.get('sequencer') not in ALL_SEQUENCERS]
    if tables is None or missing or missing_algorithm:
        return {
            'status': 'unavailable',
            'production': production,
            'orders': [],
            'issues': [{'code': 'missing_locked_sequence_tables_or_selected_algorithm'}],
            'optimal': False,
        }
    end = max(demand['P1'])
    dates = [date.fromisoformat(d) for d in sorted(demand['P1'])]
    restricted = deepcopy(rules)
    if not allow_urgent:
        for field in ('lead', 'unit_cost', 'order_cost'):
            for modes in restricted[field].values():
                modes.pop('urgent', None)
    trials, best, seen = [], None, set()

    def evaluate(plan, source):
        nonlocal best
        signature = json.dumps(plan, sort_keys=True)
        if signature in seen:
            return
        seen.add(signature)
        req = mrp.requirements(plan, state, dates, restricted, buffer, release_at_end=release_at_end)
        receipts = mrp.receipt_lots(req, state, restricted, method)
        options = (
            [normal_emergency.execute(procurement_method, receipts, state, restricted, end, time_limit=0.25)]
            if allow_new_orders
            else [{
                'status': 'feasible',
                'orders': [],
                'issues': [],
                'requested_algorithm': procurement_method,
                'executed_algorithm': 'no_new_orders',
                'solver_executed': False,
            }]
        )
        for purchase in options:
            sim = simulate(state, demand, plan, purchase['orders'], rules, calendar, tables=tables, discounts=discounts, terminal=terminal)
            safety = safety_stock.assess(sim['daily'], buffer)
            late = [
                o for o in purchase['orders']
                if str(date.fromisoformat(o['arrival']) + timedelta(days=0 if rules['receipt_before_production'] else 1)) > end
            ]
            feasible = purchase['status'] == 'feasible' and sim['status'] == 'feasible' and not late
            trials.append({
                'source': source,
                'solver': purchase.get('solver', 'backward_lead_time'),
                'status': purchase['status'],
                'feasible': feasible,
                'profit': sim['totals']['profit'],
                'issues': purchase.get('issues', []) + sim['issues'],
                'safety_deficits': safety['deficits'],
            })
            if feasible and (best is None or sim['totals']['profit'] > best['simulation']['totals']['profit']):
                best = {
                    'status': 'feasible',
                    'production': plan,
                    'orders': purchase['orders'],
                    'simulation': sim,
                    'requirements': req,
                    'receipts': receipts,
                    'solver': purchase,
                    'issues': [],
                    'source': source,
                    'safety_assessment': safety,
                    'optimal': False,
                    'procurement_method': procurement_method,
                }

    evaluate(production, 'keep_production_reorder')
    for urgent in ((False, True) if allow_urgent else (False,)):
        for priority in (('P1', 'P2'), ('P2', 'P1')):
            for reserve in ((False, True) if any(buffer.values()) else (False,)):
                shifted = supply_replan(
                    production,
                    state,
                    restricted,
                    calendar,
                    tables,
                    end,
                    cache=cache,
                    buffer=buffer,
                    demand=demand,
                    priority=priority,
                    allow_urgent=urgent,
                    allow_new_orders=allow_new_orders,
                    reserve_safety=reserve,
                )
                evaluate(shifted['production'], f'supply_feedback.urgent={urgent}.priority={priority}.reserve={reserve}')
    evaluate([], 'no_new_production_lost_sales')
    unavailable = bool(trials) and all(t['status'] == 'unavailable' for t in trials)
    result = best or {
        'status': 'unavailable' if unavailable else 'infeasible',
        'production': production,
        'orders': [],
        'issues': [{'code': 'selected_procurement_unavailable' if unavailable else 'bounded_repair_no_feasible_plan'}],
        'optimal': False,
    }
    result.update(
        attempts=trials,
        global_optimal=False,
        search_scope='existing material feedback / two product priorities / selected inventory and procurement method; best found',
    )
    cache[key] = deepcopy(result)
    return deepcopy(result)
