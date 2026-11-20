"""생산 순서 — 20대 순열 플로우숍 Makespan 최소화: NEH → Iterated Greedy.

NEH : Nawaz, Enscore & Ham (1983), 삽입 평가는 Taillard (1990) 가속.
IG  : Ruiz & Stützle (2007) — 파괴(d개 제거) → 재삽입 → 삽입 지역탐색 → 온도 수용.
      T = τ · Σp / (n·m·10). 종료는 원 논문의 시간 제한 대신, 인건비(⌊Makespan/100⌋시간)가 마지막으로 줄어든 뒤
      patience회 동안 더 줄지 않으면, 또는 인건비 시간이 하한(Taillard 1993)의 시간에 닿으면(더 줄 수 없음) 종료
      — CPU 부하와 무관하게 같은 결과. 상한이 없어도 끝난다: 절감마다 1시간 이상 줄고 하한 아래로는 못 내려간다.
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
from numba import njit

from rules import MAKESPAN_PER_HOUR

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


# ── Makespan 계산 (Taillard 가속, Numba) ─────────────────────────────────────
# 반복문을 Numba로 컴파일한다(IG 시간의 대부분). 정수 계산이라 값은 넘파이 구현과 같고,
# 난수·탐색 흐름은 파이썬에 남겨 결과(순서·Makespan)는 컴파일 전과 똑같다.

@njit(cache=True)
def _makespan_kernel(P, seq):
    m = P.shape[1]
    e = np.zeros(m, dtype=np.int64)
    for j in seq:
        e[0] += P[j, 0]
        for k in range(1, m):
            e[k] = max(e[k], e[k - 1]) + P[j, k]
    return e[m - 1]


@njit(cache=True)
def _insertion_kernel(P, seq, job):
    """E[i] = 앞 i개 Job의 기계별 완료시각, Q[i] = i번째부터 끝까지의 기계별 꼬리 시간 →
    i번째 자리에 넣었을 때 Makespan = max_k (f_k + Q[i][k]). 같은 값이면 앞 자리."""
    n, m = seq.shape[0], P.shape[1]
    E = np.zeros((n + 1, m), dtype=np.int64)
    for i in range(n):
        j = seq[i]
        E[i + 1, 0] = E[i, 0] + P[j, 0]
        for k in range(1, m):
            E[i + 1, k] = max(E[i + 1, k - 1], E[i, k]) + P[j, k]
    Q = np.zeros((n + 1, m), dtype=np.int64)
    for i in range(n - 1, -1, -1):
        j = seq[i]
        Q[i, m - 1] = Q[i + 1, m - 1] + P[j, m - 1]
        for k in range(m - 2, -1, -1):
            Q[i, k] = max(Q[i, k + 1], Q[i + 1, k]) + P[j, k]
    f = np.empty(m, dtype=np.int64)
    best_i, best = 0, np.int64(-1)
    for i in range(n + 1):
        f[0] = E[i, 0] + P[job, 0]
        c = f[0] + Q[i, 0]
        for k in range(1, m):
            f[k] = max(f[k - 1], E[i, k]) + P[job, k]
            c = max(c, f[k] + Q[i, k])
        if best < 0 or c < best:
            best_i, best = i, c
    return best_i, best


def makespan(P, seq):
    return int(_makespan_kernel(P, np.asarray(seq, dtype=np.int64))) if len(seq) else 0


def _best_insertion(P, seq, job):
    """job을 seq의 모든 위치에 넣었을 때 Makespan이 최소인 (위치, 값)."""
    i, c = _insertion_kernel(P, np.asarray(seq, dtype=np.int64), job)
    return int(i), int(c)


def lower_bound(P, jobs):
    """어떤 순서로도 이보다 짧을 수 없는 Makespan (Taillard 1993): 기계마다 (앞 공정 최소 + 그 기계 합 + 뒤 공정 최소),
    Job마다 전체 처리시간 중 최댓값."""
    A = P[list(jobs)]
    before = np.cumsum(A, axis=1) - A
    after = np.cumsum(A[:, ::-1], axis=1)[:, ::-1] - A
    return int(max((before.min(axis=0) + A.sum(axis=0) + after.min(axis=0)).max(), A.sum(axis=1).max()))


# ── NEH ──────────────────────────────────────────────────────────────────────

def neh(P, jobs):
    order = sorted(jobs, key=lambda j: (-int(P[j].sum()), j))
    seq = [order[0]]
    for j in order[1:]:
        i, _ = _best_insertion(P, seq, j)
        seq.insert(i, j)
    return seq, makespan(P, seq)


# ── Iterated Greedy ──────────────────────────────────────────────────────────

def _insertion_local_search(P, seq, c, rng):
    improved = True
    while improved:
        improved = False
        for job in rng.sample(seq, len(seq)):
            rest = [j for j in seq if j != job]
            i, c2 = _best_insertion(P, rest, job)
            if c2 < c:
                rest.insert(i, job)
                seq, c, improved = rest, c2, True
    return seq, c


def iterated_greedy(P, seq, destruction, temperature, patience, rng):
    n, m = len(seq), P.shape[1]
    T = temperature * int(P[seq].sum()) / (n * m * 10)
    cur, cur_c = _insertion_local_search(P, list(seq), makespan(P, seq), rng)
    best, best_c, iterations_done, last_saving = cur, cur_c, 0, 0
    floor_hours = lower_bound(P, seq) // MAKESPAN_PER_HOUR
    d = min(destruction, n - 1)
    while d > 0 and iterations_done - last_saving < patience and best_c // MAKESPAN_PER_HOUR > floor_hours:
        partial = list(cur)
        removed = [partial.pop(rng.randrange(len(partial))) for _ in range(d)]
        for job in removed:
            i, _ = _best_insertion(P, partial, job)
            partial.insert(i, job)
        cand, cand_c = _insertion_local_search(P, partial, makespan(P, partial), rng)
        if cand_c < cur_c:
            cur, cur_c = cand, cand_c
            if cand_c < best_c:
                if cand_c // MAKESPAN_PER_HOUR < best_c // MAKESPAN_PER_HOUR:   # 인건비 시간이 줄었다
                    last_saving = iterations_done + 1
                best, best_c = cand, cand_c
        elif rng.random() <= math.exp(-(cand_c - cur_c) / T):
            cur, cur_c = cand, cand_c
        iterations_done += 1
    return best, best_c, iterations_done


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
    info = {'lower_bound': lower_bound(P, jobs)}
    if full and n > 1:
        rng = random.Random(f'{cfg["seed"]}-{label}')
        seq, c, iters = iterated_greedy(P, seq, cfg['ig_destruction'], cfg['ig_temperature'], cfg['ig_patience'], rng)
        stages['IG'] = c
        info['ig'] = {'iterations': iters}
    if makespan(P, seq) != c or sorted(seq) != jobs:
        raise RuntimeError(f'{label}: 스케줄 검증 실패')
    return {'sequence': [j + 1 for j in seq], 'makespan': c, 'stages': stages,
            'method': ' → '.join(stages), 'seconds': time.monotonic() - t0, **info}
