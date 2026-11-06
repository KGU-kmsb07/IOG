"""Budgeted improving insertion search starting from a feasible permutation."""
from model.production.makespan import insertion_costs, makespan, validate_sequence


def improve(table, initial, budget=64):
    validate_sequence(table, initial)
    best, value = list(initial), makespan(table, initial, validate=False)
    trace, evaluations = [value], 0
    while evaluations < budget and len(best) > 1:
        improved = False
        for job in best.copy():
            if evaluations >= budget:
                break
            other = [j for j in best if j != job]
            costs = insertion_costs(table, other, job)
            evaluations += 1
            pos = min(range(len(costs)), key=lambda i: (costs[i], i))
            if costs[pos] < value:
                best, value = other[:pos] + [job] + other[pos:], costs[pos]
                trace.append(value)
                improved = True
        if not improved:
            break
    return {'sequence': best, 'makespan': value, 'trace': trace, 'evaluations': evaluations, 'optimal': False}
