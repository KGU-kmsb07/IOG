"""리드타임 역산 자재발주(MRP Push vs JIT Pull) 및 M2 일반(8일)·긴급(2일) 발주 모듈."""

from datetime import date, timedelta
from result.profit import MATERIALS


def execute(method, receipts, state, rules, end, *, time_limit=10, m2_preference='auto', allow_urgent=True):
    """선택된 조달 전략(normal_only, mixed, urgent_m2, milp, supply_replan)에 따라 발주를 실행한다."""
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
    elif method in ('normal_only', 'mixed', 'urgent_m2', 'supply_replan'):
        allow_urgent = method != 'normal_only'
        force_m2_urgent = method == 'urgent_m2' or m2_preference == 'urgent'
        result = plan(receipts, state, rules, allow_urgent=allow_urgent, force_m2_urgent=force_m2_urgent)
        result.update(solver='backward_lead_time', solver_executed=False, optimal=False)
    else:
        raise ValueError('미등록 발주 알고리즘: ' + str(method))
    result['requested_algorithm'] = method
    result['executed_algorithm'] = (
        'milp' if method == 'milp'
        else 'normal_only' if method == 'normal_only'
        else 'urgent_m2' if method == 'urgent_m2'
        else 'mixed'
    )
    return result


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
