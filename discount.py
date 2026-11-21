"""할인 — 3가지 모드.

none     : 할인 안 함.
optimize : 할인 가능한 첫날(내일)~입력 주간 마지막 날까지 날짜별 최적 할인율.
endgame  : 할인 가능한 첫날~종료일, 종료일 마감 재고 ≤ 목표(SS* × endgame_residual_ratio).

수요 반응: D(r) = floor(D · (1 + e·r)), e = policy.discount.elasticity.
최적화(MILP): 할인율 격자(0~1, rate_step 간격) 중 하루 하나를 고르는 이진변수 w와 그 할인율에서의 판매량 s.
max Σ 가격(1−r)·s − 재고유지비·재고 − 품절비·(D(r)·w − s) + 잔여가치·마지막날 재고
제약: 게임처럼 재고가 있으면 다 판다(품절은 재고 0일 때만).
      할인은 잉여만 턴다 — 매일 재고 ≥ floors(= min(SS* 목표재고, 무할인 계획 재고)).
      endgame 모드의 종료일은 floors 대신 상한(SS* × 비율)을 적용한다.
"""
import math

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

MODES = ('none', 'optimize', 'endgame')
MODE_LABELS = {'none': '할인 안 함', 'optimize': '할인 사용 (날짜별 최적 할인율)',
               'endgame': '엔드게임 소진 (종료일 재고 = SS* × 비율)'}


def rate_grid(step):
    k = round(1 / step)
    if not math.isclose(k * step, 1.0):
        raise ValueError(f'rate_step({step})은 1을 나누어떨어지게 해야 합니다')
    return [i / k for i in range(k + 1)]


def effective_demand(base, rate, elasticity):
    return math.floor(base * (1 + elasticity * rate))


def unit_price(price, rate):
    """게임 할인가 = ⌊가격 × (1 − 할인율)⌋ (원장: 250원 5% → 237원). round로 부동소수 오차(200 → 199.999…)를 먼저 없앤다."""
    return math.floor(round(price * (1 - rate), 6))


def base_demand(realized, rate, elasticity):
    """할인한 날의 실현수요(판매+품절)를 할인 전 수요로 되돌린다 — effective_demand(버림)의 정확한 역은 올림.
    192,255 → 183,100, 79,143 → 75,375 (75,375 × 1.05 = 79,143.75 → 버림 79,143). round로 부동소수 오차를 먼저 없앤다."""
    return math.ceil(round(realized / (1 + elasticity * rate), 6))


def optimize(window, opening, production, demand, rules, policy, terminal_value, floors, end_targets=None):
    """window: 날짜 리스트, opening: {p: 시작재고}, production: {(p, d): 생산량(개)},
    demand: {p: {d: 기본수요}}, terminal_value: {p: 마지막날 재고 1개의 가치},
    floors: {(p, d): 마감재고 하한}, end_targets: {p: 종료일 마감재고 상한} (endgame 모드).
    제품끼리는 할인이 서로 영향을 주지 않으므로 제품별로 따로 푼다 — 같은 답이고, 두 제품을 한 MILP로 풀면 14일 이상에서
    20분 넘게 걸리던 것이 제품별로는 1~2초다."""
    grid = rate_grid(policy['discount']['rate_step'])
    rates = {}
    for p in opening:
        rates.update(_solve(window, {p: opening[p]}, production, demand, rules, policy, terminal_value, floors,
                            end_targets and {p: end_targets[p]}, {(p, t): grid for t in range(len(window))}))
    return rates


def _solve(window, opening, production, demand, rules, policy, terminal_value, floors, end_targets, candidates):
    """candidates: {(p, t): 고를 수 있는 할인율 목록}."""
    e = policy['discount']['elasticity']
    lb, ub, cost, integral = [], [], [], []

    def var(low, high, c, is_int):
        lb.append(low); ub.append(high); cost.append(c); integral.append(is_int)
        return len(lb) - 1

    w, s, inv, out, choices = {}, {}, {}, {}, {}
    for p in opening:
        price, hold, short = rules['price'][p], rules['fg_holding'], rules['shortage_unit']
        for t, d in enumerate(window):
            # 수요가 없는 날(P1 비거래일)은 할인이 의미 없으므로 0%만 둔다
            choices[p, t] = candidates[(p, t)] if demand[p][d] > 0 else [0.0]
            for k in choices[p, t]:
                dk = effective_demand(demand[p][d], k, e)
                w[p, t, k] = var(0, 1, short * dk, 1)
                s[p, t, k] = var(0, dk, -(price * (1 - k) + short), 0)
            last = t == len(window) - 1
            if last and end_targets is not None:
                low, top = 0, end_targets[p]
            else:
                low, top = floors[(p, d)], np.inf
            inv[p, t] = var(low, top, hold - (terminal_value[p] if last else 0), 0)
            out[p, t] = var(0, 1, 0, 1)                       # 1이면 그날 재고 소진(품절 허용)

    A = lil_matrix((len(opening) * len(window) * 4 + len(w), len(lb)))
    lo, hi, r = [], [], 0
    for p in opening:
        stock_cap = opening[p]
        for t, d in enumerate(window):
            stock_cap += production[(p, d)]        # 그날 판매 전 재고의 상한 — big-M을 날짜별로 좁혀 수치 안정
            keys = choices[p, t]
            dks = {k: effective_demand(demand[p][d], k, e) for k in keys}
            for k in keys:
                A[r, w[p, t, k]] = 1
            lo.append(1); hi.append(1); r += 1
            A[r, inv[p, t]] = 1
            if t:
                A[r, inv[p, t - 1]] = -1
            for k in keys:
                A[r, s[p, t, k]] = 1
            rhs = production[(p, d)] + (opening[p] if t == 0 else 0)
            lo.append(rhs); hi.append(rhs); r += 1
            for k in keys:
                A[r, s[p, t, k]] = 1
                A[r, w[p, t, k]] = -dks[k]
                lo.append(-np.inf); hi.append(0); r += 1
            # 품절량 Σ(D_k·w_k − s_k) ≤ maxD·out,  재고 ≤ cap(t)·(1 − out)
            for k in keys:
                A[r, w[p, t, k]] = dks[k]
                A[r, s[p, t, k]] = -1
            A[r, out[p, t]] = -max(dks.values())
            lo.append(-np.inf); hi.append(0); r += 1
            A[r, inv[p, t]] = 1
            A[r, out[p, t]] = stock_cap
            lo.append(-np.inf); hi.append(stock_cap); r += 1
    A = A[:r]
    res = milp(np.array(cost), integrality=np.array(integral), bounds=Bounds(np.array(lb), np.array(ub)),
               constraints=LinearConstraint(A.tocsr(), lo, hi))
    if res.status == 2 and end_targets is not None:
        raise ValueError('엔드게임 목표(종료일 재고 ≤ SS*×비율)는 할인율 100%로도 달성할 수 없습니다. '
                         '생산 계획을 줄이거나 목표 비율을 조정하세요.')
    if res.status != 0:
        raise RuntimeError(f'할인 MILP가 최적해를 찾지 못했습니다: {res.message}')
    rates = {}
    for (p, t, k), wi in w.items():
        if res.x[wi] > 0.5:
            rates[(p, window[t])] = k
    return rates
