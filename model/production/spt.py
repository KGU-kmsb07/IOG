"""Two distinct SPT definitions; deterministic Job-ID tie breaking."""
def sequence(table, jobs=None, machine=None):
    jobs = list(table) if jobs is None else list(jobs)
    if machine is not None and (machine < 0 or any(machine >= len(table[j]) for j in jobs)):
        raise ValueError('기계 인덱스 범위 오류')
    return sorted(jobs, key=lambda j: (sum(table[j]) if machine is None else table[j][machine], j))
