"""EOQ in daily units, with explicit stationary-demand limitations."""
import math
from datetime import date, timedelta


def parameters(daily_demand, fixed_cost, holding_per_day, lead_days, safety=0):
    if any(not math.isfinite(x) or x < 0 for x in (daily_demand, fixed_cost, holding_per_day, lead_days, safety)):
        raise ValueError('EOQ 입력은 유한 비음수')
    if daily_demand and holding_per_day == 0:
        raise ValueError('보유비 0: 유한 EOQ 미정의')
    quantity = math.ceil(math.sqrt(2*daily_demand*fixed_cost/holding_per_day)) if daily_demand else 0
    return {'EOQ': quantity, 'ROP': math.ceil(daily_demand*lead_days+safety), 'time_unit': 'calendar_day'}


def lots(net, fixed_cost, holding_per_day):
    params = parameters(sum(net.values())/max(1, len(net)), fixed_cost, holding_per_day, 0)
    on_hand, result = 0, []
    for day, need in sorted(net.items()):
        if on_hand < need:
            qty = max(need-on_hand, params['EOQ'])
            result.append({'date': day, 'quantity': qty})
            on_hand += qty
        on_hand -= need
    return result


def rop_lots(gross, state, material, rules, safety=0):
    """Trigger EOQ replenishment from inventory position, retaining dated physical needs.

    These are receipt requests, not invented orders. The selected procurement
    algorithm must subsequently place and validate every actual order.
    """
    dates = sorted(gross)
    if not dates:
        return []
    lead = min(rules['lead'][material].values())
    offset = 0 if rules['receipt_before_production'] else 1
    usable_lead = lead + offset
    target_from = str(date.fromisoformat(state['date'])+timedelta(days=usable_lead))
    params = parameters(sum(gross.values())/len(dates), rules['order_cost'][material]['normal'],
                        rules['material_holding'][material], rules['lead'][material]['normal'], safety)
    incoming = {}
    for order in state.get('orders', []):
        if order['material'] == material:
            day = str(date.fromisoformat(order['arrival'])+timedelta(days=offset))
            incoming[day] = incoming.get(day, 0)+order['quantity']
    requested, stock = {}, state['inventory'][material]
    for index, day in enumerate(dates):
        stock += incoming.get(day, 0)+requested.get(day, 0)
        target = safety if day >= target_from else 0
        shortage = max(0, gross[day]+target-stock)
        if shortage:
            requested[day] = requested.get(day, 0)+shortage
            stock += shortage
        stock -= gross[day]
        position = stock+sum(q for d,q in incoming.items() if day < d <= dates[-1])
        position += sum(q for d,q in requested.items() if day < d <= dates[-1])
        remaining = sum(gross[d] for d in dates[index+1:])+safety
        due = str(date.fromisoformat(day)+timedelta(days=usable_lead))
        if position <= params['ROP'] and position < remaining and due <= dates[-1]:
            quantity = min(max(1, params['EOQ']), remaining-position)
            requested[due] = requested.get(due, 0)+quantity
    return [dict(date=d, quantity=q) for d,q in sorted(requested.items()) if q]
