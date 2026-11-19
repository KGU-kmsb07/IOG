"""Shared point-in-time forecasts and equal-origin walk-forward evaluation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import hashlib
import json
import math
import os
from time import perf_counter
from settings.time import KST, parse_as_of, parse_date, date_range
from model.demand import wma3, technical, lightgbm, chronos2, timesfm
from model.demand.exogenous import Covariates, build as build_covariates

DEMAND_IDS = (*wma3.STRATEGIES, *technical.STRATEGIES, 'lightgbm', 'chronos2', 'timesfm')
GPU_MODEL_FAMILIES = ('chronos2', 'timesfm', 'lightgbm')


def metrics(actual, predicted, anchors=None):
    if len(actual) != len(predicted):
        raise ValueError('평가 표본 수 불일치')
    n = len(actual)
    if not n:
        return {'n': 0, 'MAE': None, 'RMSE': None, 'WAPE': None, 'Bias': None, 'direction_accuracy': None}
    if any(not math.isfinite(v) for v in [*actual, *predicted]):
        raise ValueError('비유한 평가값')
    error = [p-a for p, a in zip(predicted, actual)]
    denominator = sum(abs(a) for a in actual)
    sign = lambda v: (v > 0) - (v < 0)
    direction = None
    if anchors is not None:
        if len(anchors) != n: raise ValueError('방향 기준 표본 불일치')
        direction = 100*sum(sign(p-b) == sign(a-b) for p, a, b in zip(predicted, actual, anchors))/n
    return {'n': n, 'MAE': sum(abs(e) for e in error)/n, 'RMSE': math.sqrt(sum(e*e for e in error)/n),
            'WAPE': 100*sum(abs(e) for e in error)/denominator if denominator else None,
            'Bias': sum(error)/n, 'direction_accuracy': direction}


def _model_predict(model, values, horizon, product, options):
    from Lib_installer import configure_runtime
    configure_runtime()
    model, _, variant = model.partition('+')
    bundle = options.get('_covariates')
    if model in wma3.STRATEGIES: return wma3.predict(values, horizon, model)
    if model in getattr(technical,'ALL_STRATEGIES',technical.STRATEGIES): return technical.predict(values, horizon, model)
    if model == 'lightgbm':
        past = list(zip(*bundle['past'].values())) if bundle else None
        future = list(zip(*bundle['future'].values())) if bundle else None
        return lightgbm.predict(values, horizon, product,extra_features=past,future_features=future,drop_dispersion=variant=='drop_dispersion')
    if model == 'chronos2': return chronos2.predict(values, horizon, options.get('chronos_checkpoint'),covariates=bundle)
    if model == 'timesfm': return timesfm.predict(values, horizon, options.get('timesfm_checkpoint'),covariates=bundle)
    raise ValueError('미등록 모델')


def _worker(queue, model, values, horizon, product, options):
    try:
        queue.put(('ok', _model_predict(model, values, horizon, product, options)))
    except Exception as exc:
        queue.put(('error', f'{type(exc).__name__}: {exc}'))


def bounded_predict(model, values, horizon, product, options):
    base = model.partition('+')[0]
    if base not in ('chronos2', 'timesfm') or options.get('in_process', True):
        return _model_predict(model, values, horizon, product, options)
    import multiprocessing as mp
    ctx = mp.get_context('spawn')
    queue = ctx.Queue()
    worker = ctx.Process(target=_worker, args=(queue, model, values, horizon, product, options))
    worker.start()
    worker.join(options.get('model_timeout', 30))
    if worker.is_alive():
        worker.terminate(); worker.join(); queue.close()
        raise TimeoutError(f'{model}: 추론 시간 제한')
    try:
        status, value = queue.get(timeout=1)
    except Exception as exc:
        raise RuntimeError(f'{model}: 추론 프로세스 종료 {worker.exitcode}') from exc
    finally:
        queue.close()
    if status != 'ok': raise RuntimeError(value)
    return value


def predict_candidate(model, observations, product, as_of, start, end, calendar, **options):
    if options.get('auto_context') is True:
        decision = select_context_window(model, observations, product, as_of, calendar, **options)
        fixed = dict(options, auto_context=False, context_window=decision['selected_window'])
        result = predict_candidate(model, observations, product, as_of, start, end, calendar, **fixed)
        result['context_selection'] = decision
        result['runtime_seconds'] += decision['runtime_seconds']
        return result
    t0 = perf_counter()
    candidate = {'id': model, 'target': product, 'status': 'available', 'selectable': True, 'metrics': {}, 'reason': None}
    try:
        timestamp = parse_as_of(as_of)
        _cw = options.get('context_window', 1024)
        if isinstance(_cw, dict):
            _base = model.partition('+')[0]
            window = _cw.get(model) or _cw.get(_base) or _cw.get('_default') or 180
        else:
            window = _cw
        if type(window) is not int or not 3 <= window <= 1024:
            raise ValueError('입력 구간은 3~1024개의 정수 관측 수여야 합니다')
        training = sorted([r for r in observations if r.get('close_confirmed') is True
                           and parse_as_of(r['available_at']) <= timestamp and parse_date(r['date']) <= timestamp.date()
                           and (product != 'P1' or calendar.is_session(r['date']))], key=lambda r: r['date'])[-window:]
        if options.get('require_full_context') and len(training) < window:
            raise ValueError(f'공통 비교에 필요한 입력 {window}건 미확보')
        if len(training) < 3:
            raise ValueError('이용 가능한 확정 관측 최소 3건 필요')
        if len({r['date'] for r in training}) != len(training):
            raise ValueError('중복 관측')
        values = [float(r['value']) for r in training]
        if any(not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError('유한 양수 관측만 허용')
        last = parse_date(training[-1]['date'])
        future = [d for d in date_range(last+timedelta(days=1), end) if product == 'P2' or calendar.is_session(d)]
        if len(future) > 366:
            raise ValueError('예측 지평 366세션 초과')
        base, _, variant = model.partition('+')
        local_options = dict(options)
        if variant and variant != 'drop_dispersion':
            local_options['_covariates'] = build_covariates(
                training, future, timestamp, variant.split(','),
                Covariates(options.get('exogenous_data', {'sources': {}})),
                lag_external=base == 'lightgbm',
            )
        predictions = bounded_predict(model, values, len(future), product, local_options)
        if len(predictions) != len(future) or any(not math.isfinite(v) or v < 0 for v in predictions):
            raise ValueError('예측값 길이/유한성/비음수 오류')
        path = {d.isoformat(): float(v) for d, v in zip(future, predictions)}
        known = {r['date']: r['value'] for r in training}
        output = {}
        for d in date_range(start, end):
            if product == 'P1' and not calendar.is_session(d):
                output[str(d)] = 0.0
            elif str(d) in path:
                output[str(d)] = path[str(d)]
            elif str(d) in known:
                output[str(d)] = float(known[str(d)])
            else:
                raise ValueError(f'과거 목표 날짜 결측: {d}')
        expected = [str(d) for d in date_range(parse_date(training[0]['date']), last) if product == 'P2' or calendar.is_session(d)]
        gaps = [d for d in expected if d not in known]
        candidate.update(forecast=output, anchor=values[-1], previous_anchor=values[-2], training_count=len(training), training_start=training[0]['date'],
                         training_end=training[-1]['date'], training_gaps=gaps,
                         input_hash=hashlib.sha256(json.dumps({'training':training,'covariates':local_options.get('_covariates')}, sort_keys=True).encode()).hexdigest(),
                         horizon_including_bridge=len(future), rounding='float forecast; operational quantities floored once')
        candidate['context_window'] = window
        candidate['feature_groups'] = variant.split(',') if variant else []
        if base=='lightgbm':
            candidate['backend']='lightgbm'
    except (ImportError, ModuleNotFoundError) as exc:
        candidate.update(status='unavailable', selectable=False, reason=str(exc))
    except TimeoutError as exc:
        candidate.update(status='timeout', selectable=False, reason=str(exc))
    except Exception as exc:
        candidate.update(status='failed' if not isinstance(exc, ValueError) else 'insufficient_data', selectable=False,
                         reason=f'{type(exc).__name__}: {exc}')
    candidate['runtime_seconds'] = perf_counter()-t0
    return candidate


def compare_demand(observations, product, as_of, start, end, calendar, **options):
    models = feature_candidate_ids(product) if options.get('enable_beta_features') else DEMAND_IDS
    cpu_models = [m for m in models if m.partition('+')[0] not in GPU_MODEL_FAMILIES]
    gpu_models = [m for m in models if m.partition('+')[0] in GPU_MODEL_FAMILIES]
    results_map = {}
    if cpu_models:
        max_w = min(len(cpu_models), os.cpu_count() or 4)
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            futs = {pool.submit(predict_candidate, m, observations, product, as_of, start, end, calendar, **options): m for m in cpu_models}
            for fut, m in futs.items():
                results_map[m] = fut.result()
    for m in gpu_models:
        results_map[m] = predict_candidate(m, observations, product, as_of, start, end, calendar, **options)
    return [results_map[m] for m in models]


def feature_candidate_ids(product):
    external=('fx','nasdaq') if product=='P1' else ('funding','volume')
    variants=['calendar',*external,'calendar,'+external[0]]
    models=list(wma3.STRATEGIES)+list(getattr(technical,'ALL_STRATEGIES',technical.STRATEGIES))
    for model in ('lightgbm','chronos2','timesfm'):
        models.append(model)
        if model=='lightgbm':models.append(model+'+drop_dispersion')
        models.extend(model+'+'+v for v in variants)
    return models


def walk_forward(observations, product, calendar, as_of, *, weeks=12, models=DEMAND_IDS, origin_dates=None, **options):
    """Saturday 23:59 KST origins, next Sunday-Saturday; no actual updates within a path."""
    timestamp = parse_as_of(as_of)
    actual = {r['date']: r['value'] for r in observations if parse_as_of(r['available_at']) <= timestamp and r['close_confirmed']}
    if not actual: return {'status': 'insufficient_data', 'models': {}, 'records': [], 'origins': []}
    first, last = min(map(parse_date, actual)), max(map(parse_date, actual))
    total_days = (last - first).days
    min_history = min(90, max(7, int(total_days * 0.4))) if total_days < 180 else 90
    origins = []
    skipped = []
    for day in date_range(first+timedelta(days=min_history), last-timedelta(days=7)):
        if day.weekday() != 5: continue
        cutoff = datetime.combine(day, datetime.min.time(), tzinfo=KST).replace(hour=23, minute=59)
        if calendar.schedule is not None and parse_as_of(calendar.schedule['known_at']) > cutoff:
            skipped.append(str(day)+': calendar_not_known_at_origin')
            continue
        targets = date_range(day+timedelta(days=1), day+timedelta(days=7))
        if all(str(d) in actual or (product == 'P1' and not calendar.is_session(d)) for d in targets):
            origins.append(day)
        else: skipped.append(str(day))
    if not origins and total_days >= 8:
        # 단기 조회(1~3개월 등)에서도 평가가 누락되지 않도록 최근 7일 전 확정 시점을 백테스트 기준점으로 활용
        fallback_origin = last - timedelta(days=7)
        if fallback_origin >= first:
            origins = [fallback_origin]
    origins = origins[-weeks:]
    if origin_dates is not None: origins = [d for d in origins if str(d) in origin_dates]
    records, failures = [], {m: [] for m in models}
    runtime = {m: 0.0 for m in models}
    cpu_models = [m for m in models if m.partition('+')[0] not in GPU_MODEL_FAMILIES]
    gpu_models = [m for m in models if m.partition('+')[0] in GPU_MODEL_FAMILIES]
    max_w = min(max(1, len(cpu_models)), os.cpu_count() or 4)
    for index, origin in enumerate(origins):
        cutoff = datetime.combine(origin, datetime.min.time(), tzinfo=KST).replace(hour=23, minute=59)
        start, end = origin+timedelta(days=1), origin+timedelta(days=7)
        split = 'validation' if (index < max(1, len(origins)//2)) else 'test'
        fold_candidates = {}
        if cpu_models:
            with ThreadPoolExecutor(max_workers=max_w) as pool:
                futs = {pool.submit(predict_candidate, m, observations, product, cutoff, start, end, calendar, **options): m for m in cpu_models}
                for fut, m in futs.items():
                    fold_candidates[m] = fut.result()
        for m in gpu_models:
            fold_candidates[m] = predict_candidate(m, observations, product, cutoff, start, end, calendar, **options)
        for model in models:
            candidate = fold_candidates[model]
            if options.get('progress'):
                print(f'{product} {origin} {model} {candidate["status"]} {candidate["runtime_seconds"]:.2f}s',flush=True)
            runtime[model] += candidate['runtime_seconds']
            if not candidate['selectable']:
                failures[model].append({'origin': str(origin), 'status': candidate['status'], 'reason': candidate['reason']})
                continue
            for h, day in enumerate(date_range(start, end), 1):
                closed = product == 'P1' and not calendar.is_session(day)
                records.append({'model': model, 'origin': str(origin), 'as_of': cutoff.isoformat(), 'target': str(day),
                                'horizon': h, 'actual': 0.0 if closed else actual[str(day)],
                                'prediction': candidate['forecast'][str(day)], 'anchor': candidate['anchor'],
                                'previous_anchor':candidate['previous_anchor'],
                                'closed_day': closed, 'split': split})
    # Annotate full paths before horizon/split filtering so turning points keep prior sessions.
    for model in models:
        for origin in origins:
            group=sorted([r for r in records if r['model']==model and r['origin']==str(origin) and not r['closed_day']],key=lambda r:r['target'])
            if not group: continue
            pa=pp=group[0]['anchor'];ppa=ppp=group[0]['previous_anchor']
            sign=lambda v:(v>0)-(v<0)
            for r in group:
                r['turn_actual']=(r['actual']-pa)*(pa-ppa)<0
                r['turn_predicted']=(r['prediction']-pp)*(pp-ppp)<0
                r['step_direction_correct']=sign(r['actual']-pa)==sign(r['prediction']-pp)
                ppa,pa=pa,r['actual'];ppp,pp=pp,r['prediction']
    summary = {}
    def score(rows):
        result = metrics([r['actual'] for r in rows], [r['prediction'] for r in rows], [r['anchor'] for r in rows])
        if rows and 'origin' in rows[0]: result.update(turning_metrics(rows))
        return result
    for model in models:
        rows = [r for r in records if r['model'] == model]
        active = [r for r in rows if not r['closed_day']]
        weekly = []
        for origin in origins:
            group = [r for r in rows if r['origin'] == str(origin)]
            if len(group) == 7:
                weekly.append({'actual': sum(r['actual'] for r in group), 'prediction': sum(r['prediction'] for r in group),
                               'anchor': sum(0 if r['closed_day'] else r['anchor'] for r in group)})
        summary[model] = {'eligible_for_ranking': bool(origins) and not failures[model], 'failures': failures[model],
                          'overall': score(active), 'validation': score([r for r in active if r['split'] == 'validation']),
                          'test': score([r for r in active if r['split'] == 'test']),
                          'by_horizon': {str(h): score([r for r in active if r['horizon'] == h]) for h in range(1, 8)},
                          'weekly_total': score(weekly), 'closed_days': score([r for r in rows if r['closed_day']]),
                          'runtime_seconds': runtime[model]}
    eligible = [m for m in models if summary[m]['eligible_for_ranking'] and summary[m]['validation']['MAE'] is not None]
    recommendation = min(eligible, key=lambda m: (summary[m]['validation']['MAE'], m)) if eligible else None
    return {'status': 'evaluated' if origins else 'insufficient_data', 'product': product,
            'origins': list(map(str, origins)), 'skipped_incomplete_weeks': skipped,
            'models': summary, 'records': records, 'recommended': recommendation,
            'selection_basis': 'validation MAE only; later test half is not used for selection',
            'direction_definition': 'sign(prediction-anchor)==sign(actual-anchor), flat is a third class',
            'calendar': calendar.to_dict(), 'snapshot_vintage_verified': False}


def turning_metrics(rows):
    """Strict sign reversals on adjacent evaluated sessions; flats are not reversals."""
    tp=fp=fn=tn=step_hits=total=0
    if rows and all('turn_actual' in r for r in rows):
        for r in rows:
            actual,predicted=r['turn_actual'],r['turn_predicted']
            tp+=int(actual and predicted);fp+=int(not actual and predicted)
            fn+=int(actual and not predicted);tn+=int(not actual and not predicted)
            step_hits+=int(r['step_direction_correct']);total+=1
        return {'step_direction_accuracy':100*step_hits/total if total else None,
                'turning_point_precision':100*tp/(tp+fp) if tp+fp else None,
                'turning_point_recall':100*tp/(tp+fn) if tp+fn else None,
                'turning_point_F1':200*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
                'turning_point_accuracy':100*(tp+tn)/total if total else None,
                'turning_point_counts':{'TP':tp,'FP':fp,'FN':fn,'TN':tn}}
    for origin in sorted({r['origin'] for r in rows}):
        group=sorted([r for r in rows if r['origin']==origin and not r.get('closed_day')],key=lambda r:r['target'])
        if not group: continue
        pa=pp=group[0]['anchor'];ppa=ppp=group[0]['previous_anchor']
        for r in group:
            actual=(r['actual']-pa)*(pa-ppa)<0
            predicted=(r['prediction']-pp)*(pp-ppp)<0
            tp+=int(actual and predicted);fp+=int(not actual and predicted)
            fn+=int(actual and not predicted);tn+=int(not actual and not predicted)
            sign=lambda v:(v>0)-(v<0)
            step_hits+=int(sign(r['actual']-pa)==sign(r['prediction']-pp));total+=1
            ppa,pa=pa,r['actual'];ppp,pp=pp,r['prediction']
    return {'step_direction_accuracy':100*step_hits/total if total else None,
            'turning_point_precision':100*tp/(tp+fp) if tp+fp else None,
            'turning_point_recall':100*tp/(tp+fn) if tp+fn else None,
            'turning_point_F1':200*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
            'turning_point_accuracy':100*(tp+tn)/total if total else None,
            'turning_point_counts':{'TP':tp,'FP':fp,'FN':fn,'TN':tn}}


def feature_experiments(observations, calendar, as_of, exogenous_data, *, weeks=12, **options):
    """Candidate ranking plus adoption-gate data; independent evaluation is separate."""
    results={}
    families=options.pop('families',None)
    origins=[walk_forward(observations[p],p,calendar,as_of,weeks=weeks,models=('naive',))['origins'] for p in ('P1','P2')]
    common=sorted(set(origins[0]) & set(origins[1]))
    for p in ('P1','P2'):
        models=feature_candidate_ids(p)
        if families:models=[m for m in models if m.split('+')[0] in families]
        result=walk_forward(observations[p],p,calendar,as_of,weeks=weeks,models=models,origin_dates=common,
                            exogenous_data=exogenous_data,**options)
        result['feature_selection']=select_feature_groups(result['models'])
        results[p]=result
    return {'schema_version':'iog-beta-ablation-v1','status':'research_only','as_of':str(as_of),'common_origins':common,
            'results':results,'selection_protocol':'first half ranks candidates; latter half gates adoption; both are selection data, not an independent final test',
            'independent_final_evaluation_required':True,
            'release_gate':'validation MAE selects candidate; confirm only if test MAE improves, RMSE <= baseline*1.05 and absolute Bias <= baseline*1.25; never switch to another candidate using test',
            'turning_definition':'strict sign reversal against prior evaluated session, seeded by last two origin observations; flats excluded',
            'source_metadata':{k:{a:b for a,b in v.items() if a!='observations'} for k,v in exogenous_data.get('sources',{}).items()}}


def select_feature_groups(scores):
    selections={}
    families={f:(f,[m for m in scores if m.split('+')[0]==f]) for f in ('lightgbm','chronos2','timesfm') if f in scores}
    technical_base=[m for m in technical.STRATEGIES if m in scores and scores[m]['eligible_for_ranking']]
    if technical_base:
        base=min(technical_base,key=lambda m:(scores[m]['validation']['MAE'],m))
        families['technical']=(base,[m for m in scores if m.startswith('technical.')])
    if 'wma3.recursive' in scores:families['wma3']=('wma3.recursive',['wma3.recursive'])
    for family,(baseline_id,candidates) in families.items():
        eligible=[m for m in candidates if scores[m]['eligible_for_ranking'] and scores[m]['validation']['MAE'] is not None]
        best=min(eligible,key=lambda m:(scores[m]['validation']['MAE'],m)) if eligible else None
        baseline=scores[baseline_id]
        chosen=scores.get(best,{})
        validated = bool(best and best!=baseline_id and baseline['test']['MAE'] is not None
            and chosen['test']['MAE']<baseline['test']['MAE']
            and chosen['test']['RMSE']<=1.05*baseline['test']['RMSE']
            and abs(chosen['test']['Bias'])<=1.25*abs(baseline['test']['Bias']))
        groups=best.partition('+')[2].split(',') if best and '+' in best else ([best.rsplit('.',1)[-1]] if best and best!=baseline_id else [])
        selections[family]={'baseline':baseline_id,'selected_on_validation':best,'holdout_gate_passed':validated,
            'evaluation_role':'model_selection_result','independent_final_evaluation':False,
            'validation_MAE_delta':chosen['validation']['MAE']-baseline['validation']['MAE'] if chosen and baseline['validation']['MAE'] is not None else None,
            'test_MAE_delta':chosen['test']['MAE']-baseline['test']['MAE'] if chosen and baseline['test']['MAE'] is not None else None,
            'test_RMSE_delta':chosen['test']['RMSE']-baseline['test']['RMSE'] if chosen and baseline['test']['RMSE'] is not None else None,
            'validation_groups':groups,'adopted_groups':groups if validated else [],
            'retained_model':best if validated else baseline_id}
    return selections


def evaluate_frozen(observations, selections, calendar, origin, start, end, *, used_targets=(), forecast_end=None, **options):
    """Evaluate fixed retained IDs against their baselines; never run feature selection."""
    origin = parse_as_of(origin)
    start = parse_date(start) if isinstance(start, str) else start
    end = parse_date(end) if isinstance(end, str) else end
    forecast_end = parse_date(forecast_end) if isinstance(forecast_end, str) else forecast_end or end
    targets = {str(d) for d in date_range(start, end)}
    if start > end or origin.date() >= start:
        raise ValueError('최종 평가 시작은 고정 예측 origin 이후여야 합니다')
    if forecast_end < end:
        raise ValueError('예측 종료일이 점수 평가 종료일보다 빠릅니다')
    if targets.intersection(used_targets):
        raise ValueError('최종 평가 날짜가 기존 선정/평가 날짜와 겹칩니다')
    results = {}
    for product, families in selections.items():
        models = sorted({entry[key] for entry in families.values() for key in ('baseline', 'retained_model')})
        predictions, scores, records = {}, {}, []
        actual = {row['date']: row['value'] for row in observations[product] if row.get('close_confirmed')}
        active_dates = [d for d in sorted(targets) if product == 'P2' or calendar.is_session(d)]
        if any(d not in actual for d in active_dates):
            raise ValueError(f'{product}: 최종 평가 실측 참조값 누락')
        for model in models:
            c = predict_candidate(model, observations[product], product, origin, start, forecast_end, calendar, **options)
            predictions[model] = c
            if not c['selectable']:
                scores[model] = {'status': c['status'], 'reason': c['reason']}
                continue
            scores[model] = metrics([actual[d] for d in active_dates], [c['forecast'][d] for d in active_dates], [c['anchor']]*len(active_dates))
            scores[model]['status'] = 'evaluated' if scores[model]['n'] else 'no_evaluable_sessions'
            for day in sorted(targets):
                closed = product == 'P1' and not calendar.is_session(day)
                records.append({'model': model, 'origin': str(origin.date()), 'as_of': origin.isoformat(), 'target': day,
                    'prediction': c['forecast'][day], 'actual': 0 if closed else actual[day], 'closed_day': closed})
        comparisons = {}
        for family, entry in families.items():
            base, retained = scores[entry['baseline']], scores[entry['retained_model']]
            if base['status'] != 'evaluated' or retained['status'] != 'evaluated':
                comparisons[family] = {'status': 'not_evaluated'}; continue
            delta = {key: retained[key]-base[key] if retained[key] is not None and base[key] is not None else None
                     for key in ('MAE', 'RMSE', 'WAPE', 'Bias', 'direction_accuracy')}
            comparisons[family] = {'status': 'evaluated', 'baseline': entry['baseline'], 'frozen_retained': entry['retained_model'],
                'baseline_metrics': base, 'retained_metrics': retained, 'delta': delta,
                'MAE_change_percent': 100*delta['MAE']/base['MAE'] if base['MAE'] else None,
                'worsened': {'MAE': delta['MAE'] > 0, 'WAPE': delta['WAPE'] > 0 if delta['WAPE'] is not None else None,
                             'absolute_Bias': abs(retained['Bias']) > abs(base['Bias']),
                             'direction_accuracy': delta['direction_accuracy'] < 0 if delta['direction_accuracy'] is not None else None}}
        results[product] = {'models': scores, 'predictions': predictions, 'comparisons': comparisons, 'records': records}
    return {'status': 'frozen_research_evaluation', 'origin': origin.isoformat(), 'start': str(start), 'end': str(end),
            'forecast_end': str(forecast_end),
            'overlap_with_used_targets': [], 'selection_changed': False, 'results': results,
            'independence_scope': 'not used for previous candidate scoring; retrospective existing CSV, not a prospective blind dataset',
            'historical_information_availability_certified': False}

# Fixed before scoring: previous feature-selection/holdout labels are excluded.
CONTEXT_PROTECTED = ('2026-08-09', '2026-11-04')
CONTEXT_PROFILES = {
    'P1': ('wma3.recursive', 'technical.rsi', 'lightgbm', 'chronos2+fx', 'timesfm+fx'),
    'P2': ('wma3.recursive', 'technical.trend', 'lightgbm+calendar,funding', 'chronos2+calendar', 'timesfm'),
}


def context_windows(model, product):
    base = model.partition('+')[0]
    if base == 'lightgbm': return (126, 252, 504, 1024) if product == 'P1' else (180, 365, 730, 1024)
    if base in ('chronos2', 'timesfm'): return (128, 256, 512, 1024)
    if base.startswith('technical.'): return (26, 60, 120, 1024)
    return (3, 20, 60, 1024)


def context_protocol():
    """Dates and decision gates are constants, never chosen from performance."""
    return {'schema_version': 'iog-context-v1', 'default_window': 1024,
            'protected_targets': list(CONTEXT_PROTECTED), 'inner_folds': 4, 'embargo_days': 14,
            'phases': {name: [str(parse_date(start)+timedelta(days=7*i)) for i in range(8)]
                       for name, start in [('evaluation', '2026-02-28'), ('confirmation', '2026-04-25')]},
            'profiles': CONTEXT_PROFILES,
            'candidate_windows': {p: {m: context_windows(m, p) for m in models} for p, models in CONTEXT_PROFILES.items()},
            'gate': {'minimum_MAE_gain_percent': 1, 'max_abs_Bias_ratio': 1.25,
                     'max_RMSE_ratio': 1.05, 'max_direction_loss_pp': 5,
                     'inner_wins': 3, 'phase_wins': 4, 'phase_CI_upper_below_zero': True},
            'limitations': ['Retrospective conditional experiment: model/feature profiles were selected on later dates.',
                           'Reference CSV publication times and external historical vintages are not certified.',
                           'No end-to-end blind or actual game demand improvement certification.']}


def _context_fold(model, observations, product, origin, calendar, window, cache, options):
    key = (product, model, str(origin), window)
    if key not in cache:
        timestamp = parse_as_of(str(origin)+'T23:59:00+09:00')
        if calendar.schedule is not None and parse_as_of(calendar.schedule['known_at']) > timestamp:
            cache[key] = {'selectable': False, 'runtime_seconds': 0, 'reason': 'calendar not known at origin'}
            return cache[key]
        forecast = predict_candidate(model, observations, product, timestamp, origin+timedelta(days=1),
                                     origin+timedelta(days=7), calendar, **dict(options, auto_context=False,
                                     context_window=window, require_full_context=True))
        cache[key] = forecast
    return cache[key]


def _context_cells(observations, product, origin, calendar, cutoff):
    actual = {r['date']: r for r in observations if r.get('close_confirmed') is True
              and parse_as_of(r['available_at']) <= cutoff and parse_date(r['date']) <= cutoff.date()}
    expected = [str(d) for d in date_range(origin+timedelta(days=1), origin+timedelta(days=7))
                if product == 'P2' or calendar.is_session(d)]
    # No outcome from an old selection/holdout window can enter a score.
    if any(CONTEXT_PROTECTED[0] <= d <= CONTEXT_PROTECTED[1] for d in expected): return None
    if not expected or any(d not in actual for d in expected): return None
    return [(d, float(actual[d]['value'])) for d in expected]


def _context_score(forecasts, cells):
    actual, predicted, anchors = [], [], []
    for forecast, fold in zip(forecasts, cells):
        if not forecast.get('selectable') or fold is None: return None
        for d, value in fold:
            if d not in forecast['forecast']: return None
            actual.append(value); predicted.append(forecast['forecast'][d]); anchors.append(forecast['anchor'])
    return metrics(actual, predicted, anchors)


def _context_guard(candidate, baseline):
    if not candidate or not baseline or candidate['n'] != baseline['n']: return False
    if baseline['MAE'] <= 0 or candidate['MAE'] > baseline['MAE']*.99: return False
    if candidate['WAPE'] is None or baseline['WAPE'] is None or candidate['WAPE'] > baseline['WAPE']: return False
    return (abs(candidate['Bias']) <= max(1e-9, abs(baseline['Bias'])*1.25)
            and candidate['RMSE'] <= baseline['RMSE']*1.05
            and candidate['direction_accuracy'] >= baseline['direction_accuracy']-5)


def select_context_window(model, observations, product, as_of, calendar, **options):
    """Nested selection uses only completed and published past folds, never the upcoming path."""
    t0 = perf_counter(); timestamp = parse_as_of(as_of)
    # Last Saturday strictly not later than the current decision date, then embargo.
    saturday = timestamp.date()-timedelta(days=(timestamp.weekday()-5) % 7)
    origins = [saturday-timedelta(days=14+7*i) for i in reversed(range(4))]
    cache = options.pop('_context_cache', None)
    if cache is None: cache = {}
    cells = [_context_cells(observations, product, o, calendar, timestamp) for o in origins]
    scores = {}; fold_scores = {}; failures = {}
    for window in context_windows(model, product):
        if any(c is None for c in cells):
            scores[str(window)] = None; failures[str(window)] = 'protected, unpublished or incomplete fixed inner week'
            continue
        predictions = [_context_fold(model, observations, product, o, calendar, window, cache, options) for o in origins]
        scores[str(window)] = _context_score(predictions, cells)
        fold_scores[str(window)] = [_context_score([f], [c]) for f, c in zip(predictions, cells)]
        if scores[str(window)] is None: failures[str(window)] = [p.get('reason') for p in predictions if not p.get('selectable')]
    base = scores['1024']; selected = 1024
    complete = all(s is not None for s in scores.values())
    winner = min(scores, key=lambda w: (scores[w]['MAE'], int(w) != 1024)) if complete else '1024'
    wins = 0
    if complete:
        wins = sum(c['MAE'] < b['MAE'] for c, b in zip(fold_scores[winner], fold_scores['1024']))
        if _context_guard(scores[winner], base) and wins >= 3: selected = int(winner)
    return {'selected_window': selected, 'best_MAE_window': int(winner), 'default_window': 1024,
            'candidate_scores': scores, 'fold_scores': fold_scores, 'failures': failures,
            'inner_origins': list(map(str, origins)), 'decision_as_of': timestamp.isoformat(),
            'winning_folds': wins, 'reason': 'past-only MAE and guardrails passed' if selected != 1024 else
            'default retained: incomplete comparison, tied/no robust gain or secondary metric deterioration',
            'runtime_seconds': perf_counter()-t0}


def context_experiments(observations, calendar, as_of, *, progress=False, **options):
    """Fixed nested walk-forward policy vs unchanged 1024 baseline; no fitting on evaluation labels."""
    import random
    t0 = perf_counter(); protocol = context_protocol(); result = {}
    cutoff = parse_as_of(as_of); cache = {}
    for product, models in CONTEXT_PROFILES.items():
        result[product] = {}
        for model in models:
            model_start = perf_counter(); phases = {}
            for phase, dates in protocol['phases'].items():
                folds = []; baseline_forecasts = []; selected_forecasts = []; all_cells = []
                for date_text in dates:
                    origin = parse_date(date_text)
                    timestamp = parse_as_of(date_text+'T23:59:00+09:00')
                    if timestamp >= cutoff: raise ValueError('고정 평가 날짜가 as-of 이전이어야 합니다')
                    choice = select_context_window(model, observations[product], product, timestamp, calendar,
                                                   **dict(options, _context_cache=cache))
                    base = _context_fold(model, observations[product], product, origin, calendar, 1024, cache, options)
                    selected = _context_fold(model, observations[product], product, origin, calendar,
                                             choice['selected_window'], cache, options)
                    cells = _context_cells(observations[product], product, origin, calendar, cutoff)
                    b = _context_score([base], [cells]); s = _context_score([selected], [cells])
                    baseline_forecasts.append(base); selected_forecasts.append(selected); all_cells.append(cells)
                    folds.append({'origin': date_text, 'selection': choice, 'baseline': b, 'optimized': s,
                                  'baseline_inference_seconds': base['runtime_seconds'],
                                  'optimized_inference_seconds': selected['runtime_seconds'],
                                  'incomplete': cells is None})
                    if progress: print(f'context {product} {model} {phase} {date_text}: {choice["selected_window"]}', flush=True)
                b = _context_score(baseline_forecasts, all_cells); s = _context_score(selected_forecasts, all_cells)
                differences = [f['optimized']['MAE']-f['baseline']['MAE'] for f in folds if f['optimized'] and f['baseline']]
                wins = sum(d < 0 for d in differences)
                upper = None
                if len(differences) == 8:
                    rng = random.Random(42)
                    boot = sorted(sum(rng.choices(differences, k=8))/8 for _ in range(2000))
                    upper = boot[int(.975*len(boot))]
                passed = bool(_context_guard(s, b) and wins >= 4 and upper is not None and upper < 0)
                phases[phase] = {'baseline': b, 'optimized': s, 'weekly_wins': wins,
                                 'paired_week_bootstrap_95_upper': upper, 'passed': passed, 'folds': folds,
                                 'MAE_gain_percent': 100*(1-s['MAE']/b['MAE']) if s and b and b['MAE'] else None}
            # Historical variable vintages and later-selected feature profiles prevent certification.
            statistical_pass = all(p['passed'] for p in phases.values())
            result[product][model] = {'phases': phases, 'statistical_gate_passed': statistical_pass,
                'adopted_as_default': False, 'default_window': 1024,
                'reason': 'conditional retrospective evidence only; publication/vintage and profile independence unverified'
                          if statistical_pass else 'fixed evaluation/confirmation gate not passed; keep 1024',
                'runtime_seconds': perf_counter()-model_start}
    return {'schema_version': 'iog-context-v1', 'protocol': protocol, 'context_results': result,
            'approved_profiles': [], 'runtime_seconds': perf_counter()-t0, 'unique_inferences': len(cache),
            'status': 'research_only', 'live_ready': False, 'comparisons': {}}
