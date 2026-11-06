"""Metaheuristic algorithms for Permutation Flow Shop: Simulated Annealing, Genetic Algorithm, and ILS."""
import math
import random
from model.production.makespan import makespan, validate_sequence
from model.production.local_search import improve as local_improve


def anneal(table, initial, seed=42, budget=128):
    """Seeded simulated annealing with a deterministic evaluation budget."""
    validate_sequence(table, initial)
    rng = random.Random(seed)
    current = best = list(initial)
    value = best_value = makespan(table, current, validate=False)
    trace = [best_value]
    if len(current) < 2:
        return {'sequence': best, 'makespan': best_value, 'trace': trace, 'evaluations': 0, 'optimal': False}
    for step in range(budget):
        trial = current.copy()
        i, j = rng.sample(range(len(trial)), 2)
        trial.insert(j, trial.pop(i))
        cost = makespan(table, trial, validate=False)
        temperature = max(0.01, max(1, trace[0] * .02) * .97 ** step)
        if cost <= value or rng.random() < math.exp(min(0, (value - cost) / temperature)):
            current, value = trial, cost
        if value < best_value:
            best, best_value = current.copy(), value
            trace.append(best_value)
    return {'sequence': best, 'makespan': best_value, 'trace': trace, 'evaluations': budget, 'seed': seed, 'optimal': False}


def genetic_algorithm(table, initial, seed=42, budget=128, pop_size=20):
    """Permutation Genetic Algorithm using Order Crossover (OX) and Swap Mutation."""
    validate_sequence(table, initial)
    n = len(initial)
    if n < 3:
        ms = makespan(table, initial, validate=False)
        return {'sequence': list(initial), 'makespan': ms, 'trace': [ms], 'evaluations': 0, 'optimal': False}

    rng = random.Random(seed)
    # Initialize population: include initial (e.g. from NEH) and perturbed variants
    pop = [list(initial)]
    for _ in range(pop_size - 1):
        ind = list(initial)
        for _ in range(rng.randint(1, 3)):
            i, j = rng.sample(range(n), 2)
            ind[i], ind[j] = ind[j], ind[i]
        pop.append(ind)

    fitness = [makespan(table, ind, validate=False) for ind in pop]
    evaluations = pop_size
    best_idx = min(range(pop_size), key=lambda i: fitness[i])
    best = list(pop[best_idx])
    best_value = fitness[best_idx]
    trace = [best_value]

    def _ox_crossover(p1, p2):
        cut1, cut2 = sorted(rng.sample(range(n), 2))
        child = [None] * n
        child[cut1:cut2 + 1] = p1[cut1:cut2 + 1]
        copied_set = set(child[cut1:cut2 + 1])
        fill_vals = [item for item in p2 if item not in copied_set]
        idx = 0
        for i in range(n):
            if child[i] is None:
                child[i] = fill_vals[idx]
                idx += 1
        return child

    while evaluations < budget:
        # Elitism: retain top 2
        sorted_indices = sorted(range(len(pop)), key=lambda i: fitness[i])
        new_pop = [list(pop[sorted_indices[0]]), list(pop[sorted_indices[1]])]
        new_fit = [fitness[sorted_indices[0]], fitness[sorted_indices[1]]]

        while len(new_pop) < pop_size and evaluations < budget:
            # Tournament selection (size 3)
            c1 = min(rng.sample(range(len(pop)), min(3, len(pop))), key=lambda i: fitness[i])
            c2 = min(rng.sample(range(len(pop)), min(3, len(pop))), key=lambda i: fitness[i])
            p1, p2 = pop[c1], pop[c2]

            child = _ox_crossover(p1, p2) if rng.random() < 0.8 else list(p1)

            # Mutation: swap or insert
            if rng.random() < 0.3:
                i, j = rng.sample(range(n), 2)
                if rng.random() < 0.5:
                    child[i], child[j] = child[j], child[i]
                else:
                    child.insert(j, child.pop(i))

            c_fit = makespan(table, child, validate=False)
            evaluations += 1
            new_pop.append(child)
            new_fit.append(c_fit)

            if c_fit < best_value:
                best = list(child)
                best_value = c_fit
                trace.append(best_value)

        pop, fitness = new_pop, new_fit

    return {'sequence': best, 'makespan': best_value, 'trace': trace, 'evaluations': evaluations, 'seed': seed, 'optimal': False}


def iterated_local_search(table, initial, seed=42, budget=64, perturbation_strength=3):
    """Iterated Local Search (ILS): local search alternating with perturbation."""
    validate_sequence(table, initial)
    n = len(initial)
    if n < 3:
        ms = makespan(table, initial, validate=False)
        return {'sequence': list(initial), 'makespan': ms, 'trace': [ms], 'evaluations': 0, 'optimal': False}

    rng = random.Random(seed)
    # Initial local search
    res = local_improve(table, initial, budget=min(32, budget // 2))
    current, current_val = list(res['sequence']), res['makespan']
    evaluations = res['evaluations']
    best, best_value = list(current), current_val
    trace = [best_value]

    while evaluations < budget:
        # Perturbation
        perturbed = list(current)
        for _ in range(min(perturbation_strength, n)):
            i, j = rng.sample(range(n), 2)
            perturbed.insert(j, perturbed.pop(i))

        # Local search on perturbed
        sub_budget = min(16, budget - evaluations)
        if sub_budget <= 0:
            break
        sub_res = local_improve(table, perturbed, budget=sub_budget)
        evaluations += sub_res['evaluations']
        cand, cand_val = sub_res['sequence'], sub_res['makespan']

        # Acceptance criterion: better than current
        if cand_val < current_val:
            current, current_val = list(cand), cand_val
        if cand_val < best_value:
            best, best_value = list(cand), cand_val
            trace.append(best_value)

    return {'sequence': best, 'makespan': best_value, 'trace': trace, 'evaluations': evaluations, 'seed': seed, 'optimal': False}
