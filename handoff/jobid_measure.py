"""JobID 1..n vs 500개 중 총처리시간 짧은 n개 — 같은 NEH→IG, 같은 시간으로 Makespan·인건비 비교.
usage: python jobid_measure.py IOG_ROOT 'P1:0:200,P2:6:62,...'  (제품:요일(월=0):Jobs)"""
import random
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from rules import load_policy, load_rules, production_cost  # noqa: E402
from scheduling import iterated_greedy, load_tables, makespan, neh  # noqa: E402

R = load_rules(root / "userinput/professor's files/IOG_program_setting.txt")
POL = load_policy(root / 'settings/policy.json')['scheduling']
T, _ = load_tables(root / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip", R)


def solve(P, jobs, label):
    seq, c = neh(P, jobs)
    secs = POL['ig_time_rho_ms'] * len(jobs) * P.shape[1] / 2 / 1000
    rng = random.Random(f'{POL["seed"]}-{label}')
    seq, c, _ = iterated_greedy(P, seq, POL['ig_destruction'], POL['ig_temperature'], secs, rng)
    assert makespan(P, seq) == c and len(set(seq)) == len(jobs)
    return c


print(f'{"케이스":<14}{"1..n":>8}{"짧은n":>8}{"인건비1..n":>14}{"인건비짧은n":>14}{"절감":>12}')
tot = 0
for item in sys.argv[2].split(','):
    p, wd, n = item.split(':')
    wd, n = int(wd), int(n)
    P = T[p][wd]
    base = solve(P, list(range(n)), f'{p}-{wd}-{n}-base')
    short = sorted(range(len(P)), key=lambda j: (int(P[j].sum()), j))[:n]
    pick = solve(P, short, f'{p}-{wd}-{n}-short')
    cb, cp = production_cost(p, base, R), production_cost(p, pick, R)
    lb, lp = cb['labor'] + cb['ext'], cp['labor'] + cp['ext']
    tot += lb - lp
    print(f'{p}-{"월화수목금토일"[wd]}-{n:<8}{base:>8,}{pick:>8,}{lb:>14,.0f}{lp:>14,.0f}{lb - lp:>12,.0f}')
print(f'합계 절감 {tot:,.0f}원')
