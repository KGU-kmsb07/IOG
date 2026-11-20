"""Official LightGBM log-return forecasting; no substitute prediction engine."""
import math
import os
from statistics import pstdev


def features(values, product):
    """Rich multi-horizon technical and momentum features."""
    logs = [math.log(b / a) for a, b in zip(values[:-1], values[1:])]
    n_logs = len(logs)
    if n_logs < 20:
        raise ValueError('최소 21개 관측 필요')

    sma5 = sum(values[-5:]) / 5
    sma20 = sum(values[-20:]) / 20
    disp5 = (values[-1] / sma5) - 1.0
    disp20 = (values[-1] / sma20) - 1.0

    if product == 'P1':
        lags = [logs[-k] for k in (1, 2, 3, 5)]
        mean5 = sum(logs[-5:]) / 5
        mean20 = sum(logs[-20:]) / 20
        vol5 = pstdev(logs[-5:]) if len(logs) >= 5 else 0.01
        vol20 = pstdev(logs[-20:]) if len(logs) >= 20 else 0.01
        return [*lags, mean5, mean20, vol5, vol20, disp5, disp20]

    if product == 'P2':
        lags = [logs[-k] for k in (1, 2, 7, 14)]
        mean7 = sum(logs[-7:]) / 7
        mean28 = sum(logs[-28:]) / 28 if n_logs >= 28 else sum(logs) / n_logs
        vol7 = pstdev(logs[-7:]) if len(logs) >= 7 else 0.01
        vol28 = pstdev(logs[-28:]) if len(logs) >= 28 else 0.01
        return [*lags, mean7, mean28, vol7, vol28, disp5, disp20]

    raise ValueError(f'알 수 없는 제품: {product}')


def predict(values, horizon, product='P1', *, extra_features=None, future_features=None, drop_dispersion=False):
    """Train the official LightGBM implementation; import failures are not substituted."""
    import lightgbm as lgb
    import numpy as np
    if len(values) < 90 or any(v <= 0 or not math.isfinite(v) for v in values):
        raise ValueError('LightGBM은 유효 관측 최소 90건 필요')
    def make_features(path, extra):
        row = features(path, product)
        return (row[:-2] if drop_dispersion else row) + list(extra)
    x, target = [], []
    for t in range(30, len(values)):
        x.append(make_features(values[:t], extra_features[t] if extra_features is not None else []))
        target.append(math.log(values[t]/values[t-1]))
    dataset = lgb.Dataset(np.asarray(x), label=np.asarray(target))
    base_params = {
        'objective': 'regression',
        'verbosity': -1,
        'num_leaves': 7,
        'learning_rate': .05,
        'min_data_in_leaf': 10,
        'seed': 42,
        'num_threads': -1,
        'deterministic': True,
        'force_col_wise': True,
    }
    use_cuda = os.environ.get('LIGHTGBM_ENABLE_CUDA') == '1' or os.environ.get('LIGHTGBM_DEVICE') == 'cuda'
    if use_cuda:
        try:
            model = lgb.train({**base_params, 'device': 'cuda'}, dataset, num_boost_round=40)
        except Exception:
            dataset = lgb.Dataset(np.asarray(x), label=np.asarray(target))
            model = lgb.train({**base_params, 'device': 'cpu'}, dataset, num_boost_round=40)
    else:
        model = lgb.train({**base_params, 'device': 'cpu'}, dataset, num_boost_round=40)
    path, output = list(values), []
    for step in range(horizon):
        extra = future_features[step] if future_features is not None else []
        drift = float(model.predict(np.asarray([make_features(path, extra)]), num_threads=-1)[0])
        value = path[-1]*math.exp(max(-.2, min(.2, drift)))
        path.append(value)
        output.append(value)
    return output
