"""Deterministic stress scenarios, not calibrated probability estimates."""
from copy import deepcopy
from datetime import date, timedelta
from result.simulation import simulate


def assess(state, demand, production, orders, rules, calendar, tables, *, discounts=None, terminal=False,
           replan=None, baseline_simulation=None):
    results = []
    cases = [('base', 1, None), ('demand_minus_10pct', .9, None), ('demand_plus_10pct', 1.1, None),
             ('p2_setup_pdf_2m', 1, ('setup', 2000000)), ('p2_setup_txt_4m', 1, ('setup', 4000000)),
             ('overtime_total_1x', 1, ('overtime', 1)), ('shortage_pdf_example_125', 1, ('shortage', 125)),
             ('receipts_after_production', 1, ('receipt', False)), ('purchase_on_receipt', 1, ('purchase', 'receipt')),
             ('lead_plus_one_day', 1, ('lead', 1))]
    for name, factor, change in cases:
        r, new_orders, new_state = deepcopy(rules), deepcopy(orders), deepcopy(state)
        if change:
            key, value = change
            if key == 'setup': r['setup']['P2'] = value
            elif key == 'overtime': r['overtime_multiplier'] = value
            elif key == 'shortage': r['shortage_unit'] = value
            elif key == 'receipt': r['receipt_before_production'] = value
            elif key == 'purchase': r['purchase_timing'] = value
            elif key == 'lead':
                for modes in r['lead'].values():
                    for mode in modes: modes[mode] += value
                for row in [*new_orders, *new_state.get('orders', [])]:
                    row['arrival'] = str(date.fromisoformat(row['arrival'])+timedelta(days=value))
                    if 'scheduled_arrival' in row:
                        row['scheduled_arrival'] = str(date.fromisoformat(row['scheduled_arrival'])+timedelta(days=value))
        changed = {p: {d: q*factor for d, q in path.items()} for p, path in demand.items()}
        sim = baseline_simulation if name=='base' and baseline_simulation is not None else simulate(
            new_state, changed, production, new_orders, r, calendar, discounts=discounts, tables=tables, terminal=terminal)
        row={'scenario':name, 'event_type':'hypothetical_stress', 'profit':sim['totals']['profit'],
             'status':sim['status'], 'issues':sim['issues'],
             'lost_sales':sum(sum(d['lost_sales'].values()) for d in sim['daily'])}
        if replan is not None and name in ('demand_minus_10pct','demand_plus_10pct'):
            try:
                plan=replan(deepcopy(changed))
                adjusted=simulate(new_state,changed,plan['production'],plan['orders'],r,calendar,
                                  discounts=discounts,tables=tables,terminal=terminal)
                row['response']={'status':adjusted['status'], 'profit':adjusted['totals']['profit'],
                    'delta_profit':adjusted['totals']['profit']-sim['totals']['profit'],
                    'recommended':adjusted['status']=='feasible' and (sim['status']!='feasible' or adjusted['totals']['profit']>sim['totals']['profit']),
                    'production_before':production, 'production_after':plan['production'],
                    'orders_before':orders, 'orders_after':plan['orders'],
                    'costs_before':sim['totals'], 'costs_after':adjusted['totals'],
                    'unavoidable_lost_sales':sum(sum(d['lost_sales'].values()) for d in adjusted['daily'])}
            except Exception as exc:
                row['response']={'status':'unavailable','reason':str(exc),'recommended':False}
        results.append(row)
    profits = sorted(row['profit'] for row in results)
    return {'distribution': 'hand-chosen stress cases; no probability calibration', 'scenarios': results,
            'minimum_profit': min(profits), 'mean_scenario_profit': sum(profits)/len(profits),
            'median_scenario_profit': (profits[(len(profits)-1)//2]+profits[len(profits)//2])/2,
            'infeasible_fraction': sum(r['status'] != 'feasible' for r in results)/len(results)}
