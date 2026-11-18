"""Replay and accounting checks; uses the one production simulation engine."""
import math
from result.simulation import simulate
from result.profit import COST_KEYS, PRODUCTS, MATERIALS


def verify(result, observed_ledger=None):
    errors = list(result['issues'])
    for row in result['daily']:
        for m in MATERIALS:
            expected = row['opening'][m]+row['receipts'][m]-row['consumption'][m]
            if expected != row['closing'][m] or row['closing'][m] < 0:
                errors.append({'code': 'material_balance', 'date': row['date'], 'material': m})
        for p in PRODUCTS:
            expected = row['opening'][p]+row['production'][p]-row['sales'][p]
            if expected != row['closing'][p] or row['closing'][p] < 0:
                errors.append({'code': 'fg_balance', 'date': row['date'], 'product': p})
    for row in result['ledger']:
        if not math.isclose(row['profit'], row['revenue']-sum(row[k] for k in COST_KEYS), rel_tol=0, abs_tol=1e-6):
            errors.append({'code': 'daily_profit', 'date': row['date']})
    if not math.isclose(sum(row['profit'] for row in result['ledger']), result['totals']['profit'], rel_tol=0, abs_tol=1e-5):
        errors.append({'code': 'total_profit'})
    for key in ('revenue', *COST_KEYS):
        if not math.isclose(sum(row[key] for row in result['ledger']), result['totals'].get(key, math.nan), rel_tol=0, abs_tol=1e-5):
            errors.append({'code': 'ledger_subtotal', 'field': key})
    totals = result['totals']
    if not math.isclose(sum(totals[k] for k in COST_KEYS), totals.get('total_cost', math.nan), rel_tol=0, abs_tol=1e-5):
        errors.append({'code': 'total_cost'})
    if not math.isclose(totals['opening_balance']+totals['profit'], totals.get('closing_balance', math.nan), rel_tol=0, abs_tol=1e-5):
        errors.append({'code': 'closing_balance'})
    differences = []
    if observed_ledger is not None:
        predicted = {r['date']: r for r in result['ledger']}
        for actual in observed_ledger:
            if actual['date'] not in predicted:
                differences.append({'date': actual['date'], 'reason': 'no_simulated_day'}); continue
            for key in ('revenue', *COST_KEYS, 'profit'):
                if key in actual:
                    differences.append({'date': actual['date'], 'field': key, 'delta': predicted[actual['date']][key]-actual[key]})
    complete = bool(observed_ledger) and len({r['date'] for r in observed_ledger}) == len(observed_ledger) and \
        {r['date'] for r in observed_ledger if 'profit' in r} == {r['date'] for r in result['ledger']}
    return {'passed': not errors, 'errors': errors, 'observed_ledger_compared': observed_ledger is not None,
            'ledger_differences': differences, 'actual_profit_validated': complete and not errors and
            all(abs(r.get('delta', 1)) < 1e-6 for r in differences)}


def game_ledger(document):
    """Normalize the visible ledger, preserving its stated amounts separately from formulas."""
    import re
    from decimal import Decimal
    from prove.prove_validator import game_rows, game_integer
    from settings.time import parse_date
    daily, facts = {}, {'production': {}, 'sales': {}, 'discounts': {}, 'fg_stock': {}, 'material_stock': {}, 'stockouts': {}, 'entries': []}
    for item in game_rows(document, 'LEDGER_ENTRIES'):
        day, action = item['date'], item['action']
        parse_date(day)
        row = daily.setdefault(day, {'date': day, 'revenue': 0, **{k: 0 for k in COST_KEYS}})
        revenue, expense = game_integer(item['revenue']), game_integer(item['expense'])
        row['revenue'] += revenue
        description = item['description']
        fact = {'date': day, 'action': action, 'observed_revenue': revenue, 'observed_expense': expense}
        if action.startswith('PRODUCTION_') and action != 'PRODUCTION_JOB_CHANGE':
            p = action.removeprefix('PRODUCTION_')
            if p not in PRODUCTS: raise ValueError(f'미등록 Ledger 제품: {p}')
            match = re.fullmatch(r'(\d+) items \(labor: (\d+), ext: (\d+), setup: (\d+)\)', description)
            if not match: raise ValueError('Ledger 생산 설명 형식 불일치')
            qty, labor, extra, setup = map(int, match.groups())
            row['setup'] += setup; row['labor'] += expense-setup
            facts['production'][(day, p)] = {'quantity': qty, 'base_labor': labor, 'extra_labor': extra, 'setup': setup, 'expense': expense}
            fact['description_amount'] = labor+extra+setup
        elif action.startswith('SALES_INVENTORY_') or action.startswith('MATERIAL_INVENTORY_'):
            match = re.fullmatch(r'(\d+) items \* \$(\d+(?:\.\d+)?)', description)
            if not match: raise ValueError('Ledger 보유비 설명 형식 불일치')
            qty, unit = int(match[1]), Decimal(match[2])
            is_fg = action.startswith('SALES_')
            target = action.rsplit('_', 1)[1]
            if target not in (PRODUCTS if is_fg else MATERIALS): raise ValueError('미등록 보유 대상')
            facts['fg_stock' if is_fg else 'material_stock'][(day, target)] = qty
            row['fg_holding' if is_fg else 'material_holding'] += expense
            fact['description_amount'] = float(qty*unit)
        elif action.startswith('SALES_'):
            p = action.removeprefix('SALES_')
            match = re.fullmatch(r'(\d+) items \* \$(\d+(?:\.\d+)?), dc (\d+(?:\.\d+)?)', description)
            if p not in PRODUCTS or not match: raise ValueError('Ledger 판매 설명 형식 불일치')
            qty, price, dc = int(match[1]), Decimal(match[2]), Decimal(match[3])
            if not 0 <= dc <= 1: raise ValueError('관측 할인율 범위 오류')
            facts['discounts'][(day,p)] = float(dc)
            facts['sales'][(day, p)] = qty
            fact['description_amount'] = float(qty*price*(1-dc))
        elif action.startswith('STOCKOUT_'):
            p=action.removeprefix('STOCKOUT_')
            match=re.fullmatch(r'(\d+) items \* \$(\d+(?:\.\d+)?)',description)
            if p not in PRODUCTS or not match:raise ValueError('Ledger 품절비 설명 형식 불일치')
            qty,unit=int(match[1]),Decimal(match[2])
            row['shortage']+=expense
            facts['stockouts'][(day,p)]={'quantity':qty,'unit_cost':float(unit),'expense':expense}
            fact['description_amount']=float(qty*unit)
        elif action.startswith('MATERIAL_PURCHASE_'):
            match = re.fullmatch(r'(\d+) items \* \$(\d+(?:\.\d+)?) \+ \$(\d+(?:\.\d+)?)', description)
            if not match: raise ValueError('Ledger 구매 설명 형식 불일치')
            qty, price, fee = int(match[1]), Decimal(match[2]), Decimal(match[3])
            row['ordering'] += float(fee); row['purchase'] += expense-float(fee)
            fact['description_amount'] = float(qty*price+fee)
        elif action == 'PRODUCTION_JOB_CHANGE' and expense == 0 and revenue == 0:
            fact['description_amount'] = 0
        else:
            raise ValueError(f'지원하지 않는 실측 Ledger action: {action}')
        fact['amount_matches_description'] = fact.get('description_amount') == (revenue if action.startswith('SALES_') and not action.startswith('SALES_INVENTORY_') else expense)
        facts['entries'].append(fact)
    for row in daily.values():
        row['profit'] = row['revenue']-sum(row[k] for k in COST_KEYS)
    return [daily[d] for d in sorted(daily)], facts


def validate_game_status(document, rules, calendar=None, tables=None):
    """Replay visible transactions, not an invented historical demand or CUSTOM sequence."""
    from collections import defaultdict
    from copy import deepcopy
    from datetime import date, timedelta
    from decimal import Decimal, ROUND_HALF_UP
    from prove.prove_validator import game_rows, game_integer, game_signed_integer, game_orders, game_state
    from result.profit import production_cost
    from settings.time import MarketCalendar, date_range
    observed_ledger, facts = game_ledger(document)
    if not observed_ledger: raise ValueError('실제 Ledger 없음')
    first, last = (date.fromisoformat(observed_ledger[i]['date']) for i in (0, -1))
    dates = date_range(first, last)
    if len(dates) != len(observed_ledger): raise ValueError('실측 Ledger 중간 날짜 누락')
    calendar = calendar or MarketCalendar(first, last)
    checks = []
    round2 = lambda v: float(Decimal(str(v)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
    def check(name, actual, calculated, **details):
        delta = float(calculated)-float(actual)
        checks.append({'name': name, 'observed': actual, 'calculated': calculated,
                       'delta': delta, 'matched': abs(delta) < 1e-5, **details})
    for entry in facts['entries']:
        check('ledger_description', entry['observed_revenue'] if entry['action'].startswith('SALES_') and not entry['action'].startswith('SALES_INVENTORY_') else entry['observed_expense'],
              entry['description_amount'], date=entry['date'], action=entry['action'])
    production = []
    quantities = defaultdict(int)
    for row in game_rows(document, 'PRODUCTION_PLANS'):
        if row['status'] != 'Produced': continue
        p, day = row['product'], row['date']
        planned_jobs, qty = game_integer(row['planned_jobs']), game_integer(row['produced_qty'])
        jobs=qty//rules['items_per_job']
        check('job_quantity', qty, jobs*rules['items_per_job'], date=day, product=p)
        check('production_within_planned_jobs',1,int(jobs<=planned_jobs),date=day,product=p,planned_jobs=planned_jobs,executed_jobs=jobs)
        if planned_jobs:
            check('production_target_ratio',float(row['target_ratio_pct']),round2(100*qty/(planned_jobs*rules['items_per_job'])),date=day,product=p)
        quantities[(day, p)] += qty
        cmax = game_integer(row['makespan']) if row['makespan'] not in ('NULL', 'None', '') else None
        if qty and cmax is None: raise ValueError('실행 생산의 관측 Makespan 누락')
        production.append({'date': day, 'product': p, 'jobs': jobs, 'produced_qty': qty,
                           'makespan': cmax, 'observed': True,'planned_jobs':planned_jobs})
        if (day, p) not in facts['production']: raise ValueError('생산에 대응하는 Ledger 누락')
        cost = production_cost(p, cmax or 0, rules, active=qty > 0)
        check('production_ledger_quantity', facts['production'][(day, p)]['quantity'], qty, date=day, product=p)
        check('production_cost', facts['production'][(day, p)]['expense'], cost['setup']+cost['labor'], date=day, product=p)
    sales, made = defaultdict(int), defaultdict(int)
    for row in game_rows(document, 'SALES_MOVEMENTS'):
        p = row['product']
        if row['sales_date'] not in ('NULL', 'None', ''): sales[(row['sales_date'], p)] += game_integer(row['sales_qty'])
        if row['production_date'] not in ('NULL', 'None', ''): made[(row['production_date'], p)] += game_integer(row['production_qty'])
    # First closing stock + visible sales - production reconstructs opening FG.
    # This is an explicit reconstruction, not an independent opening stock observation.
    inventory = {p: facts['fg_stock'][(str(first), p)]+sales[(str(first), p)]-quantities[(str(first), p)] for p in PRODUCTS}
    material_in, material_out = defaultdict(int), defaultdict(int)
    in_by_day, out_by_day, out_by_product = defaultdict(int), defaultdict(int), defaultdict(int)
    for row in game_rows(document, 'MATERIAL_MOVEMENTS'):
        m = row['material']
        if row['in_date'] not in ('NULL', 'None', ''):
            qty = game_integer(row['in_qty']); material_in[m] += qty; in_by_day[(row['in_date'], m)] += qty
            if date.fromisoformat(row['in_date']) < first: inventory[m] = inventory.get(m, 0)+qty
        if row['out_date'] not in ('NULL', 'None', ''):
            qty = game_integer(row['out_qty']); material_out[m] += qty; out_by_day[(row['out_date'], m)] += qty
            out_by_product[(row['out_date'], row['product'], m)] += qty
            if date.fromisoformat(row['out_date']) < first: inventory[m] = inventory.get(m, 0)-qty
    if set(inventory) != set((*PRODUCTS, *MATERIALS)): raise ValueError('초기 자재 이동 기록 부족')
    realized = {p: {} for p in PRODUCTS};replay_demand={p:{} for p in PRODUCTS}
    for day in dates:
        ds = str(day)
        for p in PRODUCTS:
            # An absent zero-sale line is allowed only with an explicit zero-production/stock ledger record.
            if (ds, p) not in facts['sales'] and not (quantities[(ds, p)] == 0 and facts['fg_stock'].get((ds, p)) == 0):
                raise ValueError(f'일별 실제 판매 기록 부족: {ds}/{p}')
            realized[p][ds] = sales[(ds, p)]
            stockout=facts['stockouts'].get((ds,p),{})
            replay_demand[p][ds]=realized[p][ds]+stockout.get('quantity',0)
            if stockout:
                check('stockout_unit_cost',stockout['unit_cost'],rules['shortage_unit'],date=ds,product=p)
            check('daily_sales', facts['sales'].get((ds, p), 0), sales[(ds, p)], date=ds, product=p)
            check('production_movements', made[(ds, p)], quantities[(ds, p)], date=ds, product=p)
            for m in MATERIALS:
                check('bom_by_product', out_by_product[(ds, p, m)], quantities[(ds, p)]*rules['bom'][p][m], date=ds, product=p, material=m)
    replay_rules = deepcopy(rules)
    # The visible purchase entry bundles variable and fixed charges on receipt day.
    replay_rules.update(purchase_timing='receipt', ordering_timing='receipt')
    opening = {'date': str(first), 'inventory': inventory, 'orders': game_orders(document), 'production': []}
    sim = simulate(opening, replay_demand, production, [], replay_rules, calendar, end=last, observed_execution=True,
                   discounts={p:{d:r for (d,product),r in facts['discounts'].items() if product==p} for p in PRODUCTS})
    proof = verify(sim, observed_ledger)
    for row in sim['daily']:
        ds = row['date']
        for p in PRODUCTS: check('closing_fg', facts['fg_stock'][(ds, p)], row['closing'][p], date=ds, product=p)
        for m in MATERIALS:
            check('closing_material', facts['material_stock'][(ds, m)], row['closing'][m], date=ds, material=m)
            check('material_consumption', out_by_day[(ds, m)], row['consumption'][m], date=ds, material=m)
            check('material_receipts', in_by_day[(ds, m)], row['receipts'][m], date=ds, material=m)
    for row in game_rows(document, 'MATERIAL_STOCK_SUMMARY'):
        m = row['material']
        check('material_total_in', game_integer(row['total_in']), material_in[m], material=m)
        check('material_total_out', game_integer(row['total_out']), material_out[m], material=m)
        check('current_material', game_integer(row['current']), sim['closing_inventory'][m], material=m)
    for row in game_rows(document, 'SALES_STOCK_SUMMARY'):
        p = row['product']
        check('fg_total_in', game_integer(row['total_in']), sum(q for (d, product), q in made.items() if product == p), product=p)
        check('fg_total_out', game_integer(row['total_out']), sum(realized[p].values()), product=p)
        check('current_fg', game_integer(row['current']), sim['closing_inventory'][p], product=p)
    for o in game_orders(document):
        lead = rules['lead'][o['material']][o['mode']]
        check('order_lead_days', (date.fromisoformat(o.get('scheduled_arrival',o['arrival']))-date.fromisoformat(o['date'])).days, lead, order_id=o['id'])
        if o['delivered_date'] is not None:
            check('delivered_quantity', o['quantity'], in_by_day[(o['arrival'], o['material'])], order_id=o['id'])
    source_discrepancies = []
    round2 = lambda v: float(Decimal(str(v)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
    for row in game_rows(document, 'PRODUCTION_PERFORMANCE'):
        p = row['product']; executed = [r for r in production if r['product'] == p and r['produced_qty']]
        count = len(executed)
        if not count: raise ValueError('생산 통계 검증 표본 없음')
        qty = sum(r['produced_qty'] for r in executed)
        span = sum(r['makespan'] for r in executed)
        raw_extra = sum(max(0, r['makespan']-rules['regular_capacity']) for r in executed)/count
        expense = sum(v['expense'] for (d, product), v in facts['production'].items() if product == p)
        extra_paid = sum(v['extra_labor'] for (d, product), v in facts['production'].items() if product == p)/count
        for key, value in [('total_production_qty', qty), ('avg_makespan_per_job', round2(span/(qty/rules['items_per_job']))),
                           ('std_capacity', rules['regular_capacity']), ('avg_extra_time', round2(raw_extra)), ('avg_unit_cost', round2(expense/qty))]:
            check('production_performance_'+key, float(row[key]), value, product=p)
        reported = float(row['avg_extra_cost'])
        raw_formula = round2(raw_extra*rules['labor_per_100']/100*(rules['overtime_multiplier']-1))
        check('dashboard_raw_extra_formula', reported, raw_formula, product=p)
        if abs(reported-round2(extra_paid)) > .005:
            source_discrepancies.append({'field': 'PRODUCTION_PERFORMANCE.avg_extra_cost', 'product': p,
                'reported': reported, 'ledger_average_extra_cost': round2(extra_paid), 'raw_makespan_formula': raw_formula,
                'reason': 'dashboard matches unfloored Makespan excess; actual ledger floors Makespan/100 before labor charges'})
    summary = document['sections']['LEDGER_SUMMARY']['values']
    raw_entries = game_rows(document, 'LEDGER_ENTRIES')
    for key, field, raw in [('total_revenue','revenue',sum(game_integer(r['revenue']) for r in raw_entries)),
                            ('total_expense','total_cost',sum(game_integer(r['expense']) for r in raw_entries)),
                            ('net_profit','profit',sum(game_integer(r['revenue'])-game_integer(r['expense']) for r in raw_entries))]:
        check('ledger_summary_'+key, game_signed_integer(summary[key]), raw)
        check('simulation_summary_'+key, game_signed_integer(summary[key]), sim['totals'][field])
    check('profit_margin_pct', float(summary['profit_margin_pct']), round2(sim['totals']['profit']/sim['totals']['revenue']*100))
    demand_metrics = []
    for row in game_rows(document, 'DEMAND_METRICS'):
        p = row['product']; inferred = game_integer(row['total_forecast'])-int(row['forecast_minus_actual'])
        demand_metrics.append({'product': p, 'reported_total_forecast': game_integer(row['total_forecast']),
            'inferred_total_actual_from_metrics': inferred, 'observed_sales': sum(realized[p].values()),
            'difference_inferred_demand_minus_sales': inferred-sum(realized[p].values()), 'daily_true_demand_validated': False})
    promotions = document['sections']['SALES_PROMOTIONS']
    if promotions['values'].get('rows') != '0' or promotions['rows']:
        raise ValueError('할인 실측 기록은 별도 검증 필요')
    financial_match = proof['passed'] and proof['actual_profit_validated'] and all(c['matched'] for c in checks)
    auto_sequence_audit=[]
    if tables is not None:
        from model.production.makespan import WEEKDAYS,makespan
        from model.production.spt import sequence
        for row in game_rows(document,'PRODUCTION_PLANS'):
            if row['status']!='Produced' or row['type']!='AUTO' or row['algo']!='SPT':continue
            jobs=game_integer(row['produced_qty'])//rules['items_per_job']
            table=tables[row['product']][WEEKDAYS[date.fromisoformat(row['date']).weekday()]]
            canonical=sequence(table,range(1,jobs+1),machine=0)
            span=makespan(table,canonical)
            witness=canonical if span==game_integer(row['makespan']) else None
            trials=1
            if witness is None:
                from itertools import groupby
                import random
                groups=[list(g) for key,g in groupby(canonical,key=lambda j:table[j][0])]
                rng=random.Random(42)
                for trials in range(2,2001):
                    candidate=[]
                    for group in groups:
                        part=group.copy();rng.shuffle(part);candidate.extend(part)
                    if makespan(table,candidate,validate=False)==game_integer(row['makespan']):
                        witness=candidate;break
            auto_sequence_audit.append({'date':row['date'],'product':row['product'],
                'planned_jobs':game_integer(row['planned_jobs']),'executed_jobs':jobs,
                'reported_makespan':game_integer(row['makespan']),'canonical_spt_m1_makespan':span,
                'canonical_match':span==game_integer(row['makespan']),
                'matched':witness is not None,'spt_m1_consistent':witness is not None,
                'sequence_witness':witness,'trials':trials,'seed':42,'original_order_uniquely_identified':False,
                'scope':'SPT M1; only equal M1-duration jobs permuted. Retrospective feasibility witness, not a claim of the unique original order.'})
    return {'status': ('matched_with_source_discrepancies' if source_discrepancies else 'matched') if financial_match else 'mismatch',
        'financial_reconciliation': financial_match, 'source': document['source'],
        'section_coverage': {name: {'rows': len(section['rows']), 'keys': list(section['values'])} for name, section in document['sections'].items()},
        'period': {'start': str(first), 'end': str(last)}, 'checks': checks, 'source_discrepancies': source_discrepancies,
        'demand_metrics': demand_metrics, 'observed_ledger': observed_ledger, 'proof': proof, 'simulation': sim,
        'normalized_current_state': {k: v for k, v in game_state(document).items() if k != 'observed_game'},
        'replay_rules': replay_rules, 'opening_state': opening,
        'auto_sequence_audit':auto_sequence_audit,
        'evidence_basis': {'production_quantities': 'observed; planned jobs separated from executed jobs', 'makespans': 'reported; original JobID order/sort machine/tie handling not recorded',
            'sales': 'observed_realized_sales_not_true_demand', 'opening_fg': 'reconstructed_from_first_closing_stock_and_visible_movements',
            'opening_materials': 'observed_initial_material_movements', 'costs': 'recalculated_from_rules_and_observed_inputs'},
        'unverified': ['original_job_sequences_and_independent_makespans', 'daily_true_demand_outside_explicit_stockout_ledger',
                       'intraday_snapshot_timestamp', 'future_plans_and_pending_receipts', 'unobserved_discount_and_endgame_rules']}


def validate_production_strategies(document, rules, tables, calendar=None):
    """Observed-quantity sequencing and common-input lot comparisons, using the existing ledger.

    Realized sales are a fixed comparison workload, not reconstructed true demand or a forecast.
    Procurement is held fixed. Infeasible lots remain visible; no repair or new optimizer is added.
    """
    from time import perf_counter
    from datetime import date
    from model.production import lot_sizing
    from model.production.makespan import WEEKDAYS, validate_sequence, makespan
    from result.profit import production_cost
    from settings.time import MarketCalendar
    start_time = perf_counter()
    observed = validate_game_status(document, rules, calendar)
    first, last = (date.fromisoformat(observed['period'][k]) for k in ('start', 'end'))
    calendar = calendar or MarketCalendar(first, last)
    replay_rules = observed['replay_rules']
    opening = observed['opening_state']
    demand = {p: {row['date']: row['sales'][p] for row in observed['simulation']['daily']} for p in PRODUCTS}
    quantities = [{'date': row['date'], 'product': row['product'], 'jobs': int(row['planned_jobs']),
                   'reported_makespan': int(row['makespan']) if row['makespan'] not in ('NULL', 'None', '') else 0}
                  for row in document['sections']['PRODUCTION_PLANS']['rows'] if row['status'] == 'Produced']
    cache = {}; sequencing_rows = []; sequence_simulations = []
    for strategy in lot_sizing.SEQUENCERS:
        plan = []; rows = []
        for record in sorted(quantities, key=lambda row: (row['date'], row['product'])):
            p, ds, jobs = record['product'], record['date'], record['jobs']
            day = date.fromisoformat(ds); table = tables[p][WEEKDAYS[day.weekday()]]
            t0 = perf_counter()
            seq = lot_sizing.sequence_jobs(table, jobs, strategy, cache, (p, day.weekday()))
            elapsed = perf_counter()-t0
            validate_sequence(table, seq['sequence'], range(1, jobs+1))
            if seq['makespan'] != makespan(table, seq['sequence']): raise ValueError('순서 평가 Makespan 불일치')
            cost = production_cost(p, seq['makespan'], replay_rules, active=jobs > 0)
            rows.append(dict(record, strategy=strategy, makespan=seq['makespan'], sequence=seq['sequence'],
                quantity=jobs*rules['items_per_job'], raw_overtime=max(0, seq['makespan']-rules['regular_capacity']),
                paid_overtime_units=max(0, seq['makespan']//100-int(rules['regular_capacity']//100)),
                setup=cost['setup'], labor=cost['labor'], runtime_seconds=elapsed))
            if jobs: plan.append(dict(date=ds, product=p, jobs=jobs, **seq))
        simulation = simulate(opening, demand, plan, [], replay_rules, calendar, end=last, tables=tables)
        proof = verify(simulation)
        sequencing_rows.extend(rows)
        sequence_simulations.append({'strategy': strategy, 'production': plan, 'simulation': simulation, 'proof': proof,
            'makespan_sum': sum(row['makespan'] for row in plan),
            'profit_difference_from_observed': simulation['totals']['profit']-observed['simulation']['totals']['profit']})
    comparisons = {p: lot_sizing.compare(demand[p], opening, p, replay_rules, calendar, tables, cache)
                   for p in PRODUCTS}
    paired_lots = []
    for policy in lot_sizing.LOT_POLICIES:
        for strategy in lot_sizing.SEQUENCERS:
            identifier = f'{policy}:{strategy}'
            pair = [next(c for c in comparisons[p] if c['id'] == identifier) for p in PRODUCTS]
            if not all(c['selectable'] for c in pair):
                paired_lots.append({'id': identifier, 'status': 'algorithm_failed', 'candidates': pair}); continue
            plan = [r for c in pair for r in c['production']]
            simulation = simulate(opening, demand, plan, [], replay_rules, calendar, end=last, tables=tables)
            stage_cost = sum(c['metrics']['production_fg_shortage_cost'] for c in pair)
            ledger_stage_cost = sum(simulation['totals'][k] for k in ('setup', 'labor', 'fg_holding', 'shortage'))
            paired_lots.append({'id': identifier, 'status': simulation['status'], 'production': plan,
                'runtime_seconds': sum(c['runtime_seconds'] for c in pair), 'simulation': simulation,
                'proof': verify(simulation), 'stage_cost': stage_cost, 'ledger_stage_cost': ledger_stage_cost,
                'stage_cost_matches_full_execution': stage_cost == ledger_stage_cost if simulation['status'] == 'feasible' else None,
                'makespan_sum': sum(row['makespan'] for row in plan),
                'jobs': {p: sum(row['jobs'] for row in plan if row['product'] == p) for p in PRODUCTS}})
    return {'status': 'evaluated', 'period': observed['period'], 'observed_validation': observed,
        'opening_state': opening, 'demand': demand, 'rules': replay_rules,
        'comparisons': comparisons, 'sequencing_rows': sequencing_rows,
        'fixed_quantity_comparisons': sequence_simulations, 'paired_lot_comparisons': paired_lots,
        'runtime_seconds': perf_counter()-start_time,
        'evidence_basis': {'observed': 'original production quantities, reported Makespans, realized sales, orders and ledger',
            'counterfactual': 'new sequences and lot schedules simulated with identical opening stocks, sales workload and orders',
            'not_validated': 'historical CUSTOM sequences; actual true demand and realized profit under alternative policies'},
        'limitations': observed['unverified']}


def verify_inventory_plan(candidate, state, production, rules):
    """Check existing MRP/lot/ordering contracts and simulation, without optimizing orders."""
    from datetime import date, timedelta
    from model.inventory.eoq_rop import parameters
    req = candidate['requirements']; receipts = candidate['receipts']
    sim = candidate['comparison_simulation']; errors = []
    dates = sorted(req['gross']['M1'])
    gross = {m: {d: 0 for d in dates} for m in MATERIALS}
    for row in [*state.get('production', []), *production]:
        if row['date'] not in dates: continue
        for m in MATERIALS:
            gross[m][row['date']] += row['jobs']*rules['items_per_job']*rules['bom'][row['product']][m]
    if gross != req['gross']: errors.append('gross_BOM_mismatch')
    downstream = {}; coverage = {}; parameters_by_material = {}
    for m in MATERIALS:
        downstream[m] = {}; requested = 0; required = 0; stock = state['inventory'][m]
        for row in receipts[m]:
            if (row['date'] not in dates or row['date'] in downstream[m] or
                    type(row['quantity']) is not int or row['quantity'] <= 0):
                errors.append('invalid_receipt_contract:'+m)
            downstream[m][row['date']] = row['quantity']
        for ds in dates:
            net = req['net'][m][ds]
            if type(net) is not int or net < 0: errors.append('invalid_net:'+m)
            requested += downstream[m].get(ds, 0); required += net
            if requested < required: errors.append('lot_cumulative_undercoverage:'+m+':'+ds)
            offset = 0 if rules['receipt_before_production'] else 1
            stock += sum(o['quantity'] for o in state.get('orders', []) if o['material'] == m
                         and str(date.fromisoformat(o['arrival'])+timedelta(days=offset)) == ds)
            safety_from = req.get('safety_replenishment_from', {}).get(m, state['date'])
            safety_until = req.get('safety_replenishment_until', {}).get(m, dates[-1])
            target = candidate['buffer'][m] if safety_from <= ds <= safety_until else 0
            expected_net = max(0, gross[m][ds] + target - stock)
            if net != expected_net: errors.append('netting_mismatch:'+m+':'+ds)
            stock += net-gross[m][ds]
            if stock != req['projected_with_planned_receipts'][m][ds]: errors.append('MRP_projection_mismatch:'+m+':'+ds)
        coverage[m] = {'net_requirement': required, 'requested_receipts': requested,
                       'lot_excess_over_net': requested-required}
        parameters_by_material[m] = parameters(sum(gross[m].values())/max(1,len(dates)),
            rules['order_cost'][m]['normal'], rules['material_holding'][m], rules['lead'][m]['normal'], candidate['buffer'][m])
    for order in candidate['comparison_order_plan']['orders']:
        if (order['date'] < state['date'] or date.fromisoformat(order['arrival']) !=
            date.fromisoformat(order['date'])+timedelta(days=rules['lead'][order['material']][order['mode']])):
            errors.append('invalid_order_contract')
    shortfall = {p: sum(row['jobs']*rules['items_per_job'] for row in [*state.get('production', []), *production]
                         if row['product'] == p and row['date'] in dates)
                    -sum(day['production'][p] for day in sim['daily']) for p in PRODUCTS}
    deficits = {m: [{'date':day['date'], 'quantity':candidate['buffer'][m]-day['closing'][m]}
                    for day in sim['daily'] if day['closing'][m] < candidate['buffer'][m]] for m in MATERIALS}
    proof = verify(sim)
    # Rule infeasibility is an execution result, not a malformed interface. Balance errors still fail the contract.
    balance_errors = [e for e in proof['errors'] if e['code'] in
                      ('material_balance','fg_balance','daily_profit','total_profit','ledger_subtotal','total_cost','closing_balance')]
    errors.extend(balance_errors)
    return {'contract_passed': not errors, 'errors': errors, 'simulation_proof': proof,
            'downstream_net_input': downstream, 'coverage': coverage,
            'EOQ_ROP_diagnostic_gross_mean': parameters_by_material,
            'ROP_scope': '재고 포지션 기반 ROP 보충 요청 → 선택 발주 알고리즘 실행' if candidate['id'].split('.')[0]=='rop' else '다른 재고 정책 비교를 위한 ROP 진단값',
            'production_shortfall': shortfall,
            'material_shortage_events': [i for i in sim['issues'] if i['code'] == 'material_shortage'],
            'safety_deficits': deficits,
            'ending_material_above_buffer': {m: max(0,sim['closing_inventory'][m]-candidate['buffer'][m]) for m in MATERIALS},
            'ending_FG': {p: sim['closing_inventory'][p] for p in PRODUCTS},
            'lost_sales': {p:sum(day['lost_sales'][p] for day in sim['daily']) for p in PRODUCTS},
            'safety_target_met': not any(deficits.values())}


def validate_ordering_strategies(validation, observed, tables, compare_orders):
    """Frozen inventory inputs plus retrospective replacement of the original manual M1 decision."""
    from copy import deepcopy
    from datetime import date, timedelta
    from model.ordering import normal_emergency, ordering_optimization
    from model.inventory import mrp, eoq_rop, dynamic_lot
    from settings.time import MarketCalendar, date_range
    rules=validation['rules']; state=validation['scenario_state']; demand=validation['demand']
    last=validation['period']['end']; calendar=MarketCalendar(date.fromisoformat(state['date']),date.fromisoformat(last))
    output=[]

    def audit(candidate, receipts, decision_date, end):
        orders=candidate['orders']; errors=[]
        if len({o['id'] for o in orders})!=len(orders): errors.append('duplicate_order_id')
        if len({(o['material'],o['mode'],o['date'],o['arrival']) for o in orders})!=len(orders): errors.append('duplicate_order_option')
        for order in orders:
            if order['mode'] not in ('normal','urgent'): errors.append('non_manual_mode')
            if order['date'] < decision_date: errors.append('past_order')
            if order['arrival'] > end: errors.append('new_arrival_after_horizon')
            if date.fromisoformat(order['arrival']) != date.fromisoformat(order['date'])+timedelta(days=rules['lead'][order['material']][order['mode']]):
                errors.append('lead_mismatch')
        covered=True
        for m in MATERIALS:
            for ds in sorted({row['date'] for row in receipts[m]}):
                need=sum(row['quantity'] for row in receipts[m] if row['date']<=ds)
                received=sum(o['quantity'] for o in orders if o['material']==m and
                    str(date.fromisoformat(o['arrival'])+timedelta(days=0 if rules['receipt_before_production'] else 1))<=ds)
                if received<need: covered=False
        proof=verify(candidate['simulation'])
        return {'passed':not errors and (not candidate['selectable'] or (covered and proof['passed'])),
                'errors':errors,'required_receipts_covered':covered,'simulation_proof':proof}

    for inventory in validation['candidates']:
        candidates=compare_orders(inventory,[],state,demand,rules,calendar,tables,{},fixed_production=True)
        for candidate in candidates:
            candidate.update(case='current_committed_snapshot',inventory=inventory['id'],basis=validation['basis'])
            candidate['audit']=audit(candidate,inventory['receipts'],state['date'],last)
            output.append(candidate)

    # At the original decision date the 815,000 M1 order was a variable decision, not an existing commitment.
    historical=deepcopy(observed['opening_state']); historical['date']='2026-10-31'
    historical['orders']=[o for o in historical['orders'] if not (o['material']=='M1' and o['date']=='2026-10-31')]
    production=[]
    for row in validation['raw_state']['observed_game']['sections']['PRODUCTION_PLANS']['rows']:
        if row['status']=='Produced':
            production.append({'date':row['date'],'product':row['product'],'jobs':int(row['planned_jobs']),
                'produced_qty':int(row['produced_qty']),'makespan':int(row['makespan']) if row['makespan'] not in ('NULL','None','') else 0,'observed':True})
    # Cover every provided future plan as well; Nov-4 closing M1 is needed on Nov-5/6.
    historical['production']=production+deepcopy(state['production'])
    dates=date_range(date.fromisoformat(observed['period']['start']),date.fromisoformat(last))
    req=mrp.requirements([],historical,dates,rules)
    realized={p:{day['date']:day['sales'][p] for day in observed['simulation']['daily']} for p in PRODUCTS}
    for p in PRODUCTS: realized[p].update(demand[p])
    hist_last=last; historical_calendar=MarketCalendar(dates[0],dates[-1])
    dp_checks=[]
    for inventory_id in ('lfl.none','eoq.none','ww.none'):
        receipts={}
        for m in MATERIALS:
            if inventory_id=='lfl.none': receipts[m]=[{'date':d,'quantity':q} for d,q in req['net'][m].items() if q]
            else:
                function=eoq_rop.lots if inventory_id=='eoq.none' else dynamic_lot.lots
                receipts[m]=function(req['net'][m],rules['order_cost'][m]['normal'],rules['material_holding'][m])
        net={m:{row['date']:row['quantity'] for row in receipts[m]} for m in MATERIALS}
        dp_orders,dp_issues,dp_certificates=ordering_optimization._optimize_dp(net,historical,rules,hist_last)
        for identifier in ('normal_only','mixed','milp'):
            candidate=(ordering_optimization.optimize(net,historical,rules,hist_last) if identifier=='milp' else
                       normal_emergency.plan(receipts,historical,rules,allow_urgent=identifier=='mixed'))
            # Orders decided before Nov-1 become committed receipts in the existing four-day replay.
            replay=deepcopy(historical);replay['date']=observed['period']['start']
            replay['orders'].extend(candidate['orders'])
            sim=simulate(replay,realized,[],[],rules,historical_calendar,end=hist_last,observed_execution=True,tables=tables)
            candidate.update(id=identifier,case='retrospective_M1_decision',inventory=inventory_id,
                simulation=sim,metrics=sim['totals'],selectable=candidate['status']=='feasible' and sim['status']=='feasible',
                basis='counterfactual Oct-31 M1 order over ALL supplied Nov-1/7 plans: observed Nov-1/4 plus frozen future NEH/forecasts; not ex-ante',
                excess_M1_vs_minimum=sum(o['quantity'] for o in candidate['orders'] if o['material']=='M1')-sum(req['net']['M1'].values()))
            candidate['audit']=audit(candidate,receipts,historical['date'],hist_last)
            output.append(candidate)
            if identifier=='milp':
                milp_objective=sum(c['objective_excluding_constant_inventory'] for c in candidate['certificates'])
                dp_objective=sum(c['objective_excluding_constant_inventory'] for c in dp_certificates)
                dp_checks.append({'inventory':inventory_id,'orders':dp_orders,'issues':dp_issues,'certificates':dp_certificates,
                    'MILP_objective':milp_objective,'DP_objective':dp_objective,
                    'matched':not dp_issues and abs(milp_objective-dp_objective)<1e-5})
    fixtures=[]
    for due in ('2026-11-07','2026-11-14'):
        receipts={m:[] for m in MATERIALS};receipts['M2']=[{'date':due,'quantity':2000}]
        net={m:{row['date']:row['quantity'] for row in receipts[m]} for m in MATERIALS}
        results={name:(ordering_optimization.optimize(net,state,rules,due) if name=='milp' else
                      normal_emergency.plan(receipts,state,rules,allow_urgent=name=='mixed')) for name in ('normal_only','mixed','milp')}
        fixtures.append({'basis':'configured M2 net-need rule fixture, not observed game shortage','due':due,'quantity':2000,'results':results})
    passed=(observed['financial_reconciliation'] and all(c['audit']['passed'] for c in output)
            and all(c['matched'] for c in dp_checks)
            and fixtures[0]['results']['normal_only']['status']=='infeasible'
            and all(fixtures[0]['results'][k]['orders'][0]['mode']=='urgent' for k in ('mixed','milp')))
    return {'passed':passed,'comparisons':output,'historical_MRP':req,'DP_crosschecks':dp_checks,'M2_rule_fixtures':fixtures,
            'observed_totals':observed['simulation']['totals'],
            'historical_comparison_period':{'start':observed['period']['start'],'end':hist_last},
            'limits':['Historical M1 comparison uses later observed fixed workload, not a historical forecast.',
                      'M2 urgent purchase/fixed fees have no actual received ledger example in the supplied data.',
                      'AUTO excluded; current commitments preserved; production replanning not compared.']}
