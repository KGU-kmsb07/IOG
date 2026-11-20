"""생산 순서 — 20대 순열 플로우숍 Makespan 최소화: NEH → Iterated Greedy.

NEH : Nawaz, Enscore & Ham (1983), 삽입 평가는 Taillard (1990) 가속.
IG  : Ruiz & Stützle (2007) — 파괴(d개 제거) → 재삽입 → 삽입 지역탐색 → 온도 수용.
      T = τ · Σp / (n·m·10),  탐색시간 = ρ · n · m / 2 ms.
IG는 개선된 해만 최선으로 기록하므로 결과는 NEH보다 나빠지지 않는다.
"""
import csv
import hashlib
import io
import math
import random
import re
import time
import zipfile
from pathlib import Path

import numpy as np

# 교수님 제공 처리시간표 파일명 규칙: t_500_20_{요일}.csv = P1, t2_500_20_{요일}.csv = P2
TABLE_PREFIX = {'t': 'P1', 't2': 'P2'}
WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def load_tables(zip_path, rules):
    raw = Path(zip_path).read_bytes()
    tables = {p: {} for p in TABLE_PREFIX.values()}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for name in archive.namelist():
            m = re.fullmatch(r'(t2?)_\d+_\d+_(mon|tue|wed|thu|fri|sat|sun)\.csv', name)
            if not m:
                raise ValueError(f'처리시간표 ZIP에 알 수 없는 파일: {name}')
            rows = list(csv.reader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
            header = rows[0]
            if header != ['JobID'] + [f'M{k}' for k in range(1, rules['machines'] + 1)]:
                raise ValueError(f'{name}: 열 구성이 NUM_MACHINES={rules["machines"]}와 다릅니다')
            body = rows[1:]
            if [int(r[0]) for r in body] != list(range(1, len(body) + 1)):
                raise ValueError(f'{name}: JobID가 1부터 연속이 아닙니다')
            if len(body) < rules['max_jobs']:
                raise ValueError(f'{name}: Job이 {len(body)}개로 MAX_JOBS={rules["max_jobs"]}보다 적습니다')
            table = np.array([[int(v) for v in r[1:]] for r in body], dtype=np.int64)
            if (table <= 0).any():
                raise ValueError(f'{name}: 0 이하 처리시간이 있습니다')
            tables[TABLE_PREFIX[m[1]]][WEEKDAYS.index(m[2])] = table
    for p, by_day in tables.items():
        if sorted(by_day) != list(range(7)):
            raise ValueError(f'{p}: 7개 요일 처리시간표가 모두 필요합니다')
    return tables, hashlib.sha256(raw).hexdigest()


# ── Makespan 계산 (Taillard 가속) ────────────────────────────────────────────

def _heads(A):
    """e[i][j] = max(e[i-1][j], e[i][j-1]) + A[i][j]. 기계 열마다 max-plus 누적으로 벡터화."""
    k, m = A.shape
    e = np.empty((k, m), dtype=np.int64)
    prev = np.zeros(k, dtype=np.int64)
    for j in range(m):
        c = np.cumsum(A[:, j])
        e[:, j] = np.maximum.accumulate(prev - (c - A[:, j])) + c
        prev = e[:, j]
    return e


def _tails(A):
    return _heads(A[::-1, ::-1])[::-1, ::-1]


def makespan(P, seq):
    return int(_heads(P[list(seq)])[-1, -1]) if len(seq) else 0


def _best_insertion(P, seq, job):
    """job을 seq의 모든 위치에 넣었을 때 Makespan이 최소인 (위치, 값)."""
    p = P[job]
    if not seq:
        return 0, int(p.sum())
    A = P[seq]
    m = A.shape[1]
    E = np.vstack([np.zeros(m, dtype=np.int64), _heads(A)])
    Q = np.vstack([_tails(A), np.zeros(m, dtype=np.int64)])
    f = np.empty_like(E)
    f[:, 0] = E[:, 0] + p[0]
    for j in range(1, m):
        f[:, j] = np.maximum(f[:, j - 1], E[:, j]) + p[j]
    cm = (f + Q).max(axis=1)
    i = int(np.argmin(cm))
    return i, int(cm[i])


# ── NEH ──────────────────────────────────────────────────────────────────────

def neh(P, jobs):
    order = sorted(jobs, key=lambda j: (-int(P[j].sum()), j))
    seq = [order[0]]
    for j in order[1:]:
        i, _ = _best_insertion(P, seq, j)
        seq.insert(i, j)
    return seq, makespan(P, seq)


# ── Iterated Greedy ──────────────────────────────────────────────────────────

def _insertion_local_search(P, seq, c, rng, deadline):
    improved = True
    while improved and time.monotonic() < deadline:
        improved = False
        for job in rng.sample(seq, len(seq)):
            rest = [j for j in seq if j != job]
            i, c2 = _best_insertion(P, rest, job)
            if c2 < c:
                rest.insert(i, job)
                seq, c, improved = rest, c2, True
    return seq, c


def iterated_greedy(P, seq, destruction, temperature, seconds, rng):
    n, m = len(seq), P.shape[1]
    deadline = time.monotonic() + seconds
    T = temperature * int(P[seq].sum()) / (n * m * 10)
    cur, cur_c = _insertion_local_search(P, list(seq), makespan(P, seq), rng, deadline)
    best, best_c, iterations = cur, cur_c, 0
    d = min(destruction, n - 1)
    while d > 0 and time.monotonic() < deadline:
        partial = list(cur)
        removed = [partial.pop(rng.randrange(len(partial))) for _ in range(d)]
        for job in removed:
            i, _ = _best_insertion(P, partial, job)
            partial.insert(i, job)
        cand, cand_c = _insertion_local_search(P, partial, makespan(P, partial), rng, deadline)
        if cand_c < cur_c:
            cur, cur_c = cand, cand_c
            if cand_c < best_c:
                best, best_c = cand, cand_c
        elif rng.random() <= math.exp(-(cand_c - cur_c) / T):
            cur, cur_c = cand, cand_c
        iterations += 1
    return best, best_c, iterations


# ── 일별 스케줄 ──────────────────────────────────────────────────────────────

def schedule(P, n, policy, *, full, label):
    """Job 1..n의 순서. full=False면 NEH만(입력 구간 밖 참고용 추정)."""
    if n <= 0:
        raise ValueError('Job 수는 1 이상이어야 합니다')
    cfg = policy['scheduling']
    jobs = list(range(n))
    t0 = time.monotonic()
    seq, c = neh(P, jobs)
    stages = {'NEH': c}
    info = {}
    if full and n > 1:
        rng = random.Random(f'{cfg["seed"]}-{label}')
        ig_seconds = cfg['ig_time_rho_ms'] * n * P.shape[1] / 2 / 1000
        seq, c, iters = iterated_greedy(P, seq, cfg['ig_destruction'], cfg['ig_temperature'], ig_seconds, rng)
        stages['IG'] = c
        info['ig'] = {'iterations': iters, 'seconds': ig_seconds}
    if makespan(P, seq) != c or sorted(seq) != jobs:
        raise RuntimeError(f'{label}: 스케줄 검증 실패')
    return {'sequence': [j + 1 for j in seq], 'makespan': c, 'stages': stages,
            'method': ' → '.join(stages), 'seconds': time.monotonic() - t0, **info}
