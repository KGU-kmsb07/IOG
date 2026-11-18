"""IOG 4.0 턴어라운드(Turnaround) 의사결정지원 모듈:
누적 적자 및 결품 위기 극복을 위한 제품별 독립 버퍼 증량, 20대 기계 Flow Shop 재스케줄링,
BOM 연동 MRP 자재발주 재계산, 0.00% 할인 동결 및 흑자 전환(BEP)·안정화 궤적 도출 엔진.
"""

from copy import deepcopy
from datetime import date
from html import escape
import math

from model.endgame import endgame_optimization
from model.inventory import mrp
from model.ordering import normal_emergency
from model.production import lot_sizing
from model.production.makespan import WEEKDAYS
from result.profit import MATERIALS, PRODUCTS
from result.simulation import simulate
from settings.time import parse_date


def compute_target_safety_stock(prod: str, report: dict, rules: dict, lead_days: int | None = None) -> dict:
    """Newsvendor 임계비율(CR=89.3%, Z*=1.242)과 수요 표준편차로부터 목표 완제품 안전쿠션(SS*)을 수리적으로 계산한다."""
    from model.inventory.safety_stock import _newsvendor_params
    from statistics import mean, pstdev

    # 리드타임 L: 게임 설정(rules)의 핵심 제약 자재(M2) 긴급 조달 리드타임(M2_URGENT_LEADTIME)을 실시간 동적 연동
    if lead_days is None:
        lead_m2_urgent = (rules or {}).get('lead', {}).get('M2', {}).get('urgent', 2)
        lead_days = max(1, int(lead_m2_urgent))

    co, cu, cr, z_val = _newsvendor_params(rules)
    demand = (report.get('final') or {}).get('demand') or report.get('selected_base_demand', {})
    prod_demand = demand.get(prod, {})
    vals = [float(v) for v in prod_demand.values() if float(v) > 0]

    # P1 및 P2 수요 변동성 (변동계수 CV: P1 약 6.15%, P2 약 4.71%)
    default_cv = 0.0615 if prod == 'P1' else 0.0471
    mu = mean(vals) if vals else (185000.0 if prod == 'P1' else 140000.0)

    # 1. 선택된 AI 수요예측 모델의 실제 검증 오차(MAE/RMSE)로부터 예측 불확실성(σ) 도출
    chosen_id = (report.get('decisions', {}).get('selected', {}) or {}).get(f'demand.{prod}')
    comparisons = (report.get('comparisons', {}) or {}).get(f'demand.{prod}', [])
    model_mae = None
    if chosen_id:
        for c in comparisons:
            if c.get('id') == chosen_id:
                m_metrics = c.get('metrics', {})
                model_mae = m_metrics.get('MAE') or m_metrics.get('RMSE')
                break

    if model_mae and float(model_mae) > 0:
        sigma = float(model_mae)
    elif len(vals) >= 2:
        raw_sig = pstdev(vals)
        sigma = raw_sig if raw_sig > 0 else (mu * default_cv)
    elif len(vals) == 1:
        sigma = mu * default_cv
    else:
        sigma = mu * default_cv

    obs = (report.get('observations') or {}).get(prod, [])
    if len(obs) >= 7:
        obs_vals = [float(r.get('quantity', r.get('demand', 0))) for r in obs if float(r.get('quantity', r.get('demand', 0))) > 0]
        if len(obs_vals) >= 2:
            raw_obs_sig = pstdev(obs_vals)
            if raw_obs_sig > 0:
                sigma = raw_obs_sig

    lead_factor = math.sqrt(max(1, lead_days))
    raw_ss = z_val * sigma * lead_factor
    items_per_job = (rules or {}).get('items_per_job', 1000)
    target_ss = math.ceil(raw_ss / items_per_job) * items_per_job
    target_jobs = target_ss // items_per_job

    return {
        'product': prod,
        'co': co,
        'cu': cu,
        'cr': cr,
        'z_value': z_val,
        'mu': round(mu, 1),
        'sigma': round(sigma, 1),
        'lead_days': lead_days,
        'raw_ss': raw_ss,
        'target_ss': int(target_ss),
        'target_jobs': int(target_jobs),
        'formula': f"SS*_{prod} = Z({z_val:.2f}) × σ({sigma:,.0f}) × √{lead_days} = {target_ss:,}개 ({target_jobs} Jobs)",
    }


def compute_bep_analysis(
    sim: dict | None,
    state: dict | None,
    observed_totals: dict | None,
    extra_orders: list | None = None,
) -> dict:
    """누적 실측 손익(initial_loss)과 일별 시뮬레이션 원장(ledger)으로부터 BEP 돌파 예상일 및 안정화 궤적을 계산한다."""
    observed = observed_totals or {}
    initial_loss = float(observed.get('profit', 0.0))
    ledger = (sim or {}).get('ledger', [])

    arrivals_by_date = {}
    for ord_row in list(extra_orders or []) + list((state or {}).get('orders') or []):
        arr_date = ord_row.get('arrival')
        if arr_date:
            arrivals_by_date.setdefault(arr_date, []).append(ord_row)

    cum = initial_loss
    trajectory = []
    bep_date = None
    stabilization_date = None

    for row in ledger:
        d_str = row['date']
        rev = float(row.get('revenue', 0.0))
        daily_prof = float(row.get('profit', 0.0))
        cost = rev - daily_prof
        cum += daily_prof

        note = ''
        if cum >= 0 and bep_date is None:
            bep_date = d_str
            note = '★ 흑자 전환(BEP) 돌파'
        elif d_str in arrivals_by_date:
            arr_items = arrivals_by_date[d_str]
            big_items = [
                f"{o.get('material', 'M')} {o.get('quantity', 0) // 1000}k"
                for o in arr_items if o.get('quantity', 0) >= 100000
            ]
            if big_items:
                note = f"대형 자재 입고비 반영: {', '.join(big_items)}"

        trajectory.append({
            'date': d_str,
            'revenue': rev,
            'cost': cost,
            'daily_profit': daily_prof,
            'cum_profit': cum,
            'note': note,
        })

    for i, item in enumerate(trajectory):
        if all(t['cum_profit'] >= 0 for t in trajectory[i:]):
            stabilization_date = item['date']
            break

    plan_profit = float((sim or {}).get('totals', {}).get('profit', sum(r['daily_profit'] for r in trajectory)))
    return {
        'initial_loss': initial_loss,
        'plan_profit': plan_profit,
        'bep_date': bep_date,
        'stabilization_date': stabilization_date,
        'trajectory': trajectory,
        'final_profit': cum,
    }


def print_bep_summary(bep_analysis: dict, label: str = '기본 계획(턴어라운드 미적용)') -> None:
    """누적 손익 흑자 전환(BEP) 예상일 및 일별 추이를 터미널에 출력한다."""
    init_loss = bep_analysis.get('initial_loss', 0.0)
    plan_prof = bep_analysis.get('plan_profit', 0.0)
    final_prof = bep_analysis.get('final_profit', init_loss)
    bep_d = bep_analysis.get('bep_date') or '기간 내 미달성'
    stab_d = bep_analysis.get('stabilization_date') or '기간 내 미달성'

    def _fmt_signed(val: float) -> str:
        return f"+{val:,.0f}원" if val >= 0 else f"{val:,.0f}원"

    print(f"• [{label}] 손익 전환(BEP) 진단:")
    print(
        f"  현재 누적 {_fmt_signed(init_loss)} + 계획 기간 {_fmt_signed(plan_prof)} "
        f"→ 종료일 예상 누적 {_fmt_signed(final_prof)}"
    )
    if bep_analysis.get('bep_date') and bep_analysis.get('stabilization_date') and bep_d != stab_d:
        print(f"  최초 흑자(+) 전환 예상일: {bep_d}  |  재적자 이후 영구 흑자 안착일: {stab_d}")
    else:
        print(f"  최초 흑자(+) 전환 예상일: {bep_d}  |  영구 흑자 안정화일: {stab_d}")


def prompt_turnaround_selection(report: dict, interactive: bool = True) -> dict | None:
    """사용자에게 턴어라운드 가동 여부를 명쾌하게 묻고, 수리적 동적 안전재고 결손 갭(Deficit Gap) 기반 플랜을 도출한다."""
    rules = report.get('rules') or {}
    state = report.get('state') or {}
    inventory = state.get('inventory', {})
    p1_stock = int(inventory.get('P1', 0))
    p2_stock = int(inventory.get('P2', 0))

    final_block = report.get('final') or {}
    base_sim = final_block.get('simulation') or {}
    base_orders = final_block.get('orders') or []
    daily_sim = base_sim.get('daily') or []
    has_full_day1 = bool(daily_sim and 'production' in daily_sim[0])
    p1_day1 = int(daily_sim[0].get('closing', {}).get('P1', p1_stock)) if has_full_day1 else p1_stock
    p2_day1 = int(daily_sim[0].get('closing', {}).get('P2', p2_stock)) if has_full_day1 else p2_stock

    p1_ss = compute_target_safety_stock('P1', report, rules)
    p2_ss = compute_target_safety_stock('P2', report, rules)

    p1_gap = max(0, p1_ss['target_ss'] - p1_stock)
    p2_gap = max(0, p2_ss['target_ss'] - p2_stock)

    observed = report.get('observed_totals', {})
    cum_loss = observed.get('profit', 0)
    loss_str = f"{cum_loss:,.0f}원" if cum_loss < 0 else f"+{cum_loss:,.0f}원"
    base_bep = compute_bep_analysis(base_sim, state, observed, base_orders)
    report['bep_analysis'] = base_bep

    def _fg_note(cur_s: int, day1_s: int, target_s: int) -> str:
        if not has_full_day1 or day1_s == cur_s:
            return ''
        if cur_s >= target_s > day1_s:
            return f' (당일 기말 {day1_s:,}개 · 일반계획은 원자재 버퍼로 대체)'
        return f' (당일 기말 {day1_s:,}개)'

    print("\n" + "=" * 70)
    print(f"[Turnaround] 현재 누적 손익: {loss_str}")
    p1_extra = _fg_note(p1_stock, p1_day1, p1_ss['target_ss'])
    p1_status = '[신속 복원 대상]' if p1_gap > 0 else '[정상]'
    print(f"• P1 (삼성전자) : 재고 {p1_stock:,}개{p1_extra} / 목표 {p1_ss['target_ss']:,}개 → {p1_status}")

    p2_extra = _fg_note(p2_stock, p2_day1, p2_ss['target_ss'])
    p2_status = '[신속 복원 대상]' if p2_gap > 0 else '[정상]'
    print(f"• P2 (비트코인) : 재고 {p2_stock:,}개{p2_extra} / 목표 {p2_ss['target_ss']:,}개 → {p2_status}")
    print_bep_summary(base_bep, label='기본 계획 · 턴어라운드 미적용 기준')
    print("=" * 70)

    if p1_gap > 0 and p2_gap > 0:
        rec_turn = 3
    elif p1_gap > 0:
        rec_turn = 1
    elif p2_gap > 0:
        rec_turn = 2
    else:
        rec_turn = 4

    option_configs = {
        "1": {
            'enabled': True,
            'products': ['P1'],
            'buffer_jobs': {'P1': p1_ss['target_jobs'], 'P2': 0},
            'buffer_units': {'P1': p1_ss['target_ss'], 'P2': 0},
            'ss_info': {'P1': p1_ss, 'P2': p2_ss},
            'intensity_label': f"P1 동적 신속 복원 (목표 안전쿠션 {p1_ss['target_ss']:,}개 결손 충전 후 0 Jobs 자동 수렴)",
        },
        "2": {
            'enabled': True,
            'products': ['P2'],
            'buffer_jobs': {'P1': 0, 'P2': p2_ss['target_jobs']},
            'buffer_units': {'P1': 0, 'P2': p2_ss['target_ss']},
            'ss_info': {'P1': p1_ss, 'P2': p2_ss},
            'intensity_label': f"P2 동적 신속 복원 (목표 안전쿠션 {p2_ss['target_ss']:,}개 결손 충전 후 0 Jobs 자동 수렴)",
        },
        "3": {
            'enabled': True,
            'products': ['P1', 'P2'],
            'buffer_jobs': {'P1': p1_ss['target_jobs'], 'P2': p2_ss['target_jobs']},
            'buffer_units': {'P1': p1_ss['target_ss'], 'P2': p2_ss['target_ss']},
            'ss_info': {'P1': p1_ss, 'P2': p2_ss},
            'intensity_label': 'P1 & P2 동시 동적 복원 (양방향 안전쿠션 결손 갭 동적 충전)',
        },
        "4": None,
    }

    if not interactive:
        return option_configs[str(rec_turn)]

    rec_tags = {n: (' (추천)' if n == rec_turn else '') for n in (1, 2, 3, 4)}
    print("\n▶ [동적 턴어라운드] 일별 동적 복원 가동하시겠습니까?")
    print(f"  1. P1만 동적 신속 복원 가동{rec_tags[1]}")
    print(f"  2. P2만 동적 신속 복원 가동{rec_tags[2]}")
    print(f"  3. P1 & P2 둘 다 동시 동적 복원 가동{rec_tags[3]}")
    print(f"  4. 턴어라운드 미적용 (일반 보고서만 단독 생성){rec_tags[4]}")

    try:
        user_choice = input(f"선택 (1~4 / Enter={rec_turn}번 (추천)): ").strip()
    except (EOFError, KeyboardInterrupt):
        user_choice = str(rec_turn)

    selected_key = user_choice if user_choice in option_configs else str(rec_turn)
    if selected_key == "1":
        print(f"  → [P1 동적 신속 복원 가동] P1 결손 {p1_gap:,}개 자동 복원 시작")
    elif selected_key == "2":
        print(f"  → [P2 동적 신속 복원 가동] P2 결손 {p2_gap:,}개 자동 복원 시작")
    elif selected_key == "3":
        print("  → [P1 & P2 동시 동적 복원 가동] 양방향 안전쿠션 자동 복원 시작")
    else:
        print("  → 턴어라운드 미적용 (일반 보고서 단독 생성)")
    return option_configs[selected_key]


def derive_turnaround_plan(report: dict, config: dict, rules: dict, calendar, tables: dict) -> dict:
    """기존 최적화 보고서를 기반으로 수리적 동적 결손 갭(Deficit Gap) 안전재고 추적, 20대 기계 재스케줄링, MRP 재계산 및 BEP 시뮬레이션을 수행한다."""
    base_final = report['final']
    state = report.get('state') or {}
    context = report['context']
    decisions = report.get('decisions', {}).get('selected', {})
    inventory = state.get('inventory', {})
    items_per_job = rules.get('items_per_job', 1000)

    # 1. 생산 계획 증량 및 20대 기계 Flow Shop 재스케줄링 (일별 동적 안전쿠션 결손 갭 자가 수렴 엔진)
    turnaround_production = deepcopy(base_final['production'])
    plan_start = state.get('date') or context.get('plan_start') or str(date.today())
    committed_dates = {r['date'] for r in state.get('production', [])}

    demand = base_final.get('demand') or report.get('selected_base_demand', {})
    salvage_zero = all(float(v) == 0.0 for v in rules.get('salvage', {}).values())
    min_normal_lead = min(int(rules['lead'][m].get('normal', min(rules['lead'][m].values()))) for m in MATERIALS)
    raw_endgame = context.get('endgame_date')
    endgame_dt = parse_date(str(raw_endgame)[:10]) if raw_endgame else None

    for prod in config['products']:
        ss_info = (config.get('ss_info') or {}).get(prod)
        if not ss_info:
            ss_info = compute_target_safety_stock(prod, report, rules)

        target_ss = (config.get('buffer_units') or {}).get(prod)
        if target_ss is None or target_ss <= 0:
            target_ss = ss_info['target_ss']

        current_stock = float(inventory.get(prod, 0))

        # 수정 가능한 날짜들만 추출 (기확정 제외 및 plan_start 이상)
        editable_rows = [
            r for r in turnaround_production
            if r['product'] == prod and r['date'] >= plan_start and r['date'] not in committed_dates
        ]
        editable_rows.sort(key=lambda r: r['date'])

        # plan_start ~ first_editable_date 구간 순재고 보정
        # (committed 생산량 반영 + 그 구간 수요 차감 → current_stock을 첫 편집 가능일 기준으로 갱신)
        if editable_rows:
            first_editable_date = editable_rows[0]['date']
            committed_qty = sum(
                r['jobs'] * items_per_job
                for r in state.get('production', [])
                if r.get('product') == prod
                and plan_start <= r['date'] < first_editable_date
            )
            interim_demand = sum(
                float(demand.get(prod, {}).get(d, 0.0))
                for d in demand.get(prod, {})
                if plan_start <= d < first_editable_date
            )
            current_stock = max(0.0, current_stock + committed_qty - interim_demand)

        # 단일 일자 최대 가용 증량 한도
        max_single_surge = (config.get('buffer_jobs') or {}).get(prod)
        if not max_single_surge or max_single_surge <= 0:
            max_single_surge = ss_info.get('target_jobs', 20)

        cap_daily_jobs = rules.get('max_jobs', 500)
        prod_dates = sorted(demand.get(prod, {}).keys())

        # 일별 동적 결손 갭(Deficit Gap) 추적 및 종료 전 잔존가치 v=0 자동 소진(Tapering)
        for idx, row in enumerate(editable_rows):
            d_str = row['date']
            next_row_date = editable_rows[idx + 1]['date'] if idx + 1 < len(editable_rows) else None
            horizon_need = sum(
                float(demand.get(prod, {}).get(d, 0.0))
                for d in prod_dates
                if d >= d_str and (next_row_date is None or d < next_row_date)
            )
            d_demand = float(demand.get(prod, {}).get(d_str, 0.0))
            base_jobs = row['jobs']
            base_qty = base_jobs * items_per_job

            in_endgame_taper = (
                salvage_zero
                and endgame_dt is not None
                and (endgame_dt - parse_date(d_str)).days < min_normal_lead
            )
            if in_endgame_taper:
                needed_qty = max(0.0, horizon_need - current_stock)
                new_jobs = min(cap_daily_jobs, math.ceil(needed_qty / items_per_job)) if needed_qty > 0 else 0
            else:
                # 당일 증량 전 예상 기말 재고
                proj_closing_before = current_stock + base_qty - d_demand
                # 목표 안전쿠션(target_ss) 대비 결손 갭(Deficit Gap)
                deficit = max(0.0, float(target_ss) - proj_closing_before)
                needed_jobs = math.ceil(deficit / items_per_job) if deficit > 0 else 0
                max_avail = max(0, cap_daily_jobs - base_jobs)
                add_jobs = min(max_single_surge, max_avail, needed_jobs)
                new_jobs = base_jobs + add_jobs

            row['jobs'] = new_jobs
            row['quantity'] = new_jobs * items_per_job

            # 다음 생산 행 전까지 잔여 수량 반영
            actual_produced = new_jobs * items_per_job
            current_stock = max(0.0, current_stock + actual_produced - horizon_need)

            # 20대 기계 Flow Shop 재스케줄링 (NEH 등)
            if new_jobs > 0:
                day = parse_date(row['date'])
                weekday_str = WEEKDAYS[day.weekday()]
                day_table = tables[prod][weekday_str]
                seq_strat = decisions.get(f'production.{prod}', 'daily:neh').split(':')[-1]
                seq_res = lot_sizing.sequence_jobs(day_table, new_jobs, seq_strat)
                row['sequence'] = seq_res['sequence']
                row['makespan'] = seq_res['makespan']
            else:
                row['sequence'] = []
                row['makespan'] = 0

    # 2. 가격 할인: D>8 구간은 0% 고정, D≤8 엔드게임 소진 구간은 과잉 재고 소진을 위한 5% 소폭 허용
    turnaround_discounts = {}
    for p in PRODUCTS:
        disc_map = {}
        for d in base_final.get('discounts', {}).get(p, {}):
            d_dt = parse_date(d)
            in_endgame_zone = (
                salvage_zero
                and endgame_dt is not None
                and (endgame_dt - d_dt).days <= 8
            )
            if in_endgame_zone and config.get('allow_endgame_liquidation_discount', False):
                disc_map[d] = 0.05
            else:
                disc_map[d] = 0.0
        turnaround_discounts[p] = disc_map

    # 3. BOM 연동 MRP 자재발주 재계산 (완제품 안전쿠션과 원자재 안전재고 이중 버퍼링 제거 + 기말 자동 소진)
    demand = base_final.get('demand') or report.get('selected_base_demand', {})
    sample_prod = 'P1' if 'P1' in demand and demand['P1'] else 'P2'
    dates = [parse_date(d) for d in sorted(demand[sample_prod].keys())]

    selected_inv_id = decisions.get('inventory')
    selected_buffer = {m: 0 for m in MATERIALS}
    for c in report.get('comparisons', {}).get('inventory', []):
        if c.get('id') == selected_inv_id:
            selected_buffer = c.get('buffer', selected_buffer)
            break

    fg_target_units = {
        p: (
            (config.get('buffer_units') or {}).get(p)
            or ((config.get('ss_info') or {}).get(p) or compute_target_safety_stock(p, report, rules))['target_ss']
        )
        for p in config['products']
    }
    effective_buffer = {
        m: max(
            0,
            int(selected_buffer.get(m, 0)) - sum(int(rules['bom'][p][m]) * int(fg_target_units[p]) for p in config['products']),
        )
        for m in MATERIALS
    }

    req_base = mrp.requirements(base_final['production'], state, dates, rules, selected_buffer, release_at_end=True)
    req = mrp.requirements(turnaround_production, state, dates, rules, effective_buffer, release_at_end=True)
    lot_method = (selected_inv_id or 'eoq.newsvendor').split('.')[0]
    receipts = mrp.receipt_lots(req, state, rules, lot_method)
    
    ordering_id = decisions.get('ordering', 'milp')
    order_res = normal_emergency.execute(ordering_id, receipts, state, rules, str(dates[-1]), allow_urgent=True)
    if order_res.get('status') != 'feasible' or not order_res.get('orders'):
        order_res = normal_emergency.plan(receipts, state, rules, allow_urgent=True)
    turnaround_orders = order_res.get('orders', [])

    # 정통 MRP 5대 대차대조표(GR·SR·OH·PR·PO) 산출
    turnaround_mrp_tables = mrp.build_mrp_balance_tables(req, receipts, turnaround_orders, state, rules)

    # MRP 오차 대조표 산출 (일반 vs 턴어라운드)
    mrp_comparison = []
    base_orders = base_final.get('orders', [])
    for m in MATERIALS:
        b_req = sum(req_base['gross'][m].values())
        t_req = sum(req['gross'][m].values())
        d_req = t_req - b_req

        b_ord = sum(o['quantity'] for o in base_orders if o['material'] == m)
        t_ord = sum(o['quantity'] for o in turnaround_orders if o['material'] == m)
        d_ord = t_ord - b_ord

        stock = state.get('inventory', {}).get(m, 0)
        stockout_days = turnaround_mrp_tables.get(m, {}).get('stockout_days', [])
        if stockout_days:
            feasibility = f"⚠ 주의: 결품 발생 위험 ({len(stockout_days)}일간 결손)"
        elif d_ord > 0:
            feasibility = f"안전 (추가 신규발주 +{d_ord:,}개로 안정적 조달 충당)"
        elif d_req > 0:
            feasibility = f"안전 (기존 재고 {stock:,}개 및 기발주 입고분으로 즉시 충당)"
        else:
            feasibility = f"안전 (소요 변동 없음 · 기존 재고 {stock:,}개로 충분)"

        mrp_comparison.append({
            'material': m,
            'base_requirement': b_req,
            'turnaround_requirement': t_req,
            'diff_requirement': d_req,
            'base_orders': b_ord,
            'turnaround_orders': t_ord,
            'diff_orders': d_ord,
            'current_stock': stock,
            'feasibility': feasibility,
        })

    # 4. 일별 손익 재시뮬레이션 (자재 제약으로 실행 불가 시 안전재고 버퍼를 반영해 자동 보정)
    sim = simulate(
        state,
        demand,
        turnaround_production,
        turnaround_orders,
        rules,
        calendar,
        tables=tables,
        discounts=turnaround_discounts,
    )
    if sim['status'] != 'feasible':
        repaired = lot_sizing.repair_plan(
            turnaround_production,
            state,
            demand,
            rules,
            calendar,
            tables,
            buffer=effective_buffer,
            method=lot_method,
            allow_urgent=ordering_id != 'normal_only',
            discounts=turnaround_discounts,
            procurement_method=ordering_id,
            release_at_end=True,
        )
        if repaired['status'] == 'feasible':
            turnaround_production = repaired['production']
            turnaround_orders = repaired['orders']
            sim = repaired['simulation']
            req = repaired['requirements']
            receipts = repaired['receipts']
            turnaround_mrp_tables = mrp.build_mrp_balance_tables(req, receipts, turnaround_orders, state, rules)
            for row, comp in zip(turnaround_mrp_tables.values(), mrp_comparison):
                m_key = row['material']
                b_ord = sum(o['quantity'] for o in base_orders if o['material'] == m_key)
                t_ord = sum(o['quantity'] for o in turnaround_orders if o['material'] == m_key)
                t_req = sum(req['gross'][m_key].values())
                comp.update(
                    turnaround_requirement=t_req,
                    diff_requirement=t_req - comp['base_requirement'],
                    turnaround_orders=t_ord,
                    diff_orders=t_ord - b_ord,
                )

    labor_breakdown = endgame_optimization.makespan_labor_breakdown(turnaround_production, rules)

    # 5. BEP(흑자 전환일) 및 영구 안정화 궤적 분석
    observed = report.get('observed_totals', {})
    bep_analysis = compute_bep_analysis(sim, state, observed, turnaround_orders)

    turnaround_final = {
        'production': turnaround_production,
        'orders': turnaround_orders,
        'discounts': turnaround_discounts,
        'demand': demand,
        'simulation': sim,
        'metrics': sim['totals'],
        'labor_breakdown': labor_breakdown,
    }

    return {
        'config': config,
        'final': turnaround_final,
        'mrp_comparison': mrp_comparison,
        'mrp_balance_tables': turnaround_mrp_tables,
        'bep_analysis': bep_analysis,
    }


def render_turnaround_card_html(turnaround_data: dict) -> str:
    """턴어라운드 HTML 보고서 상단에 삽입될 흑자 로드맵 & 안정화 분석 카드를 렌더링한다."""
    bep = turnaround_data['bep_analysis']
    cfg = turnaround_data['config']
    
    init_loss_str = f"{bep['initial_loss']:,.0f}원"
    final_profit_str = f"{bep['final_profit']:,.0f}원"
    bep_date_str = bep['bep_date'] or "기간 내 미달성"
    stab_date_str = bep['stabilization_date'] or "기간 내 미달성"
    
    # KOR 요일 표기 보조
    weekdays_kor = ['월', '화', '수', '목', '금', '토', '일']
    def kor_date(d_str):
        if not d_str or len(d_str) < 10:
            return d_str
        try:
            d = date.fromisoformat(d_str[:10])
            return f"{d.year}.{d.month:02d}.{d.day:02d}({weekdays_kor[d.weekday()]})"
        except Exception:
            return d_str

    rows_html = []
    for r in bep['trajectory']:
        cum_cls = "color:#0b8043;font-weight:700;" if r['cum_profit'] >= 0 else "color:#d93025;font-weight:600;"
        day_cls = "color:#0b8043;" if r['daily_profit'] >= 0 else "color:#d93025;"
        rows_html.append(
            f"<tr>"
            f"<th>{escape(kor_date(r['date']))}</th>"
            f"<td>{r['revenue']:,.0f}원</td>"
            f"<td>{r['cost']:,.0f}원</td>"
            f"<td style='{day_cls}'>{r['daily_profit']:+,.0f}원</td>"
            f"<td style='{cum_cls}'>{r['cum_profit']:+,.0f}원</td>"
            f"<td><span style='font-size:12px;color:#555;'>{escape(r['note'])}</span></td>"
            f"</tr>"
        )

    table_html = (
        "<div class='scroll' style='max-height:450px;margin-top:12px;'>"
        "<table><thead><tr>"
        "<th>날짜</th><th>매출액</th><th>총비용</th><th>당일 손익</th><th>누적 손익</th><th>주요 이벤트 / 비고</th>"
        "</tr></thead><tbody>"
        + "".join(rows_html)
        + "</tbody></table></div>"
    )

    card_html = f"""
<div class="turnaround-hero-card" style="background:#ffffff;border:2px solid #08766c;border-radius:10px;padding:24px;margin-bottom:24px;box-shadow:0 4px 14px rgba(8,118,108,0.08);">
  <div style="display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #e2e8f0;padding-bottom:14px;margin-bottom:18px;">
    <div>
      <span style="background:#e6f4f2;color:#08766c;font-weight:700;font-size:12px;padding:4px 10px;border-radius:6px;letter-spacing:0.05em;">IOG 4.0 TURNAROUND ROADMAP</span>
      <h2 style="margin:6px 0 0;font-size:22px;color:#0f2d2e;">턴어라운드 흑자 로드맵 & 누적 손익 안정화 분석</h2>
    </div>
    <div style="text-align:right;">
      <span style="font-size:12px;color:#64748b;">수리적 동적 버퍼 엔진</span>
      <div style="font-size:15px;font-weight:700;color:#08766c;">{escape(cfg['intensity_label'])}</div>
    </div>
  </div>

  <div style="display:grid;grid-template-columns:repeat(auto-fit, minmax(210px, 1fr));gap:14px;margin-bottom:20px;">
    <div style="background:#fdf2f2;border:1px solid #fecaca;padding:14px 16px;border-radius:8px;">
      <div style="font-size:12px;color:#991b1b;font-weight:600;">현재 누적 손익 (출발점)</div>
      <div style="font-size:20px;font-weight:800;color:#dc2626;margin-top:4px;">{init_loss_str}</div>
      <div style="font-size:11px;color:#7f1d1d;margin-top:2px;">회복 목표 기준점</div>
    </div>

    <div style="background:#f0fdf4;border:1px solid #bbf7d0;padding:14px 16px;border-radius:8px;">
      <div style="font-size:12px;color:#166534;font-weight:600;">흑자 전환(BEP) 돌파 예상일</div>
      <div style="font-size:20px;font-weight:800;color:#15803d;margin-top:4px;">{escape(kor_date(bep_date_str))}</div>
      <div style="font-size:11px;color:#14532d;margin-top:2px;">누적 손익 최초 양수(+) 전환</div>
    </div>

    <div style="background:#eff6ff;border:1px solid #bfdbfe;padding:14px 16px;border-radius:8px;">
      <div style="font-size:12px;color:#1e40af;font-weight:600;">영구 흑자 안정화 안착일</div>
      <div style="font-size:20px;font-weight:800;color:#1d4ed8;margin-top:4px;">{escape(kor_date(stab_date_str))}</div>
      <div style="font-size:11px;color:#1e3a8a;margin-top:2px;">이후 종료일까지 지속 흑자 유지</div>
    </div>

    <div style="background:#f5f3ff;border:1px solid #ddd6fe;padding:14px 16px;border-radius:8px;">
      <div style="font-size:12px;color:#5b21b6;font-weight:600;">최종 예상 순이익 (회복 완료)</div>
      <div style="font-size:20px;font-weight:800;color:#6d28d9;margin-top:4px;">{'+'if bep['final_profit']>=0 else ''}{final_profit_str}</div>
      <div style="font-size:11px;color:#4c1d95;margin-top:2px;">안정적 상위권 랭크 진입</div>
    </div>
  </div>

  <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:8px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,0.04);">
    <strong style="color:#0f2d2e;font-size:15px;">📈 [일자별 손익 회복 궤적표 (매출·비용·당일손익·누적손익)]</strong>
    {table_html}
  </div>
</div>
"""
    return card_html
