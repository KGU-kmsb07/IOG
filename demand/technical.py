"""Past-price features only: damped trend, RSI mean-reversion, MACD momentum, or Bollinger reversion."""
import math
from statistics import pstdev

STRATEGIES = ('technical.trend', 'technical.rsi')
ALL_STRATEGIES = ('technical.trend', 'technical.rsi', 'technical.macd', 'technical.bollinger')


def indicators(values):
    if len(values) < 26 or any(v <= 0 or not math.isfinite(v) for v in values):
        raise ValueError('기술지표는 유효 종가 26건 필요')
    changes = [b - a for a, b in zip(values[-15:-1], values[-14:])]
    gain = sum(max(v, 0) for v in changes) / 14
    loss = sum(max(-v, 0) for v in changes) / 14
    rsi = 50 if gain == loss == 0 else (100 if loss == 0 else 100 - 100 / (1 + gain / loss))
    returns = [math.log(b / a) for a, b in zip(values[-21:-1], values[-20:])]
    vol20 = pstdev(returns) if len(returns) > 1 else 0.01
    sma5 = sum(values[-5:]) / 5
    sma20 = sum(values[-20:]) / 20

    # Bollinger Bands (20-day, 2 std)
    var20 = sum((v - sma20) ** 2 for v in values[-20:]) / 20
    std20 = math.sqrt(var20)
    upper = sma20 + 2.0 * std20
    lower = sma20 - 2.0 * std20
    last_val = values[-1]
    bandwidth = (upper - lower) / sma20 if sma20 > 0 else 0.0
    pct_b = (last_val - lower) / (upper - lower) if (upper - lower) > 0 else 0.5

    # MACD (12, 26, 9)
    # Compute full series for EMA to stabilize
    ema12_seq, ema26_seq = [], []
    e12 = values[0]
    e26 = values[0]
    a12, a26 = 2.0 / 13.0, 2.0 / 27.0
    for v in values:
        e12 = a12 * v + (1.0 - a12) * e12
        e26 = a26 * v + (1.0 - a26) * e26
        ema12_seq.append(e12)
        ema26_seq.append(e26)
    macd_line = [m12 - m26 for m12, m26 in zip(ema12_seq, ema26_seq)]
    sig = macd_line[0]
    a9 = 2.0 / 10.0
    for m in macd_line:
        sig = a9 * m + (1.0 - a9) * sig
    macd_val = macd_line[-1]
    macd_hist = macd_val - sig

    return {
        'sma5': sma5,
        'sma20': sma20,
        'rsi14_simple': rsi,
        'volatility20': vol20,
        'mean_log_return20': sum(returns) / 20,
        'bollinger_upper': upper,
        'bollinger_lower': lower,
        'bollinger_pct_b': pct_b,
        'bollinger_bandwidth': bandwidth,
        'macd': macd_val,
        'macd_signal': sig,
        'macd_hist': macd_hist,
    }


def predict(values, horizon, strategy='technical.trend'):
    features = indicators(values)
    if strategy == 'technical.trend':
        drift = max(-.03, min(.03, math.log(features['sma5'] / features['sma20']) / 7.5))
    elif strategy == 'technical.rsi':
        drift = -(features['rsi14_simple'] - 50) / 50 * min(.03, features['volatility20'])
    elif strategy == 'technical.macd':
        # Normalized MACD histogram signal bounded by 20-day volatility
        scale = max(1e-6, features['sma20'] * 0.01)
        norm_hist = features['macd_hist'] / scale
        drift = max(-.03, min(.03, norm_hist * min(.02, features['volatility20'])))
    elif strategy == 'technical.bollinger':
        # Mean reversion towards SMA20 based on %B deviation from middle (0.5)
        # pct_b > 1.0 -> overbought (negative drift); pct_b < 0.0 -> oversold (positive drift)
        deviation = 0.5 - features['bollinger_pct_b']
        drift = max(-.03, min(.03, deviation * min(.03, features['volatility20'] * 1.5)))
    else:
        raise ValueError(f'기술 전략 오류: {strategy}')

    # Damping prevents extrapolating a short trend exponentially without bound.
    return [values[-1] * math.exp(drift * sum(.9 ** k for k in range(h))) for h in range(1, horizon + 1)]
