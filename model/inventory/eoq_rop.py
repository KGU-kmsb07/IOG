"""재고비용 분석, EOQ(경제적 주문량), POQ(주기발주량), Q/P 모형 및 4대 재고 성과지표 모듈."""

from datetime import date, timedelta
import math
from result.profit import MATERIALS, PRODUCTS


def parameters(daily_demand, fixed_cost, holding_per_day, lead_days, safety=0, review_period=None):
    """EOQ(경제적 주문량), ROP(재주문점), POQ(주기발주 주기) 및 Q/P 모형 기준값을 계산한다."""
    if any(not math.isfinite(x) or x < 0 for x in (daily_demand, fixed_cost, holding_per_day, lead_days, safety)):
        raise ValueError('EOQ 입력은 유한 비음수')
    if daily_demand and holding_per_day == 0:
        raise ValueError('보유비 0: 유한 EOQ 미정의')
    eoq_qty = math.ceil(math.sqrt(2 * daily_demand * fixed_cost / holding_per_day)) if daily_demand > 0 else 0
    rop_qty = math.ceil(daily_demand * lead_days + safety)
    poq_days = max(1, round(eoq_qty / daily_demand)) if daily_demand > 0 and eoq_qty > 0 else 1
    p_period = review_period if (review_period and review_period > 0) else poq_days
    target_level_t = math.ceil(daily_demand * (p_period + lead_days) + safety)
    return {
        'EOQ': eoq_qty,
        'ROP': rop_qty,
        'POQ_days': poq_days,
        'P_review_days': p_period,
        'T_target_stock': target_level_t,
        'time_unit': 'calendar_day',
    }


def lots(net, fixed_cost, holding_per_day):
    """EOQ(경제적 주문량) 기반 발주 묶음을 산출한다."""
    params = parameters(sum(net.values()) / max(1, len(net)), fixed_cost, holding_per_day, 0)
    on_hand, result = 0, []
    for day, need in sorted(net.items()):
        if on_hand < need:
            qty = max(need - on_hand, params['EOQ'])
            result.append({'date': day, 'quantity': qty})
            on_hand += qty
        on_hand -= need
    return result


def poq_lots(net, fixed_cost, holding_per_day, *, unit_cost=0.0, cash_cap=None, max_cycle_days=None):
    """POQ(주기발주량, Periodic Order Quantity): 실수요 발생일 평균 수요 기반 주기(T*)에 일일 현금흐름 캡(Cash Cap)을 연동해 분할 발주한다."""
    dates = sorted(net)
    active = [v for v in net.values() if v > 0]
    if not dates or not active:
        return []
    avg_demand = sum(active) / len(active)
    params = parameters(avg_demand, fixed_cost, holding_per_day, 0)
    cycle_days = max(1, params['POQ_days'])
    if unit_cost > 0 and cash_cap and cash_cap > 0:
        max_affordable_qty = max(avg_demand, (cash_cap - fixed_cost) / max(1.0, unit_cost))
        cash_cycle = max(1, round(max_affordable_qty / avg_demand))
        cycle_limit = max_cycle_days if (max_cycle_days and max_cycle_days > 0) else len(MATERIALS)
        cycle_days = max(1, min(cycle_days, cash_cycle, cycle_limit))

    on_hand, result = 0, []
    for idx, day in enumerate(dates):
        need = net[day]
        if on_hand < need:
            first_need = need - on_hand
            qty = first_need
            for next_d in dates[idx + 1: idx + cycle_days]:
                add_q = net[next_d]
                if cash_cap and unit_cost > 0 and (qty + add_q) * unit_cost + fixed_cost > cash_cap:
                    break
                qty += add_q
            next_active = next((d for d in dates[idx + 1:] if net[d] > 0), None)
            result.append({
                'date': day,
                'quantity': qty,
                'poq_cycle_days': cycle_days,
                'first_day_need': first_need,
                'next_active_date': next_active,
            })
            on_hand += qty
        on_hand -= need
    return result


def rop_lots(gross, state, material, rules, safety=0):
    """Q-모형(연속검토 ROP) 기반으로 재고포지션이 ROP 이하로 내려갈 때 EOQ를 보충 요청한다."""
    dates = sorted(gross)
    if not dates:
        return []
    lead = min(rules['lead'][material].values())
    offset = 0 if rules['receipt_before_production'] else 1
    usable_lead = lead + offset
    target_from = str(date.fromisoformat(state['date']) + timedelta(days=usable_lead))
    params = parameters(
        sum(gross.values()) / len(dates),
        rules['order_cost'][material]['normal'],
        rules['material_holding'][material],
        rules['lead'][material]['normal'],
        safety,
    )
    incoming = {}
    for order in state.get('orders', []):
        if order['material'] == material:
            day = str(date.fromisoformat(order['arrival']) + timedelta(days=offset))
            incoming[day] = incoming.get(day, 0) + order['quantity']
    requested, stock = {}, state['inventory'][material]
    for index, day in enumerate(dates):
        stock += incoming.get(day, 0) + requested.get(day, 0)
        target = safety if day >= target_from else 0
        shortage = max(0, gross[day] + target - stock)
        if shortage:
            requested[day] = requested.get(day, 0) + shortage
            stock += shortage
        stock -= gross[day]
        position = stock + sum(q for d, q in incoming.items() if day < d <= dates[-1])
        position += sum(q for d, q in requested.items() if day < d <= dates[-1])
        remaining = sum(gross[d] for d in dates[index + 1:]) + safety
        due = str(date.fromisoformat(day) + timedelta(days=usable_lead))
        if position <= params['ROP'] and position < remaining and due <= dates[-1]:
            quantity = min(max(1, params['EOQ']), remaining - position)
            requested[due] = requested.get(due, 0) + quantity
    return [{'date': d, 'quantity': q} for d, q in sorted(requested.items()) if q]


def qp_model_summary(gross_by_material: dict, rules: dict, buffer: dict | None = None) -> dict:
    """자재별(M1·M2·M3) 원가·보유비 파라미터와 Q-모형(정량발주) vs P-모형(정기발주) 비교표를 생성한다."""
    buffer = buffer or {m: 0 for m in MATERIALS}
    summary = {}
    for m in MATERIALS:
        gross = gross_by_material.get(m, {})
        daily_avg = sum(gross.values()) / max(1, len(gross))
        fixed_cost = rules['order_cost'][m]['normal']
        holding_cost = rules['material_holding'][m]
        lead_normal = rules['lead'][m]['normal']
        lead_urgent = rules['lead'][m].get('urgent')
        unit_normal = rules['unit_cost'][m]['normal']
        unit_urgent = rules['unit_cost'][m].get('urgent')
        ss = buffer.get(m, 0)
        params = parameters(daily_avg, fixed_cost, holding_cost, lead_normal, ss)
        summary[m] = {
            'material': m,
            'daily_demand_avg': round(daily_avg, 2),
            'order_cost': fixed_cost,
            'holding_cost': holding_cost,
            'unit_cost_normal': unit_normal,
            'unit_cost_urgent': unit_urgent,
            'lead_normal': lead_normal,
            'lead_urgent': lead_urgent,
            'safety_stock': ss,
            'eoq': params['EOQ'],
            'rop': params['ROP'],
            'poq_days': params['POQ_days'],
            'p_review_days': params['P_review_days'],
            't_target_stock': params['T_target_stock'],
            'eoq_formula': (
                f"EOQ_{m} = √(2 × D̄({daily_avg:,.1f}) × S({fixed_cost:,.0f}) / H({holding_cost:,.0f})) "
                f"= {params['EOQ']:,}개"
            ),
            'q_system_desc': f"Q-모형(정량발주): 재고포지션 ≤ ROP({params['ROP']:,}개) 시 EOQ({params['EOQ']:,}개) 고정 발주",
            'p_system_desc': f"P-모형(정기발주): 매 P={params['P_review_days']}일마다 목표재고 T*({params['T_target_stock']:,}개)까지 보충 발주",
        }
    return summary


def compute_inventory_kpis(simulation: dict, rules: dict) -> dict:
    """재고 성과지표: 서비스수준(CSL), 주문충족률(Order Fill Rate), 수량충족률(Unit Fill Rate), 재고회전율(Inventory Turnover)을 산출한다."""
    daily = simulation.get('daily', [])
    ledger = simulation.get('ledger', [])
    if not daily:
        return {
            'cycle_service_level_pct': 100.0,
            'order_fill_rate_pct': 100.0,
            'unit_fill_rate_pct': 100.0,
            'inventory_turnover': 0.0,
            'cogs': 0.0,
            'avg_inventory_value': 0.0,
        }

    total_days = len(daily)
    no_stockout_days = sum(
        1 for row in daily if sum(row.get('lost_sales', {}).values()) == 0
    )
    cycle_service_level = (no_stockout_days / total_days) * 100.0

    # 제품별 일별 수요 건(Order Lines) 기준 주문충족률
    order_lines_total = 0
    order_lines_filled = 0
    total_demanded_units = 0
    total_sold_units = 0

    for row in daily:
        for p in PRODUCTS:
            sold = row.get('sales', {}).get(p, 0)
            lost = row.get('lost_sales', {}).get(p, 0)
            demanded = sold + lost
            if demanded > 0:
                order_lines_total += 1
                if lost == 0:
                    order_lines_filled += 1
            total_demanded_units += demanded
            total_sold_units += sold

    order_fill_rate = (order_lines_filled / order_lines_total * 100.0) if order_lines_total > 0 else 100.0
    unit_fill_rate = (total_sold_units / total_demanded_units * 100.0) if total_demanded_units > 0 else 100.0

    # 매출원가(COGS) = 자재 구매비 + 발주비 + 셋업비 + 노무비 (또는 판매량 기준 제조원가)
    cogs = sum(
        row.get('purchase', 0) + row.get('ordering', 0) + row.get('setup', 0) + row.get('labor', 0)
        for row in ledger
    )
    if cogs <= 0:
        # 신규 발주가 없는 구간에서도 판매된 제품의 BOM 표준원가 + 노무비를 반영
        for row in daily:
            for p in PRODUCTS:
                unit_bom_cost = sum(rules['bom'][p][m] * rules['unit_cost'][m]['normal'] for m in MATERIALS)
                cogs += row.get('sales', {}).get(p, 0) * unit_bom_cost

    # 평균재고액(Average Inventory Value): 일별 (원자재 표준단가 평가액 + 완제품 BOM원가 평가액)의 평균
    daily_inv_values = []
    for row in daily:
        closing = row.get('closing', {})
        mat_val = sum(closing.get(m, 0) * rules['unit_cost'][m]['normal'] for m in MATERIALS)
        fg_val = sum(
            closing.get(p, 0) * sum(rules['bom'][p][m] * rules['unit_cost'][m]['normal'] for m in MATERIALS)
            for p in PRODUCTS
        )
        daily_inv_values.append(mat_val + fg_val)

    avg_inv_value = sum(daily_inv_values) / max(1, len(daily_inv_values))
    turnover = (cogs / avg_inv_value) if avg_inv_value > 0 else 0.0

    return {
        'cycle_service_level_pct': round(cycle_service_level, 2),
        'order_fill_rate_pct': round(order_fill_rate, 2),
        'unit_fill_rate_pct': round(unit_fill_rate, 2),
        'inventory_turnover': round(turnover, 4),
        'cogs': round(cogs, 0),
        'avg_inventory_value': round(avg_inv_value, 0),
        'total_demanded_units': total_demanded_units,
        'total_sold_units': total_sold_units,
        'formulas': {
            'service_level': f'서비스수준(CSL) = 무결품일수({no_stockout_days}일) / 전체일수({total_days}일) = {cycle_service_level:.2f}%',
            'order_fill_rate': f'주문충족률 = 완전충족 주문건({order_lines_filled}건) / 전체 수요건({order_lines_total}건) = {order_fill_rate:.2f}%',
            'unit_fill_rate': f'수량충족률 = 판매수량({total_sold_units:,}개) / 총수요량({total_demanded_units:,}개) = {unit_fill_rate:.2f}%',
            'inventory_turnover': f'재고회전율 = 매출원가({cogs:,.0f}원) / 평균재고액({avg_inv_value:,.0f}원) = {turnover:.2f}회',
        },
    }
