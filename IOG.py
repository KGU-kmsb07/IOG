"""IOG 5.1.5 — load → forecast → plan → output.
사용자 선택은 수요모델과 할인 모드 두 가지뿐이고, 나머지는 계산 결과를 그대로 출력한다."""
import argparse
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import discount as dsc
import forecast as fc
import safety_stock as ssm
from demand.exogenous import fetch_sources, verify_network_connection
from load import actual_flow, load_market, load_status
from ordering import plan_supply
from report import entry_quantity, instruction_rows, publish
from rules import MATERIALS, PRODUCTS, load_policy, load_rules, production_cost
from scheduling import load_tables, schedule
from settings.time import KST, MarketCalendar, build_context, date_range, parse_as_of, parse_date
from simulate import ledger_daily, reconcile_ledger, simulate, summarize

ROOT = Path(__file__).resolve().parent
PATHS = {
    'settings': ROOT / "userinput/professor's files/IOG_program_setting.txt",
    'tables': ROOT / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip",
    'status': ROOT / 'userinput/IOG_gamedata/status_raw.txt',
    'endgame': ROOT / 'userinput/IOG_gamedata/endgame_date',
    'profile': ROOT / 'settings/demand_profile.json',
    'policy': ROOT / 'settings/policy.json',
    'outputs': ROOT / 'outputs',
}
# 외생변수 5일 수익률 창(6관측)과 FRED 공표 지연(최대 12일)을 덮는 수집 여유분
EXOGENOUS_BUFFER_DAYS = 30
# IG 반복이 이만큼 이어지면 경고만 남긴다(멈추지 않음)
IG_LONG_ITERATIONS = 400


def parse_args(argv):
    ap = argparse.ArgumentParser(description='IOG 5.1.5 Lean DSS')
    ap.add_argument('--as-of', help='기준시각 ISO (기본: 지금, KST)')
    ap.add_argument('--week', choices=('current', 'next'), default='next', help='입력 대상 주간 (기본: 다음 주)')
    ap.add_argument('--model', action='append', default=[], metavar='P=ID', help='수요모델 지정, 예: P1=timesfm+fx')
    ap.add_argument('--discount', choices=dsc.MODES, help='할인 모드')
    ap.add_argument('--yes', action='store_true', help='묻지 않고 추천값 사용')
    return ap.parse_args(argv)


def ask(question, options, default, interactive):
    """options: [(값, 설명)]. Enter = default."""
    if not interactive:
        return default
    print(f'\n▶ {question}')
    for i, (value, label) in enumerate(options, 1):
        print(f'   {i}) {label}' + ('  ← 추천' if value == default else ''))
    while True:
        try:
            raw = input('   번호 선택 (Enter = 추천): ').strip()
        except EOFError:
            raw = ''
        if not raw:
            return default
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]
        print('   [입력 오류] 목록의 번호를 입력하세요.')


def print_backtest(product, bt, arrows, log=print):
    log(f'\n   [{product}] 백테스트 기준점 {len(bt["origins"])}개: {bt["origins"][0]} ~ {bt["origins"][-1]}'
        '  · 7일 방향 = 다음 수요일 7개 예측, 전날 대비 ↑ 상승 ↓ 하락 → 보합')
    log(f'   {"모델":<28}{"학습일":>6}{"MAE":>10}{"RMSE":>10}{"MAPE":>8}{"Bias":>10}   7일 방향')
    for m, r in bt['models'].items():
        if r['status'] == 'ok':
            log(f'   {m:<28}{r["training_days"]:>6}{r["MAE"]:>10,.0f}{r["RMSE"]:>10,.0f}'
                f'{r["MAPE"]:>7.2f}%{r["Bias"]:>10,.0f}   '
                + ('(기준선: 어제 값 그대로, 선택 불가)' if m == fc.BASELINE else f'[{arrows.get(m, "")}]'))
        else:
            log(f'   {m:<28}{r["training_days"]:>6}  실패: {r["reason"][:70]}')


def unit_variable_cost(product, production, rules):
    """완제품 1개의 변동비 = BOM 자재 일반단가 + 계획상 평균 인건비(labor+ext)/개."""
    units = labor = 0
    for (p, d), plan in production.items():
        if p == product:
            c = production_cost(p, plan['makespan'], rules)
            units += plan['jobs'] * rules['items_per_job']
            labor += c['labor'] + c['ext']
    if not units:
        raise ValueError(f'{product} 생산 계획이 없어 할인 잔여가치(변동비)를 계산할 수 없습니다')
    material = sum(rules['bom'][product][m] * rules['unit_cost'][m]['normal'] for m in MATERIALS)
    return material + labor / units


def ask_training_months(policy, interactive):
    """모델 계열별 학습기간(개월)을 묻는다. Enter = policy.json 값, 이번 실행에만 적용.
    상한 34개월 = 1,020일(TimesFM이 보는 최대 1,024일 안쪽)."""
    months = dict(policy['forecast']['training_months'])
    if interactive:
        print('\n▶ 모델별 학습기간 (Enter = 기본값, 단위: 개월, 1~34)')
        for family, default in months.items():
            while True:
                try:
                    raw = input(f'   {family:<10} Enter={default}개월: ').strip()
                except EOFError:
                    raw = ''
                if not raw:
                    break
                if raw.isdigit() and 1 <= int(raw) <= 34:
                    months[family] = int(raw)
                    break
                print('   [입력 오류] 1~34 사이 숫자를 입력하세요.')
    return {**policy, 'forecast': {**policy['forecast'], 'training_months': months}}


def discount_notice(rates):
    """STATUS 원장에 팀이 넣은 할인이 있으면 알린다 — 그날 판매량은 할인 전 수요로 되돌려 계산한다."""
    days = ', '.join(f'{p} {d:%m/%d} {r:.0%}' for (p, d), r in sorted(rates.items(), key=lambda kv: (kv[0][1], kv[0][0])))
    return f'할인 감지: {days} → 그날 판매량을 할인 전 수요로 되돌려 계산합니다 (원장 대조는 할인가 기준)'


def history_days(policy):
    """학습창(가장 긴 모델) + 백테스트 주간 + 여유 2주 — 시세·외생변수를 이만큼 거슬러 받는다."""
    max_window = max(policy['forecast']['training_months'].values()) * fc.DAYS_PER_MONTH
    return max_window + (policy['forecast']['backtest_weeks'] + 2) * 7


def plan(state, as_of, endgame, rules, policy, calendar, observations, exogenous, tables, *,
         week='next', models=None, discount=None, interactive=False, multipliers=(1.0,), log=print):
    """상태(STATUS 또는 재현 테스트의 가상 상태) + 기준시각 → 예측·생산·발주·순서·할인 결정.
    state: sys_today, plan_start, inventory, pending_orders, planned_production. 실전(main)과 재현 테스트가 같이 쓴다."""
    models = models or {}
    ctx = build_context(as_of=as_of, game_date=state['sys_today'], endgame_date=endgame, next_week=week == 'next')
    # 롤링 호라이즌: 매 실행 지금 ~ 종료일 전체를 계산하고, 입력은 이번 입력분만(발주는 오늘, 생산은 입력 주간).
    days = date_range(state['plan_start'], endgame)
    input_end = min(ctx.plan_end, endgame)
    # 오늘 정산이 끝난 STATUS라도 자정 전이면 오늘 날짜로 발주가 들어간다(게임 기록: 정산 뒤 23시대 입력도 그날 발주)
    early = max(0, (state['plan_start'] - state['sys_today']).days)
    order_day = state['plan_start'] - timedelta(days=early)
    # 입력 주간 이전 날은 게임에 이미 입력이 끝나 바꿀 수 없다 — 입력값으로 고정
    locked = {(r['product'], r['date']): r['jobs'] for r in state['planned_production'] if r['date'] < ctx.plan_start}
    missing = [(p, d) for d in days if d < ctx.plan_start for p in PRODUCTS if (p, d) not in locked]
    if missing:
        raise SystemExit(f'[중단] 입력이 끝난 {missing[0][1]} {missing[0][0]} 생산계획이 STATUS(Planned)에 없습니다. '
                         '게임이 대신 계획했을 수 있어 추정하지 않습니다. STATUS를 확인하세요.')

    # ── forecast ──
    forecasts = {}
    log('\n[1] 수요예측 백테스트', flush=True)
    # AI 풀은 최종 예측(이 프로세스에서 모델 로딩) 전에 닫아 VRAM을 비운다
    # 제품별 스레드: 두 제품의 작업을 한꺼번에 풀에 넣는다(한 제품 결과를 기다리는 동안 다른 제품도 진행)
    with fc.cpu_pool() as cpu, fc.ai_pool() as ai, ThreadPoolExecutor(len(PRODUCTS)) as each:
        pools = {'cpu': cpu, 'ai': ai}
        backtests = dict(zip(PRODUCTS, each.map(
            lambda p: fc.backtest(observations[p], p, [*fc.candidates(PATHS['profile'], p), fc.BASELINE], as_of, rules, calendar,
                                  policy, exogenous, pools, progress=log), PRODUCTS)))
        # 모델을 고르기 전 참고용 — 후보마다 다음 7개 수요일의 예측 방향(결정에는 쓰지 않음)
        arrows = dict(zip(PRODUCTS, each.map(
            lambda p: fc.outlook(observations[p], p, [m for m, r in backtests[p]['models'].items()
                                                      if r['status'] == 'ok' and m != fc.BASELINE],
                                 as_of, rules, calendar, policy, exogenous, pools), PRODUCTS)))
    for p in PRODUCTS:
        bt = backtests[p]
        print_backtest(p, bt, arrows[p], log)
        ok = [m for m, r in bt['models'].items() if r['status'] == 'ok' and m != fc.BASELINE]
        if p in models:
            model = models[p]
            if model not in ok:
                raise SystemExit(f'[중단] --model {p}={model}: 백테스트를 통과한 후보가 아닙니다 {ok}')
        else:
            model = ask(f'{p} 수요모델 선택', [(m, f'{m} (MAPE {bt["models"][m]["MAPE"]:.2f}%) [{arrows[p][m]}]') for m in ok],
                        bt['recommended'], interactive)
        demand = fc.final_forecast(model, observations[p], p, as_of, days[0], days[-1], rules, calendar,
                                   policy, exogenous)
        forecasts[p] = {'model': model, 'backtest': bt, 'demand': demand, 'outlook': arrows[p]}
        log(f'   → {p}: {model}')

    # ── plan: 안전재고 ──
    residuals = {p: forecasts[p]['backtest']['models'][forecasts[p]['model']]['residuals'] for p in PRODUCTS}
    sigma = {p: ssm.forecast_sigma(list(residuals[p].values())) for p in PRODUCTS}
    rho = ssm.residual_correlation(residuals['P1'], residuals['P2'])
    ratio = policy['safety_stock']['endgame_residual_ratio']
    ss_fg = {p: ssm.fg_safety_stock(sigma[p], rules) for p in PRODUCTS}
    fg_t = {p: ssm.fg_targets(ss_fg[p], days, endgame, ratio, rules) for p in PRODUCTS}
    ss_m = ssm.material_safety_stock(sigma, rho, rules)
    mat_t = ssm.material_targets(ss_m, days, endgame, rules)
    log(f'\n[2] 안전재고 Z*={ssm.z_star(rules):.4f} · ' + ', '.join(f'{p} σ={sigma[p]:,.0f} SS*={ss_fg[p]:,}' for p in PRODUCTS)
        + ' · 자재 ' + ', '.join(f'{m} {v:,}' for m, v in ss_m.items()) + f' (ρ={rho:.3f})')

    # ── plan: 생산량 + 발주 (실행 계획은 ×1) + 보고서용 생산 안전재고 배수별 계획 ──
    # 생산은 입력 주간이 고정되고 발주는 매일 다시 고칠 수 있어, 배수는 완제품 SS*에만 건다(자재 SS는 그대로).
    # 배수별 생산·발주·손익(NEH 추정)과 입력 주간 순서(IG)를 모두 계산해 보고서 슬라이더로 비교한다. 터미널·CSV는 ×1.
    demand = {p: forecasts[p]['demand'] for p in PRODUCTS}
    elasticity = policy['discount']['elasticity']
    week_days = [d for d in days if ctx.plan_start <= d <= input_end]
    neh_makespan, options = {}, []
    for k in multipliers:
        ss_k = {p: ssm.scale_fg(ss_fg[p], k, rules) for p in PRODUCTS}
        fg_k = {p: ssm.fg_targets(ss_k[p], days, endgame, ratio, rules) for p in PRODUCTS}
        sup = plan_supply(days, demand, state['inventory'], state['pending_orders'], fg_k, mat_t, rules, calendar,
                          locked, early)
        prod = {}
        for (p, d), jobs in sup['jobs'].items():
            if jobs:
                key = (p, d.weekday(), jobs)
                if key not in neh_makespan:
                    neh_makespan[key] = schedule(tables[p][key[1]], jobs, policy, full=False, label='')['makespan']
                prod[(p, d)] = {'jobs': jobs, 'makespan': neh_makespan[key]}
        rows = simulate(days, state['inventory'], [*state['pending_orders'], *sup['orders']], prod, demand, {}, rules,
                        elasticity)
        options.append({'multiplier': k, 'ss': ss_k, 'fg_targets': fg_k, 'supply': sup, 'summary': summarize(rows),
                        'daily': [{key: r[key] for key in ('date', 'P1_close', 'P2_close', 'P1_lost', 'P2_lost')} for r in rows],
                        'week_ext': sum(r['ext'] for r in rows if r['date'] in week_days)})
    for o in options:
        o['overtime_extra'] = o['week_ext'] - options[0]['week_ext']
    ss_used, fg_t, supply = options[0]['ss'], options[0]['fg_targets'], options[0]['supply']
    log(f'[3] 발주 DP {supply["rounds"]}회 · 신규 발주 {len(supply["orders"])}건'
        + (f' · 자재 부족으로 생산 상한 {len(supply["caps"])}건' if supply['caps'] else '')
        + (f' · 입력 완료 생산일 {len({d for _, d in locked})}일 고정' if locked else ''))

    # ── plan: 순서 ──
    schedules, cache = {}, {}
    log('[4] 생산 순서 (입력 구간: NEH→IG, 이후: NEH)', flush=True)
    todo = [((p, d), (p, d.weekday(), jobs, d <= input_end))
            for (p, d), jobs in sorted(supply['jobs'].items(), key=lambda kv: (kv[0][1], kv[0][0])) if jobs]
    # 보고서 슬라이더용: 다른 배수의 입력 주간 순서도 IG로 (같은 요일·Job 수는 한 번만 계산)
    extra = [(o, (p, d), (p, d.weekday(), jobs, True)) for o in options[1:]
             for (p, d), jobs in o['supply']['jobs'].items() if jobs and d in week_days and (p, d) not in locked]
    with fc.cpu_pool() as pool:
        for key in [key for _, key in todo] + [key for _, _, key in extra]:
            if key not in cache:
                cache[key] = pool.submit(schedule, tables[key[0]][key[1]], key[2], policy, full=key[3],
                                         label=f'{key[0]}-{key[1]}-{key[2]}')
        printed = set()
        for (p, d), key in todo:
            schedules[(p, d)] = s = cache[key].result()
            if key not in printed:
                printed.add(key)
                log(f'   {d} {p} {key[2]:>3} Jobs  ' + ' → '.join(f'{k} {v:,}' for k, v in s['stages'].items())
                    + f'  ({s["seconds"]:.1f}s)', flush=True)
        for o in options:
            o['week_schedules'] = {k: v for k, v in schedules.items() if k[1] in week_days} if o is options[0] else {}
        for o, pd, key in extra:
            o['week_schedules'][pd] = cache[key].result()
    production = {k: {'jobs': len(s['sequence']), 'makespan': s['makespan']} for k, s in schedules.items()}

    # ── plan: 할인 ──
    orders = [*state['pending_orders'], *supply['orders']]
    base_daily = simulate(days, state['inventory'], orders, production, demand, {}, rules, elasticity)
    mode = discount or ask('할인 모드 선택', [(m, dsc.MODE_LABELS[m]) for m in dsc.MODES], 'none', interactive)
    rates = {}
    if mode != 'none':
        first = max(days[0], as_of.date() + timedelta(days=1))
        window = date_range(first, input_end if mode == 'optimize' else endgame)
        if not window:
            raise SystemExit(f'[중단] 할인 적용 가능한 날짜가 없습니다 (첫 적용일 {first})')
        before = [r for r in base_daily if r['date'] < first]
        opening = {p: (before[-1][f'{p}_close'] if before else state['inventory'][p]) for p in PRODUCTS}
        units = {(p, d): production.get((p, d), {'jobs': 0})['jobs'] * rules['items_per_job']
                 for p in PRODUCTS for d in window}
        base_close = {(p, r['date']): r[f'{p}_close'] for r in base_daily for p in PRODUCTS}
        floors = {(p, d): min(fg_t[p][d], base_close[(p, d)]) for p in PRODUCTS for d in window}
        if mode == 'optimize':
            terminal = {p: unit_variable_cost(p, production, rules) for p in PRODUCTS}
            targets = None
        else:
            terminal = {p: 0.0 for p in PRODUCTS}           # 게임 규칙: 종료 시 잔존가치 0
            targets = {p: fg_t[p][endgame] for p in PRODUCTS}
        rates = dsc.optimize(window, opening, units, {p: {d: demand[p][d] for d in window} for p in PRODUCTS},
                             rules, policy, terminal, floors, targets)
    daily = simulate(days, state['inventory'], orders, production, demand, rates, rules, elasticity)

    warnings = [discount_notice(state['discount_rates'])] if state.get('discount_rates') else []
    by_day = {r['date']: r for r in daily}
    ipj = rules['items_per_job']
    for (p, d), cap in sorted(supply['caps'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if (p, d) not in locked:
            warnings.append(f'{d} {p}: 자재가 제때 도착할 수 없어 생산을 {cap} Jobs로 제한')
            continue
        short = [m for m in MATERIALS if rules['bom'][p][m] and by_day[d][f'{m}_close'] < rules['bom'][p][m] * ipj]
        warnings.append(f'{d} {p}: 이미 입력된 {locked[(p, d)]} Jobs 중 {"·".join(short)} 부족으로 {cap} Jobs만 생산 예상 '
                        '(게임 부분 생산)')
        other = next(q for q in PRODUCTS if q != p)
        if 'M2' in short and locked.get((other, d)):
            warnings.append(f'{d}: P1·P2가 함께 쓰는 M2 부족 — 게임 규칙대로 두 제품에 똑같이 나눠 계산')
    for (p, d), s in schedules.items():
        if s.get('ig', {}).get('iterations', 0) >= IG_LONG_ITERATIONS:
            warnings.append(f'{d} {p}: 인건비 절감이 계속 나와 생산 순서 탐색이 {s["ig"]["iterations"]}회로 길어짐')
    for r in daily:
        for p in PRODUCTS:
            if r[f'{p}_lost']:
                warnings.append(f'{r["date"]} {p}: 예상 결품 {r[f"{p}_lost"]:,}개')
    for row in state['planned_production']:
        if (row['product'], row['date']) in locked:
            continue
        ours = production.get((row['product'], row['date']), {'jobs': 0})['jobs']
        if row['jobs'] != ours:
            warnings.append(f'{row["date"]} {row["product"]}: 게임에 이미 입력된 계획 {row["jobs"]} Jobs → 이번 계획 {ours} Jobs')
    for o in supply['orders']:
        entry = entry_quantity(o, state['pending_orders'])
        if o['date'] == order_day and entry != o['quantity']:
            warnings.append(f'{o["date"]} {o["material"]} {o["mode"]}: 오늘 이미 입력된 {entry - o["quantity"]:,}개가 있어 '
                            f'게임에는 합계 {entry:,}개를 입력 (다시 입력하면 덮어씀)')

    return {
        'days': days, 'input_end': input_end, 'order_day': order_day, 'discount_mode': mode, 'locked': locked,
        'forecast': forecasts,
        'safety': {'critical_ratio': ssm.critical_ratio(rules), 'z_star': ssm.z_star(rules),
                   'lead_days': rules['lead']['M2']['urgent'], 'sigma': sigma, 'rho': rho, 'fg': ss_used,
                   'fg_base': ss_fg, 'fg_multiplier': options[0]['multiplier'],
                   'fg_targets': fg_t, 'material': ss_m, 'material_targets': mat_t},
        'multipliers': [{key: o[key] for key in ('multiplier', 'ss', 'week_schedules', 'daily', 'summary', 'week_ext',
                                                       'overtime_extra')}
                        for o in options],
        'production_days': {p: [d for d in days if ssm.production_allowed(p, d, rules, calendar)] for p in PRODUCTS},
        'supply': supply, 'schedules': schedules, 'discounts': rates,
        'daily': daily, 'summary': summarize(daily), 'warnings': warnings,
    }


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    as_of = parse_as_of(args.as_of)
    rules = load_rules(PATHS['settings'])
    policy = ask_training_months(load_policy(PATHS['policy']), not args.yes)
    state = load_status(PATHS['status'], policy['discount']['elasticity'])
    endgame = parse_date(PATHS['endgame'].read_text(encoding='utf-8').strip())
    print(f'IOG 5.1.5 · {state["meta"]["round_id"]} {state["meta"]["team"]} · 기준시각 {as_of:%Y-%m-%d %H:%M} KST')

    if state['sys_today'] < as_of.date():
        raise SystemExit(f'[중단] STATUS의 sys_today({state["sys_today"]})가 기준일({as_of.date()})보다 과거입니다. '
                         '오늘자 STATUS를 다시 받아 status_raw.txt에 넣어 주세요.')
    if state['plan_start'] > endgame:
        raise SystemExit(f'[중단] 계획 시작일({state["plan_start"]})이 종료일({endgame}) 이후입니다.')

    checks = reconcile_ledger(state, rules)
    bad = [c for c in checks if not c['matched']]
    if bad:
        raise SystemExit(f'[중단] 게임 원장과 규칙 계산이 {len(bad)}건 불일치합니다. 첫 건: {bad[0]}')
    print(f'원장 대조 {len(checks)}건 전부 일치 (마지막 실적일 {state["snapshot_day"]})')
    if state['discount_rates']:
        print(discount_notice(state['discount_rates']))

    verify_network_connection()
    history = history_days(policy)
    calendar = MarketCalendar(as_of.date() - timedelta(days=history + EXOGENOUS_BUFFER_DAYS), endgame + timedelta(days=7))
    if not calendar.source.endswith('/XKRX'):
        raise SystemExit(f'[중단] XKRX 거래일 달력을 쓸 수 없습니다 ({calendar.reason}). '
                         '평일 가정으로 대체하지 않습니다. exchange_calendars 설치를 확인하세요.')

    # ── load ──
    print('시세 수집 (yfinance) …', flush=True)
    observations, market_check = load_market(rules, calendar, as_of, history, state)
    print('외생변수 수집 …', flush=True)
    with tempfile.TemporaryDirectory(prefix='iog5_') as tmp:
        exogenous = fetch_sources(Path(tmp) / 'exogenous.json',
                                  start=(as_of.date() - timedelta(days=history + EXOGENOUS_BUFFER_DAYS)).isoformat(),
                                  end=as_of.date().isoformat())
    tables, tables_sha = load_tables(PATHS['tables'], rules)

    out = plan(state, as_of, endgame, rules, policy, calendar, observations, exogenous, tables, week=args.week,
               models=dict(item.split('=', 1) for item in args.model), discount=args.discount,
               interactive=not args.yes, multipliers=ssm.FG_MULTIPLIERS)
    days, input_end, total = out['days'], out['input_end'], out['summary']
    result = {
        'meta': {'run_id': f'{datetime.now(KST):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}', 'as_of': as_of,
                 'round_id': state['meta']['round_id'], 'team': state['meta']['team'],
                 'sys_today': state['sys_today'], 'snapshot_day': state['snapshot_day'],
                 'plan_start': days[0], 'order_day': out['order_day'], 'input_end': input_end, 'horizon_end': days[-1],
                 'endgame': endgame,
                 'discount_mode': out['discount_mode'],
                 'net_profit_to_date': float(state['sections']['LEDGER_SUMMARY']['values']['net_profit']),
                 'status_sha256': state['source']['sha256'], 'tables_sha256': tables_sha,
                 'calendar': calendar.to_dict()},
        'rules': rules, 'policy': policy, 'market_check': market_check,
        'state': {k: state[k] for k in ('inventory', 'pending_orders', 'planned_production')},
        'actuals': actual_flow(state), 'actual_pnl': ledger_daily(state), 'checks': checks,
        **{k: out[k] for k in ('forecast', 'safety', 'multipliers', 'locked', 'production_days', 'supply', 'schedules',
                               'discounts', 'daily', 'summary', 'warnings')},
    }
    run_dir = publish(PATHS['outputs'], result['meta']['run_id'], result)

    print(f'\n[5] 이번 입력분 ({days[0]} ~ {input_end}) · 발주는 {out["order_day"]} 하루분만(지금 입력), '
          '이후 발주는 그날 다시 실행해 확정')
    for r in instruction_rows(result):
        if r['status'] == 'locked' and r['kind'] == 'production':     # 오늘부터 보이게 — 이미 입력된 날은 표시만
            entered = result['locked'][(r['target'], r['date'])]
            print(f'   {r["date"]} 생산 {r["target"]} {entered:>3} Jobs  (게임에 입력 완료 · 바꾸지 않음'
                  + (f', 자재 부족으로 {r["jobs"]} Jobs만 생산 예상)' if r['jobs'] != entered else ')'))
            continue
        if r['status'] != 'input':
            continue
        if r['kind'] == 'production':
            print(f'   {r["date"]} 생산 {r["target"]} {r["jobs"]:>3} Jobs  순서 {r["sequence"][:60]}…')
        elif r['kind'] == 'order':
            print(f'   {r["date"]} 발주 {r["target"]} {r["quantity"]:>10,}개 {r["mode"]:<6} 입고 {r["arrival"]}')
        else:
            print(f'   {r["date"]} 할인 {r["target"]} {r["discount"]:.0%} (전날 입력)')
    print(f'\n계획 구간 예상 손익 {total["profit"]:,.0f}원 · 예상 결품 {sum(total["lost_sales"].values()):,}개')
    for w in out['warnings']:
        print(f'   ! {w}')
    print(f'\n산출물: {run_dir}')
    return run_dir


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # 어느 단계든 실패했을 때 인터넷이 끊겨 있으면 그 탓으로 보고 한 줄만 띄우고 끈다. 다른 오류는 그대로 보여 준다.
        try:
            verify_network_connection()
        except ConnectionError:
            raise SystemExit('[중단] 인터넷 연결 안됨 — 연결을 확인한 뒤 다시 실행하세요.') from None
        raise
