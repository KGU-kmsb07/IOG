"""Wagner-Whitin: exact uncapacitated deterministic net-demand grouping DP."""
from datetime import date
import math


def lots(net, fixed_cost, holding_per_day):
    if fixed_cost < 0 or holding_per_day < 0 or any(type(v) is not int or v < 0 for v in net.values()):
        raise ValueError('동적 로트 수량/비용 오류')
    points = [(date.fromisoformat(d), q) for d, q in sorted(net.items()) if q]
    n = len(points)
    cost, prev = [0] + [math.inf]*n, [None]*(n+1)
    for j in range(1, n+1):
        for i in range(j):
            holding = sum(q*(day-points[i][0]).days*holding_per_day for day, q in points[i:j])
            trial = cost[i]+fixed_cost+holding
            if trial < cost[j]: cost[j], prev[j] = trial, i
    output, j = [], n
    while j:
        i = prev[j]
        output.append({'date': str(points[i][0]), 'quantity': sum(q for _, q in points[i:j])})
        j = i
    return list(reversed(output))
