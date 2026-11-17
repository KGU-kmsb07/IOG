"""정통 MRP(자재소요계획) BOM 전개 및 5대 대차대조표(GR·SR·OH·PR·PO) 산출 모듈."""

from datetime import date, timedelta
from result.profit import MATERIALS


LOT_SIZING_METHODS = ('lfl', 'eoq', 'ww', 'poq', 'rop')


def receipt_lots(req, state, rules, method='lfl'):
    """로트사이징 4대 규칙(L4L, EOQ, Wagner-Whitin, POQ) 및 ROP에 따른 계획입고(PR) 묶음을 계산한다."""
    from model.inventory import dynamic_lot, eoq_rop

    if method not in LOT_SIZING_METHODS:
        raise ValueError('미등록 재고 로트사이징 알고리즘: ' + str(method))
    receipts = {}
    for material in MATERIALS:
        if method == 'lfl':
            rows = [{'date': d, 'quantity': q} for d, q in req['net'][material].items() if q]
        elif method == 'poq':
            setup_sum = sum(float(v) for v in rules['setup'].values())
            reg_line_labor = (float(rules['regular_capacity']) / 100.0) * float(rules['labor_per_100'])
            cash_cap = setup_sum + len(MATERIALS) * reg_line_labor
            min_normal_lead = min(int(rules['lead'][m]['normal']) for m in MATERIALS)
            rows = eoq_rop.poq_lots(
                req['net'][material],
                rules['order_cost'][material]['normal'],
                rules['material_holding'][material],
                unit_cost=float(rules['unit_cost'][material]['normal']),
                cash_cap=cash_cap,
                max_cycle_days=min_normal_lead,
            )
        elif method == 'rop':
            rows = eoq_rop.rop_lots(req['gross'][material], state, material, rules, req['buffer'][material])
        elif method == 'eoq':
            rows = eoq_rop.lots(
                req['net'][material],
                rules['order_cost'][material]['normal'],
                rules['material_holding'][material],
            )
        else:
            rows = dynamic_lot.lots(
                req['net'][material],
                rules['order_cost'][material]['normal'],
                rules['material_holding'][material],
            )
        receipts[material] = rows
    return receipts


def requirements(production, state, dates, rules, buffer=None, *, release_at_end=False):
    """생산계획으로부터 BOM(M1=1·P1, M2=2·P1+2·P2, M3=1·P2) 총소요량(GR)과 순소요량(Net)을 전개한다."""
    buffer = buffer or {m: 0 for m in MATERIALS}
    gross = {m: {str(d): 0 for d in dates} for m in MATERIALS}
    for row in [*state.get('production', []), *production]:
        day = row['date']
        if day not in gross['M1']:
            continue
        qty = row['jobs'] * rules['items_per_job']
        for m in MATERIALS:
            gross[m][day] += rules['bom'][row['product']][m] * qty

    net, balances = {m: {} for m in MATERIALS}, {m: {} for m in MATERIALS}
    scheduled_receipts = {m: {str(d): 0 for d in dates} for m in MATERIALS}
    projected_without_pr = {m: {} for m in MATERIALS}
    stockout_warnings = {m: [] for m in MATERIALS}

    offset = 0 if rules['receipt_before_production'] else 1
    min_normal_lead = min(int(rules['lead'][m].get('normal', min(rules['lead'][m].values()))) for m in MATERIALS)
    salvage_zero = all(float(v) == 0.0 for v in rules.get('salvage', {}).values())
    use_taper = bool(release_at_end and salvage_zero and dates)
    last_ds = str(dates[-1]) if dates else state['date']
    taper_until = str(date.fromisoformat(last_ds) - timedelta(days=min_normal_lead)) if use_taper else last_ds
    safety_from = {
        m: str(date.fromisoformat(state['date']) + timedelta(days=int(rules['lead'][m].get('normal', min(rules['lead'][m].values()))) + offset))
        for m in MATERIALS
    }
    safety_until = {
        m: (taper_until if (use_taper and taper_until >= safety_from[m]) else last_ds)
        for m in MATERIALS
    }
    for m in MATERIALS:
        stock = state['inventory'][m]
        raw_stock = state['inventory'][m]
        for day in dates:
            ds = str(day)
            sr_qty = sum(
                o['quantity']
                for o in state.get('orders', [])
                if o['material'] == m and str(date.fromisoformat(o['arrival']) + timedelta(days=offset)) == ds
            )
            scheduled_receipts[m][ds] = sr_qty
            stock += sr_qty
            raw_stock += sr_qty - gross[m][ds]
            projected_without_pr[m][ds] = raw_stock
            if raw_stock < 0:
                stockout_warnings[m].append({'date': ds, 'material': m, 'deficit_oh': raw_stock})

            target = buffer.get(m, 0) if safety_from[m] <= ds <= safety_until[m] else 0
            short = max(0, gross[m][ds] + target - stock)
            net[m][ds] = short
            stock += short - gross[m][ds]
            balances[m][ds] = stock

    return {
        'gross': gross,
        'scheduled_receipts': scheduled_receipts,
        'projected_without_planned_receipts': projected_without_pr,
        'stockout_warnings': stockout_warnings,
        'net': net,
        'projected_with_planned_receipts': balances,
        'buffer': buffer,
        'safety_replenishment_from': safety_from,
        'safety_replenishment_until': safety_until,
        'release_at_end': use_taper,
    }


def build_mrp_balance_tables(req: dict, receipts: dict, orders: list, state: dict, rules: dict, m2_mode_hint: str = 'mixed') -> dict:
    """표준 양식에 따라 M1, M2, M3 일별 5대 대차대조표(GR, SR, OH, PR, PO)를 생성한다."""
    dates = sorted(req['gross']['M1'].keys())
    offset = 0 if rules['receipt_before_production'] else 1
    tables = {}

    for m in MATERIALS:
        lead_normal = rules['lead'][m]['normal']
        lead_urgent = rules['lead'][m].get('urgent')
        pr_by_date = {d: 0 for d in dates}
        for r in receipts.get(m, []):
            if r['date'] in pr_by_date:
                pr_by_date[r['date']] += r['quantity']

        po_by_date = {d: 0 for d in dates}
        po_modes_by_date = {d: [] for d in dates}
        lead_time_alerts = []

        # 실제 발주 목록(orders)이 있으면 우선 반영하고, 없으면 PR에서 리드타임 역산
        material_orders = [o for o in (orders or []) if o['material'] == m]
        if material_orders:
            for o in material_orders:
                p_date = o['date']
                if p_date in po_by_date:
                    po_by_date[p_date] += o['quantity']
                    po_modes_by_date[p_date].append(o.get('mode', 'normal'))
                else:
                    lead_time_alerts.append({'due': o['arrival'], 'placed': p_date, 'quantity': o['quantity']})
        else:
            for d, qty in pr_by_date.items():
                if qty <= 0:
                    continue
                due_dt = date.fromisoformat(d) - timedelta(days=offset)
                use_lead = lead_normal
                mode_tag = 'normal'
                if m == 'M2' and lead_urgent is not None:
                    if m2_mode_hint == 'urgent' or (
                        m2_mode_hint == 'mixed' and (due_dt - timedelta(days=lead_normal)) < date.fromisoformat(state['date'])
                    ):
                        use_lead = lead_urgent
                        mode_tag = 'urgent'
                placed_dt = due_dt - timedelta(days=use_lead)
                p_str = str(placed_dt)
                if p_str in po_by_date:
                    po_by_date[p_str] += qty
                    po_modes_by_date[p_str].append(mode_tag)
                else:
                    lead_time_alerts.append({'due': d, 'placed': p_str, 'quantity': qty, 'lead': use_lead})

        # 일별 OH(예상보유재고: PR 반영 전 순수 재고 흐름과 PR 반영 후 보유재고 모두 기록)
        opening_stock = state['inventory'][m]
        running_oh_with_pr = opening_stock
        running_oh_raw = opening_stock
        daily_rows = []
        for d in dates:
            gr = req['gross'][m][d]
            sr = req['scheduled_receipts'][m][d]
            pr = pr_by_date[d]
            po = po_by_date[d]
            running_oh_raw = running_oh_raw + sr - gr
            running_oh_with_pr = running_oh_with_pr + sr + pr - gr
            daily_rows.append({
                'date': d,
                'GR': gr,
                'SR': sr,
                'OH_before_PR': running_oh_raw,
                'OH': running_oh_with_pr,
                'PR': pr,
                'PO': po,
                'po_modes': po_modes_by_date[d],
                'stockout_warning': running_oh_raw < 0,
            })

        bom_desc = {'M1': '1 × P1', 'M2': '2 × P1 + 2 × P2 (공용 자재)', 'M3': '1 × P2'}[m]
        lead_desc = f'일반 {lead_normal}일' + (f' / 긴급 {lead_urgent}일' if lead_urgent else '')
        tables[m] = {
            'material': m,
            'bom_formula': f'GR_{m} = {bom_desc}',
            'lead_time_desc': lead_desc,
            'opening_inventory': opening_stock,
            'rows': daily_rows,
            'stockout_days': [r['date'] for r in daily_rows if r['stockout_warning']],
            'lead_time_alerts': lead_time_alerts,
            'totals': {
                'GR': sum(r['GR'] for r in daily_rows),
                'SR': sum(r['SR'] for r in daily_rows),
                'PR': sum(r['PR'] for r in daily_rows),
                'PO': sum(r['PO'] for r in daily_rows),
                'ending_OH': daily_rows[-1]['OH'] if daily_rows else opening_stock,
                'min_OH_before_PR': min((r['OH_before_PR'] for r in daily_rows), default=opening_stock),
            },
        }
    return tables
