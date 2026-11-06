"""Discount demand response hypotheses: Linear, Iso-elastic, and Exponential models."""
import math
from decimal import Decimal

MODELS = ('linear', 'isoelastic', 'exponential')


def response(demand, discount, elasticity=1, model='linear'):
    """Compute updated demand under given discount rate, elasticity, and response curve model."""
    if not all(math.isfinite(v) for v in (demand, discount, elasticity)) or demand < 0 or not 0 <= discount <= 1 or elasticity < 0:
        raise ValueError('수요/할인/탄력성 오류')
    if model not in MODELS:
        raise ValueError(f'미등록 수요반응 모델: {model}')

    if discount == 0 or elasticity == 0:
        return float(demand)

    if model == 'linear':
        return float(Decimal(str(demand)) * (1 + Decimal(str(elasticity)) * Decimal(str(discount))))
    elif model == 'isoelastic':
        # Constant price elasticity model: Q = Q0 * (1 - discount)^(-elasticity)
        if discount == 1: raise ValueError('등탄력성 반응은 100% 할인에서 정의되지 않습니다')
        factor = (1.0 - float(discount)) ** (-float(elasticity))
        return float(demand * factor)
    elif model == 'exponential':
        # Log-linear semi-elasticity model: Q = Q0 * exp(elasticity * discount)
        factor = math.exp(float(elasticity) * float(discount))
        return float(demand * factor)


def scenario(demand, rates, elasticity, model='linear', *, apply_date=None):
    """Independent product hypotheses, optionally limited to the one specified sales date."""
    return {p: {day: response(value, rates.get(p, 0) if apply_date is None or day == str(apply_date) else 0,
                             elasticity.get(p, 0) if isinstance(elasticity, dict) else elasticity, model=model)
                for day, value in path.items()} for p, path in demand.items()}
