"""Single daily simulation engine: receipts, production, sales, closing inventory."""
from copy import deepcopy
from datetime import date, timedelta
import math
from result.profit import PRODUCTS, MATERIALS, COST_KEYS, order_cost, production_cost, summarize
from model.production.makespan import makespan, validate_sequence, WEEKDAYS


def decision_signature(production, orders, discounts=None):
    """Compare actual actions, not labels, order IDs or equal profits."""
    import json
    prod = sorted((r['date'], r['product'], r['jobs'], tuple(r.get('sequence', []))) for r in production)
    purchase = sorted((r['date'], r['arrival'], r['material'], r['mode'], r['quantity'],
                       r.get('paid', False), r.get('ordering_paid', False)) for r in orders)
    return json.dumps([prod, purchase, discounts or {}], sort_keys=True)


def production_changes(original, adjusted):
    before = {(r['date'], r['product']): r for r in original}
    after = {(r['date'], r['product']): r for r in adjusted}
    changes = []
    for day, product in sorted(before.keys() | after.keys()):
        a, b = before.get((day, product), {}), after.get((day, product), {})
        if (a.get('jobs',0), a.get('sequence',[])) != (b.get('jobs',0), b.get('sequence',[])):
            changes.append(dict(date=day, product=product, requested_jobs=a.get('jobs',0),
                adjusted_jobs=b.get('jobs',0), original_sequence=a.get('sequence',[]),
                adjusted_sequence=b.get('sequence',[]), sequencer=b.get('sequencer',a.get('sequencer'))))
    return changes


def simulate(state, demand, production, orders, rules, calendar, *, end=None, discounts=None, tables=None, terminal=False, observed_execution=False):
    """Inputs are never mutated. Infeasible production is reported and not manufactured."""
    inventory = deepcopy(state['inventory'])
    start = date.fromisoformat(state['date'])
    last = date.fromisoformat(end) if isinstance(end, str) else end
    if last is None:
        last = max(date.fromisoformat(d) for p in PRODUCTS for d in demand[p])
    if last < start:
        raise ValueError('종료일이 상태일보다 빠릅니다')
    all_orders = [dict(o, committed=True) for o in state.get('orders', [])] + [dict(o, committed=False) for o in orders]
    all_production = [dict(p, committed=True) for p in state.get('production', [])] + [dict(p, committed=False) for p in production]
    issues, ledger, daily = [], [], []
    def issue(code, day, **details):
        issues.append({'code': code, 'date': str(day), **details})
    for key in (*PRODUCTS, *MATERIALS):
        if type(inventory.get(key)) is not int or inventory[key] < 0:
            raise ValueError(f'유효한 시작 재고 필요: {key}')
    for product in PRODUCTS:
        if inventory[product] > rules['max_stock']:
            issue('opening_max_stock_exceeded', start, product=product)
    order_ids = set()
    valid_orders = []
    for o in all_orders:
        try:
            m, mode, qty = o['material'], o['mode'], o['quantity']
            if m not in MATERIALS or mode not in rules['lead'][m] or type(qty) is not int or qty <= 0:
                raise ValueError('자재/모드/수량')
            if any(k in o and type(o[k]) is not bool for k in ('paid', 'ordering_paid')):
                raise ValueError('paid/ordering_paid는 불리언')
            placed, arrival = date.fromisoformat(o['date']), date.fromisoformat(o['arrival'])
            scheduled = date.fromisoformat(o.get('scheduled_arrival', o['arrival']))
            if scheduled != placed + timedelta(days=rules['lead'][m][mode]):
                raise ValueError('리드타임')
            if arrival != scheduled and not (o['committed'] and o.get('delay_confirmed') is True
                    and o.get('arrival_basis') in ('actual_delivered_date','confirmed_arrival_date') and arrival > scheduled):
                raise ValueError('입고일 변경의 확정 근거 없음; 신규 주문 리드타임 변경 금지')
            if arrival < start or (not o['committed'] and not start <= placed <= last):
                raise ValueError('과거 입고 또는 계획 범위 밖 신규 주문')
            oid = o.get('id')
            if oid is not None and oid in order_ids:
                raise ValueError('주문 ID 중복')
            if oid is not None: order_ids.add(oid)
            valid_orders.append(o)
        except (KeyError, ValueError, TypeError) as exc:
            issue('invalid_order', o.get('date', ''), reason=str(exc), order=o)
    prod_by_day = {}
    for p in all_production:
        if p.get('product') not in PRODUCTS:
            issue('invalid_product', p.get('date', ''), product=p.get('product'))
            continue
        key = (p.get('date'), p.get('product'))
        if key in prod_by_day:
            issue('duplicate_production', key[0], product=key[1])
        else:
            prod_by_day[key] = p
        try:
            if not start <= date.fromisoformat(p['date']) <= last:
                issue('production_outside_horizon', p['date'], product=p.get('product'))
        except (KeyError, ValueError, TypeError):
            issue('invalid_production_date', p.get('date', ''))
    for offset in range((last-start).days + 1):
        day = start + timedelta(days=offset)
        ds = day.isoformat()
        opening = inventory.copy()
        row = {'date': ds, 'revenue': 0, **{k: 0 for k in COST_KEYS}}
        received = {m: 0 for m in MATERIALS}
        made, sales, lost = ({p: 0 for p in PRODUCTS} for _ in range(3))
        consumption = {m: 0 for m in MATERIALS}
        for o in valid_orders:
            costs = order_cost(o, rules)
            fee_day = o['arrival'] if rules.get('ordering_timing', 'order') == 'receipt' else o['date']
            if fee_day == ds and not o.get('ordering_paid', o.get('paid', False)):
                row['ordering'] += costs['ordering']
            purchase_day = o['date'] if rules['purchase_timing'] == 'order' else o['arrival']
            if purchase_day == ds and not o.get('paid', False):
                row['purchase'] += costs['purchase']
            if o['arrival'] == ds:
                received[o['material']] += o['quantity']
        def receipts():
            for m in MATERIALS: inventory[m] += received[m]
        def produce():
            for product in PRODUCTS:
                p = prod_by_day.get((ds, product))
                if p is None: continue
                jobs = p.get('jobs')
                if type(jobs) is not int or not 0 <= jobs <= rules['max_jobs']:
                    issue('invalid_jobs', ds, product=product); continue
                if not jobs: continue
                if product == 'P1' and not calendar.is_session(day):
                    issue('closed_production_day', ds, product=product); continue
                qty = jobs * rules['items_per_job']
                needed = {m: qty * rules['bom'][product][m] for m in MATERIALS}
                if any(inventory[m] < needed[m] for m in MATERIALS):
                    issue('material_shortage', ds, product=product, needed=needed, available={m: inventory[m] for m in MATERIALS}); continue
                try:
                    if observed_execution and p.get('observed') is True:
                        if type(p.get('produced_qty')) is not int or p['produced_qty'] != qty:
                            raise ValueError('실제 생산량과 Job 단위 불일치')
                        cmax = p['makespan']
                        if type(cmax) is not int or cmax <= 0:
                            raise ValueError('실제 양수 Makespan 필요')
                    elif tables is not None:
                        sequence = p['sequence']
                        table = tables[product][WEEKDAYS[day.weekday()]]
                        validate_sequence(table, sequence, range(1, jobs+1))
                        cmax = makespan(table, sequence, validate=False)
                        if 'makespan' in p and cmax != p['makespan']:
                            issue('makespan_mismatch', ds, product=product)
                    else:
                        sequence = p['sequence']
                        if sorted(sequence) != list(range(1, jobs+1)):
                            raise ValueError('Job 1..N 집합 불일치')
                        cmax = p['makespan']
                    costs = production_cost(product, cmax, rules)
                except (KeyError, ValueError, TypeError) as exc:
                    issue('invalid_sequence', ds, product=product, reason=str(exc)); continue
                for m in MATERIALS:
                    inventory[m] -= needed[m]
                    consumption[m] += needed[m]
                inventory[product] += qty
                if inventory[product] > rules['max_stock']:
                    issue('production_max_stock_exceeded', ds, product=product)
                made[product] = qty
                for key, cost in costs.items(): row[key] += cost
        def sell():
            for product in PRODUCTS:
                value = demand.get(product, {}).get(ds)
                if value is None or isinstance(value, bool) or not math.isfinite(value) or value < 0:
                    issue('missing_or_invalid_demand', ds, product=product); continue
                value = math.floor(value)
                if product == 'P1' and not calendar.is_session(day) and value:
                    issue('nonzero_closed_day_demand', ds, product=product); continue
                discount = (discounts or {}).get(product, {}).get(ds, 0)
                if not math.isfinite(discount) or not 0 <= discount <= 1:
                    issue('invalid_discount', ds, product=product); continue
                sales[product] = min(inventory[product], value)
                lost[product] = value-sales[product]
                inventory[product] -= sales[product]
                row['revenue'] += sales[product] * rules['price'][product] * (1-discount)
                row['shortage'] += lost[product] * rules['shortage_unit']
        if rules['receipt_before_production']: receipts()
        if rules['production_before_sales']: produce(); sell()
        else: sell(); produce()
        if not rules['receipt_before_production']: receipts()
        if all(made[p] > 0 for p in PRODUCTS):
            row['setup'] += rules.get('joint_production_cost', 0)
        for product in PRODUCTS:
            row['fg_holding'] += inventory[product] * rules['fg_holding']
            if inventory[product] > rules['max_stock']:
                issue('max_stock_exceeded', ds, product=product)
        for m in MATERIALS: row['material_holding'] += inventory[m] * rules['material_holding'][m]
        if terminal and day == last:
            row['terminal'] = -sum(inventory[k] * rules['salvage'][k] for k in inventory)
        row['profit'] = row['revenue'] - sum(row[k] for k in COST_KEYS)
        ledger.append(row)
        daily.append({'date': ds, 'opening': opening, 'receipts': received, 'consumption': consumption,
                      'production': made, 'sales': sales, 'lost_sales': lost, 'closing': inventory.copy()})
    return {'status': 'infeasible' if issues else 'feasible', 'issues': issues, 'daily': daily, 'ledger': ledger,
            'totals': summarize(ledger, state.get('balance', 0)), 'closing_inventory': inventory,
            'outstanding_orders': [o for o in valid_orders if o['arrival'] > last.isoformat()],
            'unresolved_rules': rules['unresolved'], 'profit_scope': 'incremental_from_state_date',
            'execution_basis': 'reported_production_and_realized_sales_replay' if observed_execution else 'planned_sequence_simulation'}
