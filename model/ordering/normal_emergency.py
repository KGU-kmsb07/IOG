"""리드타임 역산 자재발주(MRP Push vs JIT Pull) 및 M2 일반(8일)·긴급(2일) 발주 모듈."""

from datetime import date, timedelta
from result.profit import MATERIALS


def execute(method, receipts, state, rules, end, *, time_limit=10, m2_preference='auto', allow_urgent=True):
    """선택된 조달 전략(staggered, normal_only, mixed, urgent_m2, milp, supply_replan)에 따라 발주를 실행한다."""
    if method == 'milp':
        from model.ordering.ordering_optimization import optimize

        net = {m: {r['date']: r['quantity'] for r in receipts[m]} for m in MATERIALS}
        try:
            result = optimize(net, state, rules, end, time_limit=time_limit, allow_urgent=allow_urgent)
        except Exception as exc:
            result = {
                'status': 'unavailable',
                'orders': [],
                'issues': [{'reason': 'MILP 실행 실패: ' + str(exc)}],
                'solver': 'scipy_highs_milp',
                'solver_executed': False,
                'solver_attempted': True,
                'optimal': False,
            }
    elif method == 'staggered':
        force_m2_urgent = m2_preference == 'urgent'
        result = plan_staggered(receipts, state, rules, allow_urgent=allow_urgent, force_m2_urgent=force_m2_urgent)
        result.update(solver='staggered_lead_time', solver_executed=False, optimal=False)
    elif method in ('normal_only', 'mixed', 'urgent_m2', 'supply_replan'):
        allow_urgent = bool(allow_urgent) and (method != 'normal_only')
        force_m2_urgent = method == 'urgent_m2' or m2_preference == 'urgent'
        result = plan(receipts, state, rules, allow_urgent=allow_urgent, force_m2_urgent=force_m2_urgent)
        result.update(solver='backward_lead_time', solver_executed=False, optimal=False)
    else:
        raise ValueError('미등록 발주 알고리즘: ' + str(method))
    result['requested_algorithm'] = method
    result['executed_algorithm'] = (
        'milp' if method == 'milp'
        else 'staggered' if method == 'staggered'
        else 'normal_only' if method == 'normal_only'
        else 'urgent_m2' if method == 'urgent_m2'
        else 'mixed'
    )
    return result


def plan_staggered(receipts, state, rules, *, allow_urgent=True, force_m2_urgent=False):
    """자재별 입고일이 동일 날짜에 몰리지 않도록 여유 리드타임 범위 내 빈 평일로 분산하고 필요 시 분할 조달한다."""
    start = date.fromisoformat(state['date'])
    offset = 0 if rules['receipt_before_production'] else 1
    setup_sum = sum(float(v) for v in rules['setup'].values())
    reg_line_labor = (float(rules['regular_capacity']) / 100.0) * float(rules['labor_per_100'])
    weekday_cap = setup_sum + len(MATERIALS) * reg_line_labor
    max_order_fee = max(float(rules['order_cost'][mat]['normal']) for mat in MATERIALS)
    weekend_cap = max_order_fee
    lead_spread = max(int(rules['lead'][mat]['normal']) for mat in MATERIALS) - min(
        int(rules['lead'][mat]['normal']) for mat in MATERIALS
    )

    daily_pay = {}
    for order in state.get('orders', []):
        mat = order['material']
        mode = order.get('mode', 'normal')
        cost = order['quantity'] * rules['unit_cost'][mat][mode] + rules['order_cost'][mat][mode]
        daily_pay[order['arrival']] = daily_pay.get(order['arrival'], 0.0) + cost

    queue = []
    for m in MATERIALS:
        for row in receipts.get(m, []):
            qty = row.get('quantity', 0)
            if qty > 0:
                queue.append({
                    'date': row['date'],
                    'material': m,
                    'quantity': qty,
                    'first_day_need': row.get('first_day_need', qty),
                    'next_active_date': row.get('next_active_date'),
                })
    queue.sort(key=lambda x: (-rules['lead'][x['material']]['normal'], x['date'], -x['quantity']))

    orders, issues = [], []
    idx = 0
    while idx < len(queue):
        item = queue[idx]
        idx += 1
        due_s, m, qty = item['date'], item['material'], item['quantity']
        due = date.fromisoformat(due_s)
        latest_arrival = due - timedelta(days=offset)
        lead_normal = rules['lead'][m]['normal']
        earliest_normal = start + timedelta(days=lead_normal)
        span_days = min(lead_spread, max(0, (latest_arrival - earliest_normal).days))
        has_empty_weekday = any(
            (latest_arrival - timedelta(days=k)).weekday() < 5
            and daily_pay.get(str(latest_arrival - timedelta(days=k)), 0.0) == 0.0
            for k in range(span_days + 1)
        )
        first_need = item.get('first_day_need', qty)
        next_active = item.get('next_active_date')
        if (
            (
                (not has_empty_weekday and daily_pay.get(str(latest_arrival), 0.0) > 0.0)
                or earliest_normal > latest_arrival
            )
            and 0 < first_need < qty
            and next_active
        ):
            rest_qty = qty - first_need
            qty = first_need
            queue.insert(idx, {
                'date': next_active,
                'material': m,
                'quantity': rest_qty,
                'first_day_need': rest_qty,
                'next_active_date': None,
            })

        best_cand = None
        for mode, lead in rules['lead'][m].items():
            if mode == 'urgent' and not allow_urgent:
                continue
            if m == 'M2' and force_m2_urgent and mode == 'normal':
                continue
            earliest_arrival = start + timedelta(days=lead)
            if earliest_arrival > latest_arrival:
                continue
            low_arrival = max(earliest_arrival, latest_arrival - timedelta(days=lead_spread))
            cur = latest_arrival
            while cur >= low_arrival:
                placed = cur - timedelta(days=lead)
                if placed >= start:
                    arr_s = str(cur)
                    pay = qty * rules['unit_cost'][m][mode] + rules['order_cost'][m][mode]
                    existing = daily_pay.get(arr_s, 0.0)
                    new_day_pay = existing + pay
                    early_days = (latest_arrival - cur).days
                    hold_pen = qty * rules['material_holding'][m] * early_days
                    cap = weekend_cap if cur.weekday() >= 5 else weekday_cap
                    over_pen = max(0.0, new_day_pay - cap) * float(rules['machines'])
                    collision_pen = max_order_fee if existing > 0.0 else 0.0
                    score = (
                        1 if mode == 'urgent' else 0,
                        over_pen + collision_pen + hold_pen,
                        new_day_pay,
                        early_days,
                    )
                    if best_cand is None or score < best_cand[0]:
                        best_cand = (score, placed, cur, mode, pay)
                cur -= timedelta(days=1)
        if best_cand is None:
            issues.append({'code': 'lead_time_unreachable', 'material': m, 'due': due_s, 'quantity': qty})
            continue
        _, placed, arr, mode, pay = best_cand
        daily_pay[str(arr)] = daily_pay.get(str(arr), 0.0) + pay
        orders.append({
            'id': f'stag-{m}-{len(orders) + 1}',
            'material': m,
            'mode': mode,
            'quantity': qty,
            'date': str(placed),
            'arrival': str(arr),
        })
    orders.sort(key=lambda o: (o['date'], o['material'], o['arrival']))
    return {'orders': orders, 'issues': issues, 'status': 'infeasible' if issues else 'feasible'}


def plan(receipts, state, rules, *, allow_urgent=True, force_m2_urgent=False):
    """계획입고일(PR)로부터 리드타임(M1 3일, M2 일반 8일/긴급 2일, M3 5일)을 역산하여 계획주문(PO)을 생성한다."""
    start = date.fromisoformat(state['date'])
    orders, issues = [], []
    for m in MATERIALS:
        for row in receipts[m]:
            due, qty = date.fromisoformat(row['date']), row['quantity']
            if not qty:
                continue
            arrival = due - timedelta(days=0 if rules['receipt_before_production'] else 1)
            feasible = []
            for mode, lead in rules['lead'][m].items():
                if mode == 'urgent' and not allow_urgent:
                    continue
                if m == 'M2' and force_m2_urgent and mode == 'normal':
                    continue
                placed = arrival - timedelta(days=lead)
                if placed >= start:
                    cost = qty * rules['unit_cost'][m][mode] + rules['order_cost'][m][mode]
                    feasible.append((cost, mode, placed))
            if not feasible and m == 'M2' and force_m2_urgent:
                # 긴급 강제 시에도 리드타임 도달 가능한 일반발주가 있으면 허용하지 않고 리드타임만 체크
                pass
            if not feasible:
                issues.append({'code': 'lead_time_unreachable', 'material': m, 'due': str(due), 'quantity': qty})
                continue
            _, mode, placed = min(feasible)
            orders.append({
                'id': f'{m}-{len(orders) + 1}',
                'material': m,
                'mode': mode,
                'quantity': qty,
                'date': str(placed),
                'arrival': str(arrival),
            })
    return {'orders': orders, 'issues': issues, 'status': 'infeasible' if issues else 'feasible'}
