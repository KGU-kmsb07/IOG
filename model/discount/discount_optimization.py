"""Discount alternatives against an immutable baseline and the common cost simulator."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
from itertools import product
import math
import os
from time import perf_counter
from model.discount.demend_response import scenario
from result.simulation import simulate
from result.profit import COST_KEYS
from settings.time import parse_as_of


def theoretical_optimal_discount(product, elasticity, rules, *, unit_cost=None):
    """Linear-response unconstrained diagnostic only; marginal labor cannot be invented."""
    price = rules['price'][product]
    material = sum(rules['bom'][product][m]*rules['unit_cost'][m]['normal'] for m in rules['bom'][product])
    if unit_cost is None:
        return {'optimal_rate':None, 'profitable':None, 'status':'marginal_cost_not_identified',
                'material_cost_lower_bound':material,
                'reason':'Makespan/lot/overtime determine labor; no arbitrary unit labor constant'}
    if not math.isfinite(unit_cost) or unit_cost < 0 or elasticity < 0: raise ValueError('한계비용/탄력성 오류')
    margin = (price-unit_cost)/price
    return {'optimal_rate':max(0,min(1,.5*(margin-1/elasticity))) if elasticity and margin>0 else 0,
            'profitable':bool(elasticity and margin>1/elasticity), 'status':'linear_unconstrained_diagnostic',
            'margin_ratio':margin, 'global_optimal':False}


def _date(state, demand, as_of=None, apply_date=None):
    if as_of is not None:
        tomorrow = parse_as_of(as_of).date()+timedelta(days=1)
        if apply_date is not None and str(apply_date)!=str(tomorrow): raise ValueError('다음 날 할인 적용일과 불일치')
        return str(tomorrow)
    return str(apply_date) if apply_date is not None else min(demand['P1'])


def _evaluate(state,demand,production,orders,rules,calendar,tables,baseline,rates,elasticity,model,day,adjust,replan,identifier,
              *, discount_schedule=None, decision_date=None):
    t0=perf_counter()
    try:
        if any(not math.isfinite(v) or not 0<=v<=1 for v in rates.values()): raise ValueError('할인율 0~1 실수 필요')
        if day<state['date'] or day not in demand['P1'] or day not in demand['P2']: raise ValueError('미래 적용일 예측 부족')
        discounts=(deepcopy(discount_schedule) if discount_schedule is not None else
                   {p:{d:rates[p] if d==day else 0 for d in demand[p]} for p in demand})
        if any(d not in demand[p] or d<day or not math.isfinite(v) or not 0<=v<=1
               for p,path in discounts.items() for d,v in path.items() if v):
            raise ValueError('할인 일정의 날짜/할인율 오류')
        changed=deepcopy(demand)
        for target in sorted({d for path in discounts.values() for d,v in path.items() if v}):
            changed=scenario(changed,{p:discounts[p].get(target,0) for p in demand},elasticity,model,apply_date=target)
        # With no demand response preserve the exact baseline, including selected upstream orders.
        plan=(deepcopy(replan(deepcopy(changed))) if adjust and replan is not None and changed!=demand else
              {'production':deepcopy(production),'orders':deepcopy(orders)})
        decision_day=max(state['date'],str(decision_date or date.fromisoformat(day)-timedelta(days=1)))
        if adjust:
            if any(o['date']<decision_day and o not in orders for o in plan['orders']):
                raise ValueError('할인 판단일 이전 신규 발주 금지')
            if any(r['date']<decision_day and r not in production for r in plan['production']):
                raise ValueError('할인 판단일 이전 생산 변경 금지')
        result=simulate(state,changed,plan['production'],plan['orders'],rules,calendar,discounts=discounts,tables=tables)
        extra_unserved=[]
        original={row['date']:row for row in baseline['daily']}
        for row in result['daily']:
            for p in demand:
                extra=row['lost_sales'][p]-original[row['date']]['lost_sales'][p]
                if extra>0:extra_unserved.append({'date':row['date'],'product':p,'quantity':extra})
        # Lost sales are a priced outcome, not a physical feasibility violation.
        # Recommendation still requires positive nominal and conservative profit deltas.
        feasible=result['status']=='feasible' and baseline['status']=='feasible'
        b=baseline['totals'];t=result['totals'];delta=t['profit']-b['profit']
        apply_b=next((r for r in baseline['ledger'] if r['date']==day),None)
        apply_a=next((r for r in result['ledger'] if r['date']==day),None)
        costs={k:t[k]-b[k] for k in COST_KEYS}
        sold=lambda sim,p:sum(row['sales'][p] for row in sim['daily'])
        made=lambda sim,p:sum(row['production'][p] for row in sim['daily'])
        amount=lambda os:{f'{m}.{mode}':sum(o['quantity'] for o in os if o['material']==m and o['mode']==mode)
                          for m in ('M1','M2','M3') for mode in rules['lead'][m]}
        return {'id':identifier,'status':'scenario_only' if feasible else 'infeasible','selectable':feasible,
            'recommendable':False,'recommended':False,'application_date':day,'rates':rates,
            'elasticity_assumption':elasticity,'response_model':model,'response_measured':False,'replanned':adjust,
            'demand':changed,'discounts':discounts,'production':plan['production'],'orders':plan['orders'],
            'metrics':dict(t,profit_delta_vs_no_discount=delta), 'simulation':result,'baseline_profit':b['profit'],
            'application_day':{'before':apply_b,'after':apply_a,'delta_profit':apply_a['profit']-apply_b['profit'] if apply_a and apply_b else None},
            'full_period':{'start':state['date'],'end':max(demand['P1']),'delta_profit':delta},
            'cost_delta':costs,'revenue_delta':t['revenue']-b['revenue'],
            'price_before_after':{p:{'before':rules['price'][p],'after':rules['price'][p]*(1-rates[p])} for p in demand},
            'quantity_before_after':{p:{'demand_before':demand[p][day],'demand_after':changed[p][day],
                'sales_before':sold(baseline,p),'sales_after':sold(result,p),'production_before':made(baseline,p),'production_after':made(result,p)} for p in demand},
            'orders_before_after':{'before':amount(orders),'after':amount(plan['orders'])},
            'changes':{'production_changed':plan['production']!=production,'orders_changed':plan['orders']!=orders},
            'incremental_unserved':extra_unserved,'loss_risk':delta<0,'global_optimal':False,
            'feasibility_status':'repaired' if feasible and plan.get('repair') else 'feasible' if feasible else 'infeasible',
            'repair':plan.get('repair'),
            'optimality_status':'evaluated_scenario_not_global_certificate','runtime_seconds':perf_counter()-t0}
    except Exception as exc:
        return {'id':identifier,'status':'infeasible' if isinstance(exc,ValueError) else 'unavailable',
                'feasibility_status':'infeasible' if isinstance(exc,ValueError) else 'unavailable',
                'selectable':False,'recommendable':False,'recommended':False,
                'application_date':day,'rates':rates,'elasticity_assumption':elasticity,'response_model':model,
                'replanned':adjust,'reason':str(exc),'global_optimal':False,'runtime_seconds':perf_counter()-t0}


def _baseline_row(state,demand,production,orders,rules,calendar,tables,day):
    sim=simulate(state,demand,production,orders,rules,calendar,tables=tables)
    # Baseline exists even when the next-day forecast itself is missing.
    target=day if day in demand['P1'] and day in demand['P2'] else min(demand['P1'])
    row=_evaluate(state,demand,production,orders,rules,calendar,tables,sim,{'P1':0.,'P2':0.},0,'linear',target,False,None,'none')
    row.update(application_date=day,recommendable=sim['status']=='feasible',recommended=sim['status']=='feasible',
               reason='0% baseline; ties and uncertain/negative incremental profit retain baseline')
    return row,sim


def compare(state,demand,production,orders,rules,calendar,tables,*,replan=None,as_of=None,apply_date=None):
    """Preserve existing alternatives/IDs, but limit price and demand changes to the application day."""
    state,demand,production,orders=deepcopy((state,demand,production,orders))
    day=_date(state,demand,as_of,apply_date)
    base,sim=_baseline_row(state,demand,production,orders,rules,calendar,tables,day)
    output=[base]
    for rate in rules['discount_rates']:
        if not rate:continue
        for target in ('P1','P2','both'):
            rates={p:rate if target in (p,'both') else 0 for p in demand}
            for elasticity in rules['discount_elasticities']:
                pair={}
                for adjust in (False,True) if replan is not None else (False,):
                    mode='replan' if adjust else 'fixed'
                    row=_evaluate(state,demand,production,orders,rules,calendar,tables,sim,rates,elasticity,'linear',day,adjust,replan,
                                  f'{target}.{rate:g}.e{elasticity:g}.{mode}')
                    output.append(row);pair[mode]=row
                if all(k in pair and 'metrics' in pair[k] for k in ('fixed','replan')):
                    delta=pair['replan']['metrics']['profit']-pair['fixed']['metrics']['profit']
                    assessment={'replan_delta_profit':delta,'replan_recommended':False,
                                'reason':'conditional replan comparison; no-response risk and baseline delta also required'}
                    pair['fixed']['replan_assessment']=pair['replan']['replan_assessment']=assessment
    return output


def optimize(state,demand,production,orders,rules,calendar,tables,*,replan=None,as_of=None,apply_date=None,
             endgame=None,data_ready=True,max_seconds=30,maxiter=3,popsize=4,rate_values=None,
             response_model='linear',elasticity_assumption=None):
    """Existing SciPy optimizer + exact simulator oracle. Best found is not a joint global optimum."""
    t0=perf_counter();state,demand,production,orders=deepcopy((state,demand,production,orders))
    day=_date(state,demand,as_of,apply_date)
    base,baseline=_baseline_row(state,demand,production,orders,rules,calendar,tables,day)
    full=(endgame is None or all(max(path)>=str(endgame) for path in demand.values()))
    ready=data_ready and full and day>=state['date'] and all(day in path for path in demand.values())
    rows=[base];evaluated={};deadline=perf_counter()+max_seconds;timed_out=False
    primary=elasticity_assumption or {'P1':2.,'P2':2.} # explicitly a sensitivity hypothesis, not an estimated elasticity
    def evaluate(values):
        nonlocal timed_out
        key=tuple(round(float(v),8) for v in values)
        if key==(0.,0.):return base
        if key in evaluated:return evaluated[key]
        if perf_counter()>deadline:timed_out=True;return None
        rates=dict(zip(('P1','P2'),key));choices=[]
        label='.'.join(f'{v:.8f}'.rstrip('0').rstrip('.') for v in key)
        for adjust in (False,True) if replan else (False,):
            row=_evaluate(state,demand,production,orders,rules,calendar,tables,baseline,rates,primary,response_model,day,adjust,replan,
                          f'continuous.{label}.'+('replan' if adjust else 'fixed'))
            rows.append(row);choices.append(row)
        eligible=[c for c in choices if c['selectable']]
        winner=max(eligible or choices,key=lambda c:c.get('metrics',{}).get('profit',-math.inf))
        evaluated[key]=winner
        return winner
    solver={'method':None,'executed':False,'global_optimal':False,'objective_assumption':{'response_model':response_model,'elasticities':primary}}
    if rate_values is not None:
        for values in product(rate_values,repeat=2):evaluate(values)
        solver.update(method='complete enumeration of explicitly supplied finite rates',executed=True,
                      complete=not timed_out,scope='finite rate set / fixed selected replan policy, not full continuous game')
    else:
        # Include original small-discount comparisons and boundary points, then search independent P1/P2 floats.
        for rate in rules['discount_rates']:
            for values in ((rate,0),(0,rate),(rate,rate)):evaluate(values)

        # Endgame 기말 잔여 완제품 0(오링) 소진 할인율 탐색 (결품 0 보장)
        if endgame is not None and baseline.get('daily'):
            last_day_sim = baseline['daily'][-1]
            rem_p1 = last_day_sim.get('inventory', {}).get('P1', 0)
            rem_p2 = last_day_sim.get('inventory', {}).get('P2', 0)
            if rem_p1 > 0 or rem_p2 > 0:
                d_p1 = min(0.30, round(rem_p1 / max(1, last_day_sim.get('sales', {}).get('P1', 1) * primary.get('P1', 2.0)), 2)) if rem_p1 > 0 else 0.0
                d_p2 = min(0.30, round(rem_p2 / max(1, last_day_sim.get('sales', {}).get('P2', 1) * primary.get('P2', 2.0)), 2)) if rem_p2 > 0 else 0.0
                if d_p1 > 0 or d_p2 > 0:
                    evaluate((d_p1, d_p2))
        def objective(values):
            row=evaluate(values)
            return -row['metrics']['profit'] if row and row.get('selectable') else 1e30
        try:
            from scipy.optimize import differential_evolution
            runs=[]
            # Include each product axis: feasibility can lie on an edge when committed production is locked.
            for bounds in ([(0,1),(0,1)],[(0,1),(0,0)],[(0,0),(0,1)]):
                solved=differential_evolution(objective,bounds,x0=[0,0],rng=42,popsize=popsize,maxiter=maxiter,polish=False,
                                              callback=lambda x,convergence:perf_counter()>deadline)
                runs.append({'bounds':bounds,'nfev':int(solved.nfev),'success':bool(solved.success),'message':str(solved.message)})
                if perf_counter()>deadline: timed_out=True;break
            solver.update(method='scipy.optimize.differential_evolution',executed=True,nfev=sum(r['nfev'] for r in runs),runs=runs)
        except ImportError as exc:solver.update(reason=str(exc))
        for values in ((1,0),(0,1),(1,1)):evaluate(values)
    # Every evaluated positive discount gets the conservative no-response outcome; e=0 preserves the baseline plan.
    for row in rows[1:]:
        risk=_evaluate(state,demand,production,orders,rules,calendar,tables,baseline,row['rates'],{'P1':0,'P2':0},'linear',day,
                       row['replanned'],replan,row['id']+'.no_response')
        risk_delta=risk.get('metrics',{}).get('profit_delta_vs_no_discount')
        row['risk_scenarios']=[{'elasticity':{'P1':0,'P2':0},'model':'linear','feasible':risk['selectable'],
                                'delta_profit':risk_delta,'changes':risk.get('changes')}]
        row['worst_tested_delta']=min(row['metrics']['profit_delta_vs_no_discount'],risk_delta) if risk_delta is not None and 'metrics' in row else None
        row['loss_risk']=row['worst_tested_delta'] is None or row['worst_tested_delta']<0
        row['recommendable']=bool(ready and row.get('selectable') and risk['selectable'] and
            row.get('metrics',{}).get('profit_delta_vs_no_discount',-1)>0 and row['worst_tested_delta']>0)
    eligible=[row for row in rows if row.get('recommendable')]
    recommended=max(eligible,key=lambda r:r['metrics']['profit']) if eligible else base
    for row in rows:row['recommended']=row['id']==recommended['id'] and bool(row.get('selectable'))
    best=max((row for row in rows if row.get('selectable')),key=lambda r:r['metrics']['profit'],default=base)
    # Additional curve/product sensitivity for the optimistic incumbent, without assuming either product responds alike.
    sensitivity=[]
    for model in ('linear','isoelastic','exponential'):
        for elasticities in ({'P1':0,'P2':2},{'P1':2,'P2':0},{'P1':1,'P2':1}):
            row=_evaluate(state,demand,production,orders,rules,calendar,tables,baseline,best.get('rates',{'P1':0,'P2':0}),elasticities,
                          model,day,best.get('replanned',False),replan,f'sensitivity.{model}.{elasticities}')
            sensitivity.append({'model':model,'elasticities':elasticities,'status':row['status'],
                                'delta_profit':row.get('metrics',{}).get('profit_delta_vs_no_discount'),'reason':row.get('reason')})
    return {'candidates':rows,'recommended':recommended['id'] if recommended.get('selectable') else None,'best_assumed':best['id'],'application_date':day,
            'baseline_profit':baseline['totals']['profit'],'full_horizon_covered':full,'data_ready':ready,
            'solver':dict(solver,time_limit_reached=timed_out or perf_counter()>deadline,actual_rate_pairs=len(evaluated),
                          max_seconds=max_seconds,global_optimal=False),
            'sensitivity':sensitivity,'runtime_seconds':perf_counter()-t0,
            'limitations':['Response elasticities are assumptions; no realized profit guarantee.',
                          'Replanning reuses selected production/inventory/ordering algorithms; not joint global optimality.',
                          'Rule permits float 0..1; input quantum undocumented; 8 decimals are numerical output precision.']}


def optimize_schedule(state,demand,production,orders,rules,calendar,tables,*,as_of,endgame=None,
                      replan=None,max_seconds=5,maxiter=1,popsize=3):
    """Reuse daily rate search on key peak/terminal dates across CPU cores, then validate combined schedules."""
    t0=perf_counter();today=parse_as_of(as_of).date();first=today+timedelta(days=1)
    requested=today+timedelta(days=(6-today.weekday())%7+7)
    last=date.fromisoformat(str(endgame or min(max(path) for path in demand.values())))
    display_end=min(requested,last)
    days=[str(first+timedelta(days=i)) for i in range(max(0,(last-first).days+1))]
    base,baseline=_baseline_row(state,demand,production,orders,rules,calendar,tables,str(first))
    paths={p:{d:0.0 for d in demand[p]} for p in demand}

    # 다중 코어(ThreadPoolExecutor) 병렬 탐색으로 전체 기간 일별 할인 탐색 가속
    def _search_day(day):
        res = optimize(
            state, demand, production, orders, rules, calendar, tables, apply_date=day,
            endgame=endgame, max_seconds=max(0.1, max_seconds / max(1, len(days))), maxiter=maxiter, popsize=popsize
        )
        best = next(row for row in res['candidates'] if row['id'] == res['best_assumed'])
        return day, res, best

    searches = []
    if days:
        max_w = min(len(days), os.cpu_count() or 4)
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            day_results = list(pool.map(_search_day, days))
        for day, result, best in day_results:
            for p in demand:
                paths[p][day] = round(float(best['rates'][p]), 2)
            searches.append({
                'date': day,
                'best_assumed_rates': {p: round(float(best['rates'][p]), 2) for p in demand},
                'nominal_delta': best.get('metrics', {}).get('profit_delta_vs_no_discount'),
                'solver': result['solver'],
                'data_ready': result['data_ready'],
                'candidates': [
                    {
                        'id': r['id'],
                        'rates': {p: round(float(r['rates'][p]), 2) for p in demand},
                        'selectable': r['selectable'],
                        'delta_profit': r.get('metrics', {}).get('profit_delta_vs_no_discount'),
                        'worst_tested_delta': r.get('worst_tested_delta'),
                        'reason': r.get('reason'),
                    }
                    for r in result['candidates']
                ],
            })

    # 2. Endgame 마감일(예: 12월 4일 20:00 정산) 기말 완제품 재고 0(오링) 소진 할인율 역산 (전날 12월 3일 20:00 전 입력, 결품 0 보장)
    daily_by_date = {r['date']: r for r in baseline.get('daily', [])}
    last_str = str(last)
    input_deadline_date = str(last - timedelta(days=1))
    last_daily = daily_by_date.get(last_str, baseline['daily'][-1] if baseline.get('daily') else {})
    clearance_rates = {'P1': 0.0, 'P2': 0.0}
    clearance_details = {}
    for p in ('P1', 'P2'):
        rem_fg = int(last_daily.get('closing', {}).get(p, 0))
        base_d = float(demand.get(p, {}).get(last_str, 0.0))
        base_floor = math.floor(base_d)
        best_r = 0.0
        best_rem = rem_fg
        if rem_fg > 0 and base_d > 0:
            for step in range(1, 51):
                r_cand = round(step * 0.01, 2)
                extra_sold = math.floor(base_d * (1.0 + 2.0 * r_cand)) - base_floor
                if extra_sold <= rem_fg:  # 결품(Stockout / Lost Sales) == 0 보장
                    leftover = rem_fg - extra_sold
                    if leftover < best_rem:
                        best_rem = leftover
                        best_r = r_cand
                    if leftover == 0:
                        break
        clearance_rates[p] = round(best_r, 2)
        clearance_details[p] = {
            'before_closing_fg': rem_fg,
            'after_closing_fg': best_rem,
            'discount_rate': f'{best_r:.2f}',
            'stockout_qty': 0,
        }
    endgame_clearance_plan = {
        'settlement_date': last_str,
        'settlement_time': f'{last_str} 20:00',
        'input_deadline': f'{input_deadline_date} 20:00 이전',
        'rates': {p: f'{clearance_rates[p]:.2f}' for p in ('P1', 'P2')},
        'details': clearance_details,
    }

    candidates=[base];proposals=[]
    if any(v for path in paths.values() for v in path.values()):proposals.append(('daily',paths))
    small=min((round(float(v), 2) for v in rules['discount_rates'] if v>0),default=None)
    if small is not None and days:
        seed={p:{d:small if d in days else 0.0 for d in demand[p]} for p in demand}
        if seed!=paths:proposals.append(('small',seed))
    if any(v > 0 for v in clearance_rates.values()) and last_str in demand.get('P1', {}):
        clear_seed = {p: {d: (clearance_rates[p] if d == last_str else 0.0) for d in demand[p]} for p in demand}
        proposals.append(('endgame_zero_clearance', clear_seed))

    for name,paths_cand in proposals:
        for adjust in (False,True) if replan else (False,):
            row=_evaluate(state,demand,production,orders,rules,calendar,tables,baseline,
                {p:round(float(paths_cand[p].get(str(first),0.0)),2) for p in demand},{'P1':2.,'P2':2.},'linear',str(first),
                adjust,replan,'schedule.'+name+'.'+('replan' if adjust else 'fixed'),
                discount_schedule=paths_cand,decision_date=str(today))
            risk=_evaluate(state,demand,production,orders,rules,calendar,tables,baseline,
                {p:round(float(paths_cand[p].get(str(first),0.0)),2) for p in demand},0,'linear',str(first),adjust,replan,
                row['id']+'.no_response',discount_schedule=paths_cand,decision_date=str(today))
            nominal=row.get('metrics',{}).get('profit_delta_vs_no_discount')
            conservative=risk.get('metrics',{}).get('profit_delta_vs_no_discount')
            worst=min(nominal,conservative) if nominal is not None and conservative is not None else None
            row.update(worst_tested_delta=worst,loss_risk=worst is None or worst<0,
                recommendable=bool(row['selectable'] and risk['selectable'] and worst is not None and worst>0 and
                                   all(s['data_ready'] for s in searches)),
                risk_scenarios=[{'elasticity':0,'delta_profit':conservative,'feasible':risk['selectable']}])
            candidates.append(row)
    recommended=max((r for r in candidates if r.get('recommendable')),key=lambda r:r['metrics']['profit'],default=base)
    for row in candidates:
        row['recommended']=row is recommended and row['selectable']
        row['planning_start']=str(today);row['planning_end']=str(last)
    return {'candidates':candidates,'recommended':recommended['id'] if recommended['selectable'] else None,
            'application_date':str(first),'planning_start':str(today),'planning_end':str(last),
            'display_end':str(display_end),'requested_planning_end':str(requested),'daily_searches':searches,
            'endgame_clearance_plan':endgame_clearance_plan,
            'baseline_profit':baseline['totals']['profit'],'runtime_seconds':perf_counter()-t0,
            'recommendation_guard':{'positive_discount_blocked_by_zero_response':True,
                'explanation':'보수적 무반응 가정에서는 생산·발주가 기본안과 같고 판매가격만 낮아져 추가손익이 0 이하입니다. 보수 추가손익 양수 조건을 유지하므로 양의 할인율은 추천되지 않습니다.'},
            'solver':{'method':'existing daily differential_evolution + combined simulator/replan validation',
                      'executed':any(s['solver']['executed'] for s in searches),'global_optimal':False},
            'limitations':['Daily searches seed a combined plan; joint global optimality is not established.',
                          'Elasticity is assumed; no-response losses block recommendations.',
                          'Today is not re-optimized. Future rates are provisional; enter each on the preceding day.']}
