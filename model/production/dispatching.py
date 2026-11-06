"""Dispatching baselines. EDD requires actual due dates."""
def sequence(table, jobs=None, rule='fcfs', due_dates=None):
    jobs = sorted(table) if jobs is None else list(jobs)
    if rule == 'fcfs':
        return jobs
    if rule == 'lpt':
        return sorted(jobs, key=lambda j: (-sum(table[j]), j))
    if rule == 'edd':
        if due_dates is None or any(j not in due_dates for j in jobs):
            raise ValueError('EDD 사용 불가: 실제 Job 납기 미입력')
        return sorted(jobs, key=lambda j: (due_dates[j], j))
    raise ValueError(f'알 수 없는 규칙: {rule}')
