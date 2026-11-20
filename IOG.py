"""IOG 5.0 — load → forecast → plan → output.
사용자 선택은 수요모델과 할인 모드 두 가지뿐이고, 나머지는 계산 결과를 그대로 출력한다."""
import argparse
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import discount as dsc
import forecast as fc
import safety_stock as ssm
from demand.exogenous import fetch_sources, verify_network_connection
from load import actual_flow, load_market, load_status
from ordering import plan_supply
from report import instruction_rows, publish
from rules import MATERIALS, PRODUCTS, load_policy, load_rules, production_cost
from scheduling import load_tables, schedule
from settings.time import KST, MarketCalendar, build_context, date_range, parse_as_of, parse_date
from simulate import reconcile_ledger, simulate, summarize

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


def parse_args(argv):
    ap = argparse.ArgumentParser(description='IOG 5.0 Lean DSS')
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
            raw = input(f'   번호 선택 (Enter = 추천): ').strip()
        except EOFError:
            raw = ''
        if not raw:
            return default
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]
        print('   [입력 오류] 목록의 번호를 입력하세요.')


def print_backtest(product, bt):
    print(f'\n   [{product}] 백테스트 기준점 {len(bt["origins"])}개: {bt["origins"][0]} ~ {bt["origins"][-1]}')
    print(f'   {"모델":<28}{"학습일":>6}{"MAE":>10}{"RMSE":>10}{"MAPE":>8}{"Bias":>10}')
    for m, r in bt['models'].items():
        if r['status'] == 'ok':
            print(f'   {m:<28}{r["training_days"]:>6}{r["MAE"]:>10,.0f}{r["RMSE"]:>10,.0f}'
                  f'{r["MAPE"]:>7.2f}%{r["Bias"]:>10,.0f}')
        else:
            print(f'   {m:<28}{r["training_days"]:>6}  실패: {r["reason"][:70]}')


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


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    interactive = not args.yes
    as_of = parse_as_of(args.as_of)
    rules, policy = load_rules(PATHS['settings']), load_policy(PATHS['policy'])
    state = load_status(PATHS['status'])
    endgame = parse_date(PATHS['endgame'].read_text(encoding='utf-8').strip())
    print(f'IOG 5.0 · {state["meta"]["round_id"]} {state["meta"]["team"]} · 기준시각 {as_of:%Y-%m-%d %H:%M} KST')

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

    verify_network_connection()
    ctx = build_context(as_of=as_of, game_date=state['sys_today'], endgame_date=endgame,
                        next_week=args.week == 'next')
    days = date_range(state['plan_start'], endgame)
    input_end = min(ctx.plan_end, endgame)
    max_window = max(policy['forecast']['training_months'].values()) * fc.DAYS_PER_MONTH
    history_days = max_window + (policy['forecast']['backtest_weeks'] + 2) * 7
    calendar = MarketCalendar(as_of.date() - timedelta(days=history_days + EXOGENOUS_BUFFER_DAYS),
                              endgame + timedelta(days=7))
    if not calendar.source.endswith('/XKRX'):
        raise SystemExit(f'[중단] XKRX 거래일 달력을 쓸 수 없습니다 ({calendar.reason}). '
                         '평일 가정으로 대체하지 않습니다. exchange_calendars 설치를 확인하세요.')

    # ── load ──
    print('시세 수집 (yfinance) …', flush=True)
    observations, market_check = load_market(rules, calendar, as_of, history_days, state)
    print('외생변수 수집 …', flush=True)
    with tempfile.TemporaryDirectory(prefix='iog5_') as tmp:
        exogenous = fetch_sources(Path(tmp) / 'exogenous.json',
                                  start=(as_of.date() - timedelta(days=history_days + EXOGENOUS_BUFFER_DAYS)).isoformat(),
                                  end=as_of.date().isoformat())

    # ── forecast ──
    chosen_cli = dict(item.split('=', 1) for item in args.model)
    forecasts = {}
    print('\n[1] 수요예측 백테스트', flush=True)
    for p in PRODUCTS:
        models = fc.candidates(PATHS['profile'], p)
        bt = fc.backtest(observations[p], p, models, as_of, rules, calendar, policy, exogenous)
        print_backtest(p, bt)
        ok = [m for m, r in bt['models'].items() if r['status'] == 'ok']
        if p in chosen_cli:
            model = chosen_cli[p]
            if model not in ok:
                raise SystemExit(f'[중단] --model {p}={model}: 백테스트를 통과한 후보가 아닙니다 {ok}')
        else:
            model = ask(f'{p} 수요모델 선택', [(m, f'{m} (MAE {bt["models"][m]["MAE"]:,.0f})') for m in ok],
                        bt['recommended'], interactive)
        demand = fc.final_forecast(model, observations[p], p, as_of, days[0], endgame, rules, calendar,
                                   policy, exogenous)
        forecasts[p] = {'model': model, 'backtest': bt, 'demand': demand}
        print(f'   → {p}: {model}')

    # ── plan: 안전재고 ──
    residuals = {p: forecasts[p]['backtest']['models'][forecasts[p]['model']]['residuals'] for p in PRODUCTS}
    sigma = {p: ssm.forecast_sigma(list(residuals[p].values())) for p in PRODUCTS}
    rho = ssm.residual_correlation(residuals['P1'], residuals['P2'])
    ratio = policy['safety_stock']['endgame_residual_ratio']
    ss_fg = {p: ssm.fg_safety_stock(sigma[p], rules) for p in PRODUCTS}
    fg_t = {p: ssm.fg_targets(ss_fg[p], days, endgame, ratio, rules) for p in PRODUCTS}
    ss_m = ssm.material_safety_stock(sigma, rho, rules)
    mat_t = ssm.material_targets(ss_m, days, endgame, rules)
    print(f'\n[2] 안전재고 Z*={ssm.z_star(rules):.4f} · ' + ', '.join(f'{p} σ={sigma[p]:,.0f} SS*={ss_fg[p]:,}' for p in PRODUCTS)
          + ' · 자재 ' + ', '.join(f'{m} {v:,}' for m, v in ss_m.items()) + f' (ρ={rho:.3f})')

    # ── plan: 생산량 + 발주 ──
    demand = {p: forecasts[p]['demand'] for p in PRODUCTS}
    supply = plan_supply(days, demand, state['inventory'], state['pending_orders'], fg_t, mat_t, rules, calendar)
    print(f'[3] 발주 MILP {supply["rounds"]}회 · 신규 발주 {len(supply["orders"])}건'
          + (f' · 자재 도착 불가로 생산 상한 {len(supply["caps"])}건' if supply['caps'] else ''))

    # ── plan: 순서 ──
    tables, tables_sha = load_tables(PATHS['tables'], rules)
    schedules, cache = {}, {}
    print('[4] 생산 순서 (입력 구간: NEH→IG, 이후: NEH)', flush=True)
    for (p, d), jobs in sorted(supply['jobs'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if not jobs:
            continue
        full = d <= input_end
        key = (p, d.weekday(), jobs, full)
        if key not in cache:
            cache[key] = schedule(tables[p][d.weekday()], jobs, policy, full=full, label=f'{p}-{d.weekday()}-{jobs}')
            s = cache[key]
            print(f'   {d} {p} {jobs:>3} Jobs  ' + ' → '.join(f'{k} {v:,}' for k, v in s['stages'].items())
                  + f'  ({s["seconds"]:.1f}s)', flush=True)
        schedules[(p, d)] = cache[key]
    production = {k: {'jobs': len(s['sequence']), 'makespan': s['makespan']} for k, s in schedules.items()}

    # ── plan: 할인 ──
    orders = [*state['pending_orders'], *supply['orders']]
    elasticity = policy['discount']['elasticity']
    base_daily = simulate(days, state['inventory'], orders, production, demand, {}, rules, elasticity)
    mode = args.discount or ask('할인 모드 선택', [(m, dsc.MODE_LABELS[m]) for m in dsc.MODES], 'none', interactive)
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
    total = summarize(daily)

    warnings = []
    for (p, d), cap in sorted(supply['caps'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        warnings.append(f'{d} {p}: 자재가 제때 도착할 수 없어 생산을 {cap} Jobs로 제한')
    for r in daily:
        for p in PRODUCTS:
            if r[f'{p}_lost']:
                warnings.append(f'{r["date"]} {p}: 예상 결품 {r[f"{p}_lost"]:,}개')
    for row in state['planned_production']:
        ours = production.get((row['product'], row['date']), {'jobs': 0})['jobs']
        if row['jobs'] != ours:
            warnings.append(f'{row["date"]} {row["product"]}: 게임에 이미 입력된 계획 {row["jobs"]} Jobs → 이번 계획 {ours} Jobs')

    result = {
        'meta': {'run_id': f'{datetime.now(KST):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}', 'as_of': as_of,
                 'round_id': state['meta']['round_id'], 'team': state['meta']['team'],
                 'sys_today': state['sys_today'], 'snapshot_day': state['snapshot_day'],
                 'plan_start': days[0], 'input_end': input_end, 'endgame': endgame, 'discount_mode': mode,
                 'net_profit_to_date': float(state['sections']['LEDGER_SUMMARY']['values']['net_profit']),
                 'status_sha256': state['source']['sha256'], 'tables_sha256': tables_sha,
                 'calendar': calendar.to_dict()},
        'rules': rules, 'policy': policy, 'market_check': market_check,
        'forecast': forecasts,
        'safety': {'critical_ratio': ssm.critical_ratio(rules), 'z_star': ssm.z_star(rules),
                   'lead_days': rules['lead']['M2']['urgent'], 'sigma': sigma, 'rho': rho, 'fg': ss_fg,
                   'fg_targets': fg_t, 'material': ss_m, 'material_targets': mat_t},
        'state': {k: state[k] for k in ('inventory', 'pending_orders', 'planned_production')},
        'actuals': actual_flow(state),
        'production_days': {p: [d for d in days if ssm.production_allowed(p, d, rules, calendar)] for p in PRODUCTS},
        'supply': supply, 'schedules': schedules, 'discounts': rates,
        'daily': daily, 'summary': total, 'checks': checks, 'warnings': warnings,
    }
    run_dir = publish(PATHS['outputs'], result['meta']['run_id'], result)

    print(f'\n[5] 이번 입력분 ({days[0]} ~ {input_end})')
    for r in instruction_rows(result):
        if r['status'] != 'input':
            continue
        if r['kind'] == 'production':
            print(f'   {r["date"]} 생산 {r["target"]} {r["jobs"]:>3} Jobs  순서 {r["sequence"][:60]}…')
        elif r['kind'] == 'order':
            print(f'   {r["date"]} 발주 {r["target"]} {r["quantity"]:>10,}개 {r["mode"]:<6} 입고 {r["arrival"]}')
        else:
            print(f'   {r["date"]} 할인 {r["target"]} {r["discount"]:.0%} (전날 입력)')
    print(f'\n계획 구간 예상 손익 {total["profit"]:,.0f}원 · 예상 결품 {sum(total["lost_sales"].values()):,}개')
    for w in warnings:
        print(f'   ! {w}')
    print(f'\n산출물: {run_dir}')
    return run_dir


if __name__ == '__main__':
    main()
