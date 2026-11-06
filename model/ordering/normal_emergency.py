"""Schedule orders backward from required-use dates, never into the past."""
from datetime import date, timedelta
from result.profit import MATERIALS


def execute(method, receipts, state, rules, end, *, time_limit=10):
    """Run the requested procurement method; never substitute a different solver."""
    if method == 'milp':
        from model.ordering.ordering_optimization import optimize
        net = {m: {r['date']: r['quantity'] for r in receipts[m]} for m in MATERIALS}
        try:
            result = optimize(net, state, rules, end, time_limit=time_limit)
        except Exception as exc:
            result = dict(status='unavailable',orders=[],issues=[{'reason':'MILP 실행 실패: '+str(exc)}],
                          solver='scipy_highs_milp',solver_executed=False,solver_attempted=True,optimal=False)
    elif method in ('normal_only', 'mixed', 'supply_replan'):
        result = plan(receipts, state, rules, allow_urgent=method != 'normal_only')
        result.update(solver='backward_lead_time', solver_executed=False, optimal=False)
    else:
        raise ValueError('미등록 발주 알고리즘: '+str(method))
    result['requested_algorithm'] = method
    result['executed_algorithm'] = 'milp' if method == 'milp' else 'normal_only' if method == 'normal_only' else 'mixed'
    return result


def plan(receipts, state, rules, *, allow_urgent=True):
    start = date.fromisoformat(state['date'])
    orders, issues = [], []
    for m in MATERIALS:
        for row in receipts[m]:
            due, qty = date.fromisoformat(row['date']), row['quantity']
            if not qty: continue
            arrival = due-timedelta(days=0 if rules['receipt_before_production'] else 1)
            feasible = []
            for mode, lead in rules['lead'][m].items():
                if mode == 'urgent' and not allow_urgent: continue
                placed = arrival-timedelta(days=lead)
                if placed >= start:
                    cost = qty*rules['unit_cost'][m][mode] + rules['order_cost'][m][mode]
                    feasible.append((cost, mode, placed))
            if not feasible:
                issues.append({'code': 'lead_time_unreachable', 'material': m, 'due': str(due), 'quantity': qty})
                continue
            _, mode, placed = min(feasible)
            orders.append({'id': f'{m}-{len(orders)+1}', 'material': m, 'mode': mode, 'quantity': qty,
                           'date': str(placed), 'arrival': str(arrival)})
    return {'orders': orders, 'issues': issues, 'status': 'infeasible' if issues else 'feasible'}
