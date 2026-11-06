"""Permutation flow shop, using the supplied product/weekday processing tables."""
import csv
import hashlib
import io
from pathlib import Path
import zipfile

WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def load_tables(path):
    """Read ZIP members without extracting or altering the professor's files."""
    data = Path(path).read_bytes()
    tables = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for product, prefix in [('P1', 't'), ('P2', 't2')]:
            tables[product] = {}
            for day in WEEKDAYS:
                basename = f'{prefix}_500_20_{day}.csv'
                matches = [n for n in archive.namelist() if Path(n).name == basename]
                if len(matches) != 1:
                    raise ValueError(f'처리시간표 누락/중복: {basename}')
                rows = list(csv.reader(io.StringIO(archive.read(matches[0]).decode('utf-8-sig'))))
                table = {}
                for row in rows[1:]:
                    if len(row) != 21:
                        raise ValueError(f'{basename}: 20공정이 필요합니다')
                    job, *times = map(int, row)
                    if job in table or any(v <= 0 for v in times):
                        raise ValueError(f'{basename}: 중복 Job/비양수 시간')
                    table[job] = times
                if set(table) != set(range(1, 501)):
                    raise ValueError(f'{basename}: Job 1..500 필요')
                tables[product][day] = table
    return tables, hashlib.sha256(data).hexdigest()


def validate_sequence(table, sequence, expected=None):
    if len(set(sequence)) != len(sequence) or any(j not in table for j in sequence):
        raise ValueError('Job 중복 또는 미등록 Job')
    if expected is not None and set(sequence) != set(expected):
        raise ValueError('Job 집합 불일치: 게임은 1..N을 사용합니다')
    if table:
        m = len(next(iter(table.values())))
        if not m or any(len(row) != m or any(v <= 0 for v in row) for row in table.values()):
            raise ValueError('공정 수 불일치/비양수 시간')


def makespan(table, sequence, *, details=False, validate=True):
    if validate:
        validate_sequence(table, sequence)
    if not sequence:
        return {'makespan': 0, 'completion': []} if details else 0
    end = [0] * len(table[sequence[0]])
    rows = []
    for job in sequence:
        left = 0
        for m, duration in enumerate(table[job]):
            left = end[m] = max(end[m], left) + duration
        if details:
            rows.append(end.copy())
    return {'makespan': end[-1], 'completion': rows} if details else end[-1]


def insertion_costs(table, sequence, job):
    """Forward/backward completion arrays: all insertion costs in O(n*m)."""
    n, m = len(sequence), len(table[job])
    forward = [[0] * m for _ in range(n + 1)]
    backward = [[0] * (m + 1) for _ in range(n + 1)]
    for i, j in enumerate(sequence):
        for k in range(m):
            forward[i+1][k] = max(forward[i][k], forward[i+1][k-1] if k else 0) + table[j][k]
    for i in range(n-1, -1, -1):
        for k in range(m-1, -1, -1):
            backward[i][k] = max(backward[i+1][k], backward[i][k+1]) + table[sequence[i]][k]
    costs = []
    for i in range(n+1):
        left, total = 0, 0
        for k in range(m):
            left = max(left, forward[i][k]) + table[job][k]
            total = max(total, left + backward[i][k])
        costs.append(total)
    return costs
