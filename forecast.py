"""수요예측 — 동결 프로파일(settings/demand_profile.json)의 채택 모델을 후보로,
토요일 23:59 기준 walk-forward 백테스트로 비교하고 선택된 모델로 종료일까지 예측한다."""
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

from demand import chronos2, lightgbm, technical, timesfm, wma3
from demand.exogenous import Covariates, build as build_covariates
from settings.time import KST, date_range, parse_as_of, parse_date

DAYS_PER_MONTH = 30


def candidates(profile_path, product):
    profile = json.loads(Path(profile_path).read_text(encoding='utf-8'))
    if product not in profile.get('selections', {}):
        raise ValueError(f'demand_profile.json에 {product} 채택 모델이 없습니다')
    models = list(dict.fromkeys(e['retained_model'] for e in profile['selections'][product].values()))
    if 'naive' in models:
        raise ValueError('Naive 모델은 기준선 전용이라 실전 후보가 될 수 없습니다')
    return models


def training_days(model, policy):
    family = model.partition('+')[0].split('.')[0]
    months = policy['forecast']['training_months']
    if family not in months:
        raise ValueError(f'policy.json training_months에 {family} 학습기간이 없습니다')
    return months[family] * DAYS_PER_MONTH


def _is_demand_day(product, day, rules, calendar):
    return rules['weekend_demand'][product] or calendar.is_session(day)


def predict(model, observations, product, cutoff, end, rules, calendar, window_days, exogenous):
    """cutoff 시각까지 확정된 관측만으로 (마지막 관측 다음날 ~ end) 예측. 반환: {date: float}."""
    training = [r for r in observations
                if parse_as_of(r['available_at']) <= cutoff
                and parse_date(r['date']) >= cutoff.date() - timedelta(days=window_days)
                and _is_demand_day(product, parse_date(r['date']), rules, calendar)]
    if len(training) < 3:
        raise ValueError(f'{model}: 학습 관측이 {len(training)}건뿐입니다')
    last = parse_date(training[-1]['date'])
    future = [d for d in date_range(last + timedelta(days=1), end) if _is_demand_day(product, d, rules, calendar)]
    if not future:
        return {}
    values = [r['value'] for r in training]
    base, _, groups = model.partition('+')
    cov = None
    if groups:
        cov = build_covariates(training, future, cutoff, groups.split(','), Covariates(exogenous),
                               lag_external=base == 'lightgbm')
    h = len(future)
    if base in wma3.STRATEGIES:
        out = wma3.predict(values, h, base)
    elif base in technical.ALL_STRATEGIES:
        out = technical.predict(values, h, base)
    elif base == 'lightgbm':
        past = list(zip(*cov['past'].values())) if cov else None
        fut = list(zip(*cov['future'].values())) if cov else None
        out = lightgbm.predict(values, h, product, extra_features=past, future_features=fut)
    elif base == 'chronos2':
        out = chronos2.predict(values, h, covariates=cov)
    elif base == 'timesfm':
        out = timesfm.predict(values, h, covariates=cov)
    else:
        raise ValueError(f'등록되지 않은 수요모델: {model}')
    if len(out) != h or any(not math.isfinite(v) or v < 0 for v in out):
        raise ValueError(f'{model}: 예측값 길이/유한성/비음수 검증 실패')
    return dict(zip(future, out))


def backtest_origins(observations, product, as_of, weeks, rules, calendar):
    """토요일 23:59(주간 입력 마감) 기준점 중, 다음 일~토 실제값이 모두 확정된 최근 weeks개."""
    actual = {parse_date(r['date']): r['value'] for r in observations if parse_as_of(r['available_at']) <= as_of}
    origins = []
    day = max(actual) - timedelta(days=7)
    while day >= min(actual) and len(origins) < weeks:
        if day.weekday() == 5:
            targets = [d for d in date_range(day + timedelta(days=1), day + timedelta(days=7))
                       if _is_demand_day(product, d, rules, calendar)]
            if all(d in actual for d in targets):
                origins.append(day)
        day -= timedelta(days=1)
    if not origins:
        raise ValueError(f'{product}: 백테스트 기준점(실제값이 확정된 토요일)이 없습니다')
    return sorted(origins), actual


def backtest(observations, product, models, as_of, rules, calendar, policy, exogenous, progress=print):
    origins, actual = backtest_origins(observations, product, as_of, policy['forecast']['backtest_weeks'],
                                       rules, calendar)
    results = {}
    for model in models:
        t0 = perf_counter()
        residuals, abs_pct, failure = {}, [], None
        for origin in origins:
            cutoff = datetime.combine(origin, datetime.min.time(), tzinfo=KST).replace(hour=23, minute=59)
            try:
                path = predict(model, observations, product, cutoff, origin + timedelta(days=7),
                               rules, calendar, training_days(model, policy), exogenous)
            except Exception as exc:
                failure = f'{origin}: {type(exc).__name__}: {exc}'
                break
            for d in date_range(origin + timedelta(days=1), origin + timedelta(days=7)):
                if _is_demand_day(product, d, rules, calendar):
                    residuals[d] = path[d] - actual[d]
                    abs_pct.append(abs(path[d] - actual[d]) / actual[d] * 100)
        row = {'model': model, 'origins': len(origins), 'seconds': perf_counter() - t0,
               'training_days': training_days(model, policy)}
        if failure:
            row.update(status='failed', reason=failure)
        else:
            errs = list(residuals.values())
            row.update(status='ok', n=len(errs), MAE=sum(abs(e) for e in errs) / len(errs),
                       RMSE=math.sqrt(sum(e * e for e in errs) / len(errs)),
                       MAPE=sum(abs_pct) / len(abs_pct), Bias=sum(errs) / len(errs), residuals=residuals)
        results[model] = row
        progress(f'   {product} {model:<28} {row["status"]:<6} {row["seconds"]:6.1f}s')
    ok = [m for m, r in results.items() if r['status'] == 'ok']
    if not ok:
        raise RuntimeError(f'{product}: 모든 후보 모델의 백테스트가 실패했습니다')
    return {'origins': origins, 'models': results, 'recommended': min(ok, key=lambda m: results[m]['MAE'])}


def final_forecast(model, observations, product, as_of, start, end, rules, calendar, policy, exogenous):
    """start~end 일별 수요(정수). 이미 확정된 날은 실제값, 비거래일 P1은 0."""
    path = predict(model, observations, product, as_of, end, rules, calendar, training_days(model, policy), exogenous)
    known = {parse_date(r['date']): r['value'] for r in observations if parse_as_of(r['available_at']) <= as_of}
    out = {}
    for d in date_range(start, end):
        if not _is_demand_day(product, d, rules, calendar):
            out[d] = 0
        elif d in path:
            out[d] = math.floor(path[d])
        elif d in known:
            out[d] = math.floor(known[d])
        else:
            raise ValueError(f'{product} {d}: 예측도 실제값도 없습니다')
    return out
