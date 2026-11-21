"""재현 테스트 — 라운드 첫날부터 이 프로그램이 직접 운영했다면 결과가 어땠을지.

실전과 같은 엔진(IOG.plan)을 그 시점의 가상 상태로 그대로 기동한다. 운영 방식은 실제 게임과 같게:
  - 라운드 전날 토요일 23:59: 첫 주(일~토) 생산 확정
  - 매일 18:00(20시 정산 전): 프로그램 전체 실행 → 그날 발주만 입력, (할인 모드면) 다음 날 할인율 입력
  - 토요일 18:00 실행: 다음 주 생산 확정
  - 수요모델은 매 실행 백테스트 추천(그 시점까지 알 수 있던 데이터만), 결과는 실제 수요 + 게임 규칙(부분 생산 포함)
실적이 있는 마지막 날 이후 ~ 종료일은 같은 엔진의 예측 수요로 이어 계산해, 프로그램 상태와 실제 상태에서 각각 종료일까지의
누적 손익을 같은 조건으로 비교한다(게임이 끝나 실적이 종료일까지 쌓이면 이어 계산 없이 전 기간이 실적 재현).
usage: python replay.py OUT_JSON [--discount none|optimize]
"""
import argparse
import json
import sys
import tempfile
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import IOG  # noqa: E402
import forecast as fc  # noqa: E402
from demand.exogenous import fetch_sources  # noqa: E402
from load import load_market, load_status  # noqa: E402
from rules import MATERIALS, PRODUCTS, _read_settings, load_policy, load_rules  # noqa: E402
from scheduling import load_tables, schedule  # noqa: E402
from settings.time import KST, MarketCalendar, date_range, parse_date  # noqa: E402
from simulate import ledger_daily, simulate  # noqa: E402

KEYS = ('revenue', 'purchase', 'ordering', 'setup', 'labor', 'ext', 'job_change', 'fg_holding', 'material_holding',
        'stockout', 'expense', 'profit')


def at(day, hour, minute=0):
    return datetime.combine(day, dtime(hour, minute), tzinfo=KST)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--discount', choices=('none', 'optimize'), default='none')
    args = ap.parse_args()
    t0 = time.monotonic()
    R, POL = load_rules(IOG.PATHS['settings']), load_policy(IOG.PATHS['policy'])
    STATE = load_status(IOG.PATHS['status'], POL['discount']['elasticity'])
    endgame = parse_date(IOG.PATHS['endgame'].read_text(encoding='utf-8').strip())
    init = _read_settings(IOG.PATHS['settings'])
    first_day, last_day = min(r['date'] for r in STATE['ledger']), STATE['snapshot_day']

    # 시세·외생변수는 한 번 받아 두고, 엔진이 매 실행 그 시점까지 알 수 있던 값만 쓴다(available_at 필터)
    now = datetime.now(KST)
    history = IOG.history_days(POL) + (now.date() - first_day).days + 1
    since = now.date() - timedelta(days=history + IOG.EXOGENOUS_BUFFER_DAYS)
    calendar = MarketCalendar(since, endgame + timedelta(days=7))
    obs, _ = load_market(R, calendar, now, history, STATE)
    with tempfile.TemporaryDirectory() as tmp:
        exo = fetch_sources(Path(tmp) / 'exogenous.json', start=since.isoformat(), end=now.date().isoformat())
    tables, _ = load_tables(IOG.PATHS['tables'], R)
    actual = {p: {d: STATE['realized_demand'][p].get(d, 0) for d in date_range(first_day, last_day)} for p in PRODUCTS}
    elasticity = POL['discount']['elasticity']

    inventory = {**{m: int(init[f'{m}_INIT']) for m in MATERIALS}, **{p: 0 for p in PRODUCTS}}
    pending, decided, rates, days, log = [], {}, {}, [], []
    quiet = lambda *a, **k: None

    def run(as_of, game_day, plan_start):
        state = {'sys_today': game_day, 'plan_start': plan_start, 'inventory': dict(inventory),
                 'pending_orders': [o for o in pending if o['arrival'] >= plan_start],
                 'planned_production': [{'product': p, 'date': d, 'jobs': j} for (p, d), j in decided.items()
                                        if d >= plan_start]}
        return IOG.plan(state, as_of, endgame, R, POL, calendar, obs, exo, tables, discount=args.discount, log=quiet)

    def decide_week(out, sunday):
        for d in date_range(sunday, min(sunday + timedelta(days=6), endgame)):
            for p in PRODUCTS:
                decided[(p, d)] = out['supply']['jobs'][(p, d)]

    # 라운드 전날 토요일 23:59: 첫 주 생산 확정
    eve = first_day - timedelta(days=1)
    out = run(at(eve, 23, 59), eve, first_day)
    decide_week(out, first_day)
    log.append({'run': str(eve), 'models': {p: out['forecast'][p]['model'] for p in PRODUCTS}})

    for d in date_range(first_day, last_day):
        out = run(at(d, 18), d, d)
        today = [{'material': o['material'], 'mode': o['mode'], 'order_date': d, 'arrival': o['arrival'],
                  'quantity': o['quantity']} for o in out['supply']['orders'] if o['date'] == d]
        pending += today
        for p in PRODUCTS:                       # 할인은 전날 입력 → 다음 날 적용
            if out['discounts'].get((p, d + timedelta(days=1))):
                rates[(p, d + timedelta(days=1))] = out['discounts'][(p, d + timedelta(days=1))]
        if d.weekday() == 5:
            decide_week(out, d + timedelta(days=1))
        before = dict(inventory)
        production = {(p, d): {'jobs': decided[(p, d)], 'makespan': 0} for p in PRODUCTS}
        row = simulate([d], inventory, pending, production, {p: {d: actual[p][d]} for p in PRODUCTS},
                       {k: v for k, v in rates.items() if k[1] == d}, R, elasticity)[0]
        inventory = {k: row[f'{k}_close'] for k in (*PRODUCTS, *MATERIALS)}
        days.append({'date': d, 'before': before, 'produced': {p: row[f'{p}_jobs'] for p in PRODUCTS}})
        log.append({'run': str(d), 'models': {p: out['forecast'][p]['model'] for p in PRODUCTS},
                    'orders': [(o['material'], o['mode'], o['quantity'], str(o['arrival'])) for o in today],
                    'planned': {p: decided[(p, d)] for p in PRODUCTS}, 'produced': days[-1]['produced']})
        print(f'{d} 모델 {out["forecast"]["P1"]["model"]}/{out["forecast"]["P2"]["model"]}  '
              f'P1 {decided[("P1", d)]}→{row["P1_jobs"]}  P2 {decided[("P2", d)]}→{row["P2_jobs"]}  '
              f'발주 {[(o["material"], o["mode"], o["quantity"]) for o in today]}  ({time.monotonic() - t0:.0f}s)',
              flush=True)

    # 생산 순서는 결정(생산량·발주)에 영향이 없으므로 끝에 모아 병렬로 — 실제 생산된 Job 수 기준
    keys = {(p, x['date'].weekday(), x['produced'][p]) for x in days for p in PRODUCTS if x['produced'][p]}
    with fc.cpu_pool() as pool:
        futures = {k: pool.submit(schedule, tables[k[0]][k[1]], k[2], POL, full=True, label=f'{k[0]}-{k[1]}-{k[2]}')
                   for k in keys}
        makespan = {k: f.result()['makespan'] for k, f in futures.items()}
    rows = []
    for x in days:
        d = x['date']
        production = {(p, d): {'jobs': decided[(p, d)],
                               'makespan': makespan.get((p, d.weekday(), x['produced'][p]), 0)} for p in PRODUCTS}
        row = simulate([d], x['before'], pending, production, {p: {d: actual[p][d]} for p in PRODUCTS},
                       {k: v for k, v in rates.items() if k[1] == d}, R, elasticity)[0]
        assert all(row[f'{p}_jobs'] == x['produced'][p] for p in PRODUCTS)
        rows.append(row)

    real = ledger_daily(STATE)
    total = {k: sum(r[k] for r in rows) for k in KEYS}
    real_total = {k: sum(r[k] for r in real) for k in KEYS}
    unit = {m: R['unit_cost'][m]['normal'] for m in MATERIALS}
    value = lambda inv: sum(inv[m] * unit[m] for m in MATERIALS)  # 마감 자재를 일반 단가로 환산(참고)
    real_end = {k: STATE['inventory'][k] for k in (*PRODUCTS, *MATERIALS)}
    rest = None
    if last_day < endgame:   # 실적이 없는 남은 날: 두 상태 모두 같은 엔진·같은 예측 수요로 종료일까지
        nxt = last_day + timedelta(days=1)
        ours = run(at(nxt, 18), nxt, nxt)['summary']['profit']
        real_state = {k: STATE[k] for k in ('sys_today', 'plan_start', 'inventory', 'pending_orders', 'planned_production')}
        theirs = IOG.plan(real_state, at(nxt, 18), endgame, R, POL, calendar, obs, exo, tables, discount=args.discount,
                          log=quiet)['summary']['profit']
        rest = {'from': str(nxt), 'to': str(endgame), 'cf_rest': ours, 'actual_rest': theirs,
                'cf_to_end': total['profit'] + ours, 'actual_to_end': real_total['profit'] + theirs}
    out = {'discount': args.discount, 'period': [str(first_day), str(last_day)], 'seconds': time.monotonic() - t0,
           'cf_total': total, 'actual_total': real_total,
           'cf_lost': {p: sum(r[f'{p}_lost'] for r in rows) for p in PRODUCTS},
           'cf_end_inventory': inventory, 'actual_end_inventory': real_end,
           'cf_end_material_value': value(inventory), 'actual_end_material_value': value(real_end),
           'to_endgame': rest,
           'cf_unpaid_orders': [(o['material'], o['mode'], o['quantity'], str(o['arrival'])) for o in pending
                                if o['arrival'] > last_day],
           'cf_daily': [{k: (str(v) if k == 'date' else v) for k, v in r.items()} for r in rows], 'log': log}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding='utf-8')

    print(f'\n재현 {first_day} ~ {last_day} · 할인 {args.discount} · {out["seconds"] / 60:.0f}분')
    print(f'{"항목":<18}{"실제 운영":>16}{"프로그램 운영":>16}{"차이":>16}')
    for k in KEYS:
        print(f'{k:<18}{real_total[k]:>16,.0f}{total[k]:>16,.0f}{total[k] - real_total[k]:>+16,.0f}')
    print(f'마감 재고  실제 {real_end}\n           프로그램 {inventory}')
    print(f'마감 자재 가치(일반 단가)  실제 {out["actual_end_material_value"]:,.0f} · 프로그램 {out["cf_end_material_value"]:,.0f}')
    print(f'구간 밖 도착 예정(미청구) 발주 {out["cf_unpaid_orders"]}')
    if rest:
        print(f'\n종료일까지 이어 계산 ({rest["from"]} ~ {rest["to"]}: 실적이 없어 같은 엔진의 예측 수요로, 두 상태 같은 조건)')
        print(f'{"":<18}{"실제 상태에서":>16}{"프로그램 상태에서":>16}{"차이":>16}')
        print(f'{"남은 기간 예상":<18}{rest["actual_rest"]:>16,.0f}{rest["cf_rest"]:>16,.0f}{rest["cf_rest"] - rest["actual_rest"]:>+16,.0f}')
        print(f'{"종료일 누적 예상":<18}{rest["actual_to_end"]:>16,.0f}{rest["cf_to_end"]:>16,.0f}'
              f'{rest["cf_to_end"] - rest["actual_to_end"]:>+16,.0f}')


if __name__ == '__main__':
    main()
