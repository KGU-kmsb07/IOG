"""Univariate demand baselines. Values are chronological, confirmed observations."""
import math

STRATEGIES = ('naive', 'sma3', 'wma3.fixed', 'wma3.recursive')


def predict(values, horizon, strategy='wma3.recursive'):
    if strategy not in STRATEGIES or type(horizon) is not int or horizon < 0:
        raise ValueError('전략/예측기간 오류')
    if len(values) < 3 or any(not math.isfinite(v) or v <= 0 for v in values):
        raise ValueError('동일 비교를 위해 확정 양수 관측 최소 3건 필요')
    history, result = list(map(float, values)), []
    for _ in range(horizon):
        if strategy == 'naive': value = history[-1]
        elif strategy == 'sma3': value = sum(history[-3:])/3
        else: value = (3*history[-1] + 2*history[-2] + history[-3])/6
        result.append(value)
        if strategy == 'wma3.recursive': history.append(value)
    return result
