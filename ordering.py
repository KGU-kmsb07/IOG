"""발주 — 자재별 로트 사이징, Wagner–Whitin 동적계획법(정확한 최적, 34일 구간도 1초 미만).

생산 Jobs가 정해지면 자재마다 날짜별 소요가 확정되므로 M1·M2·M3를 따로 푼다. 자재 하나는
  min  Σ (발주고정비 + 단가·수량) + Σ 자재유지비·재고
  s.t. 재고[t] = 재고[t-1] + 기발주입고[t] + 신규입고[t] − 소요[t],  재고[t] ≥ 자재 SS*[t]
       (SS* 하한은 일반 발주가 도착할 수 있는 날부터 — 그 전에 걸면 하한을 채우려고 긴급 발주가 강제된다)
고정비 + 선형비(오목 비용)라 최적해는 "재고가 하한선에 닿는 날에만 새 물량이 도착"한다(Wagner & Whitin 1958).
그래서 "이번 입고가 며칠분을 덮을지"만 고르는 DP로 정확한 최적을 구한다.
방식(M2 일반/긴급)은 도착일마다 그날 도착할 수 있는 방식 중 싼 쪽 — 일반이 닿는 날부터는 긴급을 쓸 이유가 없다.
구매비는 입고일에 청구되지만(원장 확인) 계획 구간 안에서는 시점과 무관하게 같은 금액이다.
새 발주가 아직 도착할 수 없는 날(리드타임 안쪽)에 자재가 모자라면 게임처럼 날짜 순서대로 자재가 닿는 Job만
생산한다(feasible_jobs: M2 공용 부족은 두 제품에 똑같이 분할). 이 삭감량을 plan_supply가 생산 상한으로 쓴다.
"""
from datetime import timedelta

from safety_stock import production_plan
from simulate import feasible_jobs

UNLIMITED = 10**15   # 발주로 채울 수 있는 자재는 삭감 판단에서 제한하지 않는다


def _shortage_cuts(days, jobs, opening, pending, rules, early=0):
    """새 발주가 닿기 전 날짜의 자재 부족 → 게임 규칙대로 생산 가능한 Job 수, 모자라는 만큼 삭감."""
    ipj, products = rules['items_per_job'], list(rules['bom'])
    first = {m: max(0, min(rules['lead'][m].values()) - early) for m in rules['lead']}
    stock, cuts = dict(opening), {}
    for i, d in enumerate(days[:max(first.values())]):
        for o in pending:
            if o['arrival'] == d:
                stock[o['material']] += o['quantity']
        limited = {m: stock[m] if i < first[m] else UNLIMITED for m in stock}
        got = feasible_jobs({p: jobs[(p, d)] for p in products}, limited, rules)
        for p in products:
            for m in stock:
                stock[m] -= rules['bom'][p][m] * ipj * got[p]
            if got[p] < jobs[(p, d)]:
                cuts[(p, d)] = jobs[(p, d)] - got[p]
    return cuts


def _lot_sizing(m, days, consume, arrivals, opening, floors, rules, early=0):
    """자재 m의 최소비용 발주. F[j] = 0..j-1일 소요를 덮는 최소비용, 마지막 입고일 t가 t..j-1일 소요를 덮는다."""
    T, h = len(days), rules['material_holding'][m]
    need, base = [], opening
    for i in range(T):                       # need[i] = i일까지 누적 신규 입고가 최소 이만큼 (하한 포함, 감소 안 함)
        base += arrivals[i] - consume[i]
        need.append(max(need[-1] if need else 0, floors[i] - base))
    if any(need[:max(0, min(rules['lead'][m].values()) - early)]):
        raise RuntimeError(f'{m}: 새 발주가 닿기 전에 자재가 모자랍니다 (삭감 계산 오류)')
    demand = [need[0]] + [need[i] - need[i - 1] for i in range(1, T)]

    def cheapest(t, qty):                    # 도착일 t에 qty를 받는 가장 싼 방식
        options = [(rules['order_cost'][m][mode] + rules['unit_cost'][m][mode] * qty, mode)
                   for mode, lead in rules['lead'][m].items() if lead <= t + early]
        return min(options) if options else None

    F, choice = [0.0] + [float('inf')] * T, [None] * (T + 1)
    for j in range(1, T + 1):
        if demand[j - 1] == 0:
            F[j] = F[j - 1]
        qty = carry = 0
        for t in range(j - 1, -1, -1):
            carry += qty                     # t..j-1 소요를 t일에 받으면 하한 위로 들고 있는 양의 합
            qty += demand[t]
            best = cheapest(t, qty) if qty else None
            if best and F[t] + best[0] + h * carry < F[j]:
                F[j], choice[j] = F[t] + best[0] + h * carry, (t, best[1], qty)
    if F[T] == float('inf'):
        raise RuntimeError(f'{m}: 소요를 덮는 발주 계획이 없습니다')
    orders, j = [], T
    while j:
        if choice[j] is None:
            j -= 1
            continue
        t, mode, qty = choice[j]
        orders.append({'date': days[t] - timedelta(days=rules['lead'][m][mode]), 'material': m, 'mode': mode,
                       'quantity': qty, 'arrival': days[t]})
        j = t
    return orders


def optimize_orders(days, jobs, opening, pending, mat_targets, rules, early=0):
    """반환: (신규 발주 목록, {(제품, 날짜): 삭감 Jobs}).
    early = 첫 계획일보다 며칠 앞서 발주할 수 있는지 — 그날 정산 뒤라도 자정 전이면 그날 날짜로 발주가 들어간다(1)."""
    ipj, pos = rules['items_per_job'], {d: i for i, d in enumerate(days)}
    cuts = _shortage_cuts(days, jobs, opening, pending, rules, early)
    orders = []
    for m in rules['lead']:
        consume = [sum(rules['bom'][p][m] * ipj * (jobs[(p, d)] - cuts.get((p, d), 0)) for p in rules['bom'])
                   for d in days]
        arrivals = [0] * len(days)
        for o in pending:
            if o['material'] == m and o['arrival'] in pos:
                arrivals[pos[o['arrival']]] += o['quantity']
        floors = [mat_targets[m][d] if i >= rules['lead'][m]['normal'] - early else 0 for i, d in enumerate(days)]
        orders += _lot_sizing(m, days, consume, arrivals, opening[m], floors, rules, early)
    return sorted(orders, key=lambda o: (o['date'], o['material'], o['mode'])), cuts


def plan_supply(days, demand, opening, pending, fg_targets, mat_targets, rules, calendar, locked=None, early=0):
    """생산 Jobs(SS* 정책) ↔ 발주 DP 반복. 자재가 도착할 수 없어 삭감된 날은 상한을 고정하고
    Jobs를 다시 계산해 이후 날짜가 부족분을 따라잡게 한다. 상한은 줄어들기만 하므로 반드시 끝난다.
    locked={(p, day): 게임에 이미 입력된 Jobs} — 그날은 입력값을 쓰고, 상한은 게임의 부분 생산량이다."""
    locked = locked or {}
    caps, rounds = {}, 0
    fg_opening = {p: opening[p] for p in demand}
    mat_opening = {m: opening[m] for m in rules['lead']}
    while True:
        rounds += 1
        jobs = production_plan(days, demand, fg_opening, fg_targets, rules, calendar, caps, locked)
        orders, cuts = optimize_orders(days, jobs, mat_opening, pending, mat_targets, rules, early)
        if not cuts:
            return {'jobs': jobs, 'orders': orders, 'caps': caps, 'rounds': rounds}
        changed = False
        if any(k in locked for k in cuts):
            # 입력 완료일의 부분 생산은 입력 완료 이후 발주 도착까지 반영해 게임 규칙(날짜 순서, M2 균등 분할)으로 정한다
            stock = dict(mat_opening)
            for d in sorted({d for _, d in locked}):
                for o in [*pending, *orders]:
                    if o['arrival'] == d:
                        stock[o['material']] += o['quantity']
                got = feasible_jobs({p: jobs[(p, d)] for p in demand}, stock, rules)
                for p in demand:
                    for m in rules['lead']:
                        stock[m] -= rules['bom'][p][m] * rules['items_per_job'] * got[p]
                    if got[p] < jobs[(p, d)]:
                        caps[(p, d)], changed = got[p], True
        if not changed:
            for key, u in cuts.items():
                caps[key] = jobs[key] - u
