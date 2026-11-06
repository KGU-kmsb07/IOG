"""BOM explosion and chronological netting, including committed receipts/production."""
from datetime import date, timedelta
from result.profit import MATERIALS


def receipt_lots(req, state, rules, method='lfl'):
    """One shared inventory-policy dispatch for normal planning and replanning."""
    from model.inventory import eoq_rop, dynamic_lot
    if method not in ('lfl', 'eoq', 'rop', 'ww'):
        raise ValueError('미등록 재고 알고리즘: '+str(method))
    receipts = {}
    for material in MATERIALS:
        if method == 'lfl':
            rows = [dict(date=d, quantity=q) for d,q in req['net'][material].items() if q]
        elif method == 'rop':
            rows = eoq_rop.rop_lots(req['gross'][material], state, material, rules, req['buffer'][material])
        else:
            algorithm = eoq_rop.lots if method == 'eoq' else dynamic_lot.lots
            rows = algorithm(req['net'][material], rules['order_cost'][material]['normal'],
                             rules['material_holding'][material])
        receipts[material] = rows
    return receipts


def requirements(production, state, dates, rules, buffer=None):
    buffer = buffer or {m: 0 for m in MATERIALS}
    gross = {m: {str(d): 0 for d in dates} for m in MATERIALS}
    for row in [*state.get('production', []), *production]:
        day = row['date']
        if day not in gross['M1']: continue
        qty = row['jobs'] * rules['items_per_job']
        for m in MATERIALS: gross[m][day] += rules['bom'][row['product']][m] * qty
    net, balances = {m: {} for m in MATERIALS}, {m: {} for m in MATERIALS}
    # Safety stock is a replenishment goal, not an impossible day-one receipt.
    offset = 0 if rules['receipt_before_production'] else 1
    safety_from = {
        m: str(date.fromisoformat(state['date']) + timedelta(days=min(rules['lead'][m].values()) + offset))
        for m in MATERIALS
    }
    for m in MATERIALS:
        stock = state['inventory'][m]
        for day in dates:
            ds = str(day)
            stock += sum(o['quantity'] for o in state.get('orders', []) if o['material'] == m
                         and str(date.fromisoformat(o['arrival'])+timedelta(days=offset)) == ds)
            target = buffer.get(m, 0) if ds >= safety_from[m] else 0
            short = max(0, gross[m][ds] + target - stock)
            net[m][ds] = short
            stock += short-gross[m][ds]
            balances[m][ds] = stock
    return {'gross': gross, 'net': net, 'projected_with_planned_receipts': balances,
            'buffer': buffer, 'safety_replenishment_from': safety_from}
