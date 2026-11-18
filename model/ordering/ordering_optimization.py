"""HiGHS MILP procurement optimization."""
from datetime import date, timedelta
import math
from time import perf_counter
from result.profit import MATERIALS
from settings.time import date_range


def _optimize_dp(net, state, rules, end):
    """Exact Multi-Mode Dynamic Lot-Sizing DP solver (polynomial-time global optimum)."""
    start = date.fromisoformat(state['date'])
    end_date = date.fromisoformat(end) if isinstance(end, str) else end
    dates = date_range(start, end_date)
    T = len(dates)
    orders, issues, certificates = [], [], []

    for m in MATERIALS:
        need = [net[m].get(str(d), 0) for d in dates]
        total = sum(need)
        if not total:
            continue

        # Gather feasible placement options: (placed, arrival, usable, mode)
        options = []
        for d in dates:
            for mode, lead in rules['lead'][m].items():
                arrival = d + timedelta(days=lead)
                usable = arrival + timedelta(days=0 if rules['receipt_before_production'] else 1)
                if usable <= end_date:
                    options.append((d, arrival, usable, mode))

        if not options:
            issues.append({'material': m, 'reason': 'no_arrival_in_horizon'})
            continue

        # DP state: dp[t] is min cost to cover needs for dates[0..t-1]
        # dp[t] = min_{0 <= s < t} (dp[s] + best_order_cost(s, t-1))
        dp = [0.0] + [math.inf] * T
        parent = [None] * (T + 1)  # stores (s, chosen_option)

        for t in range(1, T + 1):
            for s in range(t):
                sub_need = sum(need[s:t])
                if sub_need == 0:
                    # No order needed for zero demand interval
                    if dp[s] < dp[t]:
                        dp[t] = dp[s]
                        parent[t] = (s, None)
                    continue

                req_date = dates[s]
                # Find best order option that arrives on or before req_date
                best_cost = math.inf
                best_opt = None
                for opt in options:
                    placed, arrival, usable, mode = opt
                    if usable <= req_date:
                        unit_c = rules['unit_cost'][m][mode]
                        ord_c = rules['order_cost'][m][mode]
                        # 보유비: [s, t-1] 구간 각 날짜별 소비량 × 실제 보유일 합산 (조기 대량 발주 편향 제거)
                        hold_cost_total = sum(
                            need[j] * rules['material_holding'][m] * max(0, (dates[j] - arrival).days)
                            for j in range(s, t)
                            if need[j] > 0
                        )
                        cost = unit_c * sub_need + hold_cost_total + ord_c
                        if cost < best_cost:
                            best_cost = cost
                            best_opt = opt

                if best_opt is not None and dp[s] + best_cost < dp[t]:
                    dp[t] = dp[s] + best_cost
                    parent[t] = (s, best_opt)

        if math.isinf(dp[T]):
            issues.append({'material': m, 'reason': 'lead_time_unreachable_for_early_demand'})
            continue

        # Backtrack solution
        curr = T
        mat_orders = []
        while curr > 0:
            s, opt = parent[curr]
            sub_need = sum(need[s:curr])
            if opt is not None and sub_need > 0:
                placed, arrival, usable, mode = opt
                mat_orders.append({
                    'id': f'opt-{m}-{len(mat_orders) + 1}',
                    'material': m,
                    'mode': mode,
                    'quantity': sub_need,
                    'date': str(placed),
                    'arrival': str(arrival)
                })
            curr = s

        mat_orders.reverse()
        orders.extend(mat_orders)
        certificates.append({
            'material': m,
            'solver_status': 0,
            'message': 'exact_dp_optimal',
            'objective_excluding_constant_inventory': dp[T],
            'gap': 0.0
        })

    return orders, issues, certificates


def optimize(net, state, rules, end, *, time_limit=10, allow_urgent=True):
    started = perf_counter()
    start = date.fromisoformat(state['date'])
    end_date = date.fromisoformat(end) if isinstance(end, str) else end
    invalid = []
    if end_date < start: invalid.append({'reason':'end_before_start'})
    for m in MATERIALS:
        for ds, quantity in net[m].items():
            if type(quantity) is not int or quantity < 0:
                invalid.append({'material':m,'reason':'invalid_net_quantity','date':ds})
            elif quantity and not start <= date.fromisoformat(ds) <= end_date:
                invalid.append({'material':m,'reason':'requirement_outside_horizon','date':ds})
    if invalid:
        return {'status':'infeasible','orders':[],'issues':invalid,'optimal':False,
                'certificates':[],'solver':None,'solver_executed':False,'runtime_seconds':perf_counter()-started}
    try:
        import numpy as np
        from scipy.optimize import milp, Bounds, LinearConstraint
    except ImportError as exc:
        return {'status':'unavailable', 'orders':[], 'issues':[{'reason':'MILP 라이브러리 사용 불가: '+str(exc)}],
                'optimal':False, 'certificates':[], 'solver':'scipy_highs_milp',
                'solver_executed':False, 'runtime_seconds':perf_counter()-started}
    dates = date_range(start, end_date)

    # SciPy HiGHS MILP Solver
    orders, issues, certificates = [], [], []
    for m in MATERIALS:
        need = [net[m].get(str(d), 0) for d in dates]
        total = sum(need)
        if not total:
            continue
        options = []
        for d in dates:
            for mode, lead in rules['lead'][m].items():
                if not allow_urgent and mode == 'urgent':
                    continue
                arrival = d + timedelta(days=lead)
                usable = arrival + timedelta(days=0 if rules['receipt_before_production'] else 1)
                if usable <= end_date:
                    options.append((d, arrival, usable, mode))
        n = len(options)
        if not n:
            issues.append({'material': m, 'reason': 'no_arrival_in_horizon'})
            continue
        costs = [rules['unit_cost'][m][mode] + rules['material_holding'][m] * ((end_date - arrival).days + 1)
                 for _, arrival, _, mode in options] + [rules['order_cost'][m][mode] for _, _, _, mode in options]
        constraints, lower, upper = [], [], []
        cumulative = 0
        for day, qty in zip(dates, need):
            cumulative += qty
            constraints.append([1 if usable <= day else 0 for _, _, usable, _ in options] + [0] * n)
            lower.append(cumulative)
            upper.append(np.inf)
        for j in range(n):
            row = [0] * (2 * n)
            row[j] = 1
            row[n + j] = -total
            constraints.append(row)
            lower.append(-np.inf)
            upper.append(0)
        result = milp(np.asarray(costs, dtype=float), integrality=np.ones(2 * n),
                      bounds=Bounds(np.zeros(2 * n), np.asarray([total] * n + [1] * n)),
                      constraints=LinearConstraint(np.asarray(constraints, dtype=float), lower, upper),
                      options={'time_limit': time_limit, 'mip_rel_gap': 0})
        certificates.append({'material': m, 'solver_status': int(result.status), 'message': result.message,
                             'objective_excluding_constant_inventory': float(result.fun) if result.fun is not None else None,
                             'gap': float(result.mip_gap) if getattr(result, 'mip_gap', None) is not None else None})
        if result.x is None:
            issues.append({'material': m, 'reason': result.message})
            continue
        solution = np.rint(result.x)
        matrix = np.asarray(constraints, dtype=float)
        if np.max(np.abs(solution - result.x)) > 1e-4 or np.any(matrix @ solution < np.asarray(lower) - 1e-5) or np.any(matrix @ solution > np.asarray(upper) + 1e-5):
            issues.append({'material': m, 'reason': 'rounded_solution_infeasible'})
            continue
        for j, (placed, arrival, _, mode) in enumerate(options):
            qty = int(solution[j])
            if qty:
                orders.append({'id': f'milp-{m}-{j}', 'material': m, 'mode': mode, 'quantity': qty,
                               'date': str(placed), 'arrival': str(arrival)})
    return {'status': 'infeasible' if issues else 'feasible', 'orders': orders, 'issues': issues,
            'optimal': bool(certificates) and not issues and all(c['solver_status'] == 0 for c in certificates),
            'certificates': certificates, 'solver_executed': bool(certificates), 'solver': 'scipy_highs_milp', 'runtime_seconds': perf_counter() - started,
            'objective_scope': 'fixed production/net receipts; not a joint production-profit global optimum'}
