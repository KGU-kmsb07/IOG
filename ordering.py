"""발주 — 자재 수지 MILP(HiGHS).

min  Σ 구매단가·q + 발주고정비·z + Σ 자재유지비·재고 + Σ (판매가+품절비)·1Job·생산삭감
s.t. 재고[t] = 재고[t-1] + 기발주입고[t] + Σ_mode q[t-L] − BOM·1Job·(Jobs[t] − 삭감[t])
     재고[t] ≥ 자재 SS*[t]   (가장 빠른 발주가 도착할 수 있는 날부터)
     q ≤ M·z,  q 정수, z ∈ {0,1}, 0 ≤ 삭감 ≤ Jobs
구매비는 입고일에 청구되지만(원장 확인) 계획 구간 안에서는 시점과 무관하게 같은 금액이다.
생산삭감은 자재가 물리적으로 도착할 수 없을 때만 선택된다(판매가+품절비가 자재비보다 훨씬 크다).
"""
from datetime import timedelta

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from safety_stock import production_plan


def optimize_orders(days, jobs, opening, pending, mat_targets, rules):
    T, ipj = len(days), rules['items_per_job']
    pos = {d: i for i, d in enumerate(days)}
    materials, products = list(rules['lead']), list(rules['bom'])

    names, lb, ub, cost, integral = [], [], [], [], []

    def var(name, low, high, c, is_int):
        names.append(name); lb.append(low); ub.append(high); cost.append(c); integral.append(is_int)
        return len(names) - 1

    need = {m: sum(rules['bom'][p][m] * ipj * jobs[(p, d)] for p in products for d in days) for m in materials}
    q, z, inv, cut = {}, {}, {}, {}
    for m in materials:
        big_m = need[m] + max(mat_targets[m].values())
        for mode, lead in rules['lead'][m].items():
            for i in range(T - lead):
                q[(m, mode, i)] = var(('q', m, mode, i), 0, big_m, rules['unit_cost'][m][mode], 1)
                z[(m, mode, i)] = var(('z', m, mode, i), 0, 1, rules['order_cost'][m][mode], 1)
        first_arrival = min(rules['lead'][m].values())
        for i, d in enumerate(days):
            floor = mat_targets[m][d] if i >= first_arrival else 0
            inv[(m, i)] = var(('I', m, i), floor, np.inf, rules['material_holding'][m], 0)
    for p in products:
        penalty = (rules['price'][p] + rules['shortage_unit']) * ipj
        for i, d in enumerate(days):
            if jobs[(p, d)]:
                cut[(p, i)] = var(('U', p, i), 0, jobs[(p, d)], penalty, 1)

    arrivals = {(m, i): 0 for m in materials for i in range(T)}
    for o in pending:
        if o['arrival'] in pos:
            arrivals[(o['material'], pos[o['arrival']])] += o['quantity']

    rows = []
    A = lil_matrix((len(materials) * T + len(q), len(names)))
    r = 0
    for m in materials:
        for i, d in enumerate(days):
            A[r, inv[(m, i)]] = 1
            if i:
                A[r, inv[(m, i - 1)]] = -1
            for mode, lead in rules['lead'][m].items():
                if (m, mode, i - lead) in q:
                    A[r, q[(m, mode, i - lead)]] = -1
            consume = 0
            for p in products:
                per_job = rules['bom'][p][m] * ipj
                consume += per_job * jobs[(p, d)]
                if (p, i) in cut and per_job:
                    A[r, cut[(p, i)]] = -per_job
            rhs = arrivals[(m, i)] - consume + (opening[m] if i == 0 else 0)
            rows.append((rhs, rhs))
            r += 1
    for key, qi in q.items():
        A[r, qi] = 1
        A[r, z[key]] = -ub[qi]
        rows.append((-np.inf, 0))
        r += 1

    res = milp(np.array(cost), integrality=np.array(integral),
               bounds=Bounds(np.array(lb, dtype=float), np.array(ub, dtype=float)),
               constraints=LinearConstraint(A.tocsr(), [x[0] for x in rows], [x[1] for x in rows]))
    if res.status != 0:
        raise RuntimeError(f'발주 MILP가 최적해를 찾지 못했습니다: {res.message}')
    x = res.x
    orders = []
    for (m, mode, i), qi in q.items():
        qty = int(round(x[qi]))
        if qty > 0:
            lead = rules['lead'][m][mode]
            orders.append({'date': days[i], 'material': m, 'mode': mode, 'quantity': qty,
                           'arrival': days[i] + timedelta(days=lead)})
    cuts = {(p, days[i]): int(round(x[ci])) for (p, i), ci in cut.items() if round(x[ci]) > 0}
    return sorted(orders, key=lambda o: (o['date'], o['material'], o['mode'])), cuts, float(res.fun)


def plan_supply(days, demand, opening, pending, fg_targets, mat_targets, rules, calendar):
    """생산 Jobs(SS* 정책) ↔ 발주 MILP 반복. 자재가 도착할 수 없어 삭감된 날은 상한을 고정하고
    Jobs를 다시 계산해 이후 날짜가 부족분을 따라잡게 한다. 상한은 줄어들기만 하므로 반드시 끝난다."""
    caps, rounds = {}, 0
    fg_opening = {p: opening[p] for p in demand}
    mat_opening = {m: opening[m] for m in rules['lead']}
    while True:
        rounds += 1
        jobs = production_plan(days, demand, fg_opening, fg_targets, rules, calendar, caps)
        orders, cuts, objective = optimize_orders(days, jobs, mat_opening, pending, mat_targets, rules)
        if not cuts:
            return {'jobs': jobs, 'orders': orders, 'caps': caps, 'rounds': rounds, 'objective': objective}
        for key, u in cuts.items():
            caps[key] = jobs[key] - u
