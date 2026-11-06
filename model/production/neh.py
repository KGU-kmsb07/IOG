"""NEH with accelerated insertion; not a global optimality certificate."""
from model.production.makespan import insertion_costs


def sequence(table, jobs=None):
    jobs = list(table) if jobs is None else list(jobs)
    order = []
    for job in sorted(jobs, key=lambda j: (-sum(table[j]), j)):
        costs = insertion_costs(table, order, job)
        pos = min(range(len(costs)), key=lambda i: (costs[i], i))
        order.insert(pos, job)
    return order
