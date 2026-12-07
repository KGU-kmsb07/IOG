"""수요예측 — 동결 프로파일(settings/demand_profile.json)의 채택 모델을 후보로,
토요일 23:59 기준 walk-forward 백테스트로 비교하고 선택된 모델로 종료일까지 예측한다."""
import json
import math
import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

from demand import chronos2, lightgbm, technical, timesfm, wma3
from demand.exogenous import Covariates, build as build_covariates
from settings.time import KST, date_range, parse_as_of, parse_date

DAYS_PER_MONTH = 30
AI_MODELS = ('chronos2', 'timesfm')
BASELINE = 'naive'   # 어제 값 그대로 — 백테스트 표에 비교 기준으로만 싣고, 추천·선택 후보는 아니다
# 풀 프로세스 1개가 chronos2 + timesfm(공변량 유·무)을 모두 올렸을 때의 최대 점유(측정값 + 여유)
AI_PROCESS_BYTES = 3 * 2**30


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
    if model == BASELINE:   # 마지막 값만 쓰므로 학습기간이 결과에 영향 없음
        return min(months.values()) * DAYS_PER_MONTH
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


def _one_thread():
    # 프로세스마다 OpenMP 전 코어를 쓰면 코어 수² 스레드로 과부하. LightGBM 예측값은 스레드 수와 무관(1·3·전체 비트 동일 확인)
    os.environ['OMP_NUM_THREADS'] = '1'


def cpu_pool():
    return ProcessPoolExecutor(os.cpu_count(), mp_context=mp.get_context('spawn'), initializer=_one_thread)


def ai_pool():
    """사전학습 모델(GPU, CUDA가 없으면 CPU) 전용 풀 — 프로세스마다 모델을 따로 올리므로 남은 VRAM(없으면 RAM)으로 개수를 제한.
    spawn: 부모가 CUDA를 초기화한 뒤라 fork하면 자식에서 CUDA를 쓸 수 없다."""
    import psutil
    import torch
    free = torch.cuda.mem_get_info()[0] if torch.cuda.is_available() else psutil.virtual_memory().available
    workers = max(1, min(os.cpu_count(), free // AI_PROCESS_BYTES))
    return ProcessPoolExecutor(workers, mp_context=mp.get_context('spawn'))


def _origin_path(model, origin, observations, product, rules, calendar, policy, exogenous):
    """백테스트 기준점 1개의 예측 — 풀 프로세스에서 실행. 반환: (경로, 초)."""
    t0 = perf_counter()
    cutoff = datetime.combine(origin, datetime.min.time(), tzinfo=KST).replace(hour=23, minute=59)
    path = predict(model, observations, product, cutoff, origin + timedelta(days=7),
                   rules, calendar, training_days(model, policy), exogenous)
    return path, perf_counter() - t0


def backtest(observations, product, models, as_of, rules, calendar, policy, exogenous, pools, progress=print):
    """pools = {'cpu': 풀, 'ai': 풀} — (모델, 기준점)마다 병렬 실행."""
    origins, actual = backtest_origins(observations, product, as_of, policy['forecast']['backtest_weeks'],
                                       rules, calendar)
    tasks = {}
    for model in models:
        pool = pools['ai' if model.partition('+')[0] in AI_MODELS else 'cpu']
        for origin in origins:
            args = (model, origin, observations, product, rules, calendar, policy, exogenous)
            tasks[model, origin] = pool.submit(_origin_path, *args)
    results = {}
    for model in models:
        residuals, abs_pct, failure, seconds = {}, [], None, 0.0
        for origin in origins:
            try:
                path, took = tasks[model, origin].result()
            except BrokenProcessPool:
                raise   # 워커가 죽은 것(메모리 부족 등)은 모델 실패가 아니다
            except Exception as exc:
                failure = f'{origin}: {type(exc).__name__}: {exc}'
                break
            seconds += took
            for d in date_range(origin + timedelta(days=1), origin + timedelta(days=7)):
                if _is_demand_day(product, d, rules, calendar):
                    residuals[d] = path[d] - actual[d]
                    abs_pct.append(abs(path[d] - actual[d]) / actual[d] * 100)
        row = {'model': model, 'origins': len(origins), 'seconds': seconds,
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
    ok = [m for m, r in results.items() if r['status'] == 'ok' and m != BASELINE]
    if not ok:
        raise RuntimeError(f'{product}: 모든 후보 모델의 백테스트가 실패했습니다')
    return {'origins': origins, 'models': results, 'recommended': min(ok, key=lambda m: results[m]['MAPE'])}


def outlook(observations, product, models, as_of, rules, calendar, policy, exogenous, pools, n=7):
    """후보마다 기준시각 이후 수요일 n개 예측의 방향 — 전날(첫날은 마지막 실제값) 대비 ↑ 상승, ↓ 하락, → 보합(±0.1% 이내)."""
    known = [r for r in observations if parse_as_of(r['available_at']) <= as_of
             and _is_demand_day(product, parse_date(r['date']), rules, calendar)]
    end = min(parse_date(known[-1]['date']) + timedelta(days=3 * n), calendar.end)   # 휴장일이 끼어도 n개가 들어가게
    tasks = {m: pools['ai' if m.partition('+')[0] in AI_MODELS else 'cpu'].submit(
        predict, m, observations, product, as_of, end, rules, calendar, training_days(m, policy), exogenous)
        for m in models}
    out = {}
    for m, task in tasks.items():
        try:
            path = [v for _, v in sorted(task.result().items())][:n]
        except BrokenProcessPool:
            raise
        except Exception:
            out[m] = '예측 실패'
            continue
        prev, arrows = known[-1]['value'], ''
        for v in path:
            r = (v - prev) / prev if prev else 0
            arrows += '↑' if r > 0.001 else '↓' if r < -0.001 else '→'
            prev = v
        out[m] = arrows
    return out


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
