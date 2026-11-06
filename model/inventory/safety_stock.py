"""Explicit policy alternatives; the user's 0.05 is never silently a z-score."""
import math
from pathlib import Path
import re
from statistics import NormalDist, pstdev


def assess(daily, targets):
    """Report goal shortfalls separately from physical inventory feasibility."""
    deficits = []
    materials = {}
    for material, target in targets.items():
        short = [{'date': row['date'], 'material': material,
                  'quantity': target - row['closing'][material]}
                 for row in daily if row['closing'][material] < target]
        deficits.extend(short)
        # A temporary crossing is not a sustained recovery.
        last_short = max((i for i, row in enumerate(daily)
                          if row['closing'][material] < target), default=-1)
        recovery = daily[last_short + 1]['date'] if last_short + 1 < len(daily) else None
        materials[material] = {
            'target': target, 'shortfall_days': len(short),
            'max_shortfall': max((r['quantity'] for r in short), default=0),
            'closing_shortfall': short[-1]['quantity'] if daily and last_short == len(daily)-1 else 0,
            'sustained_recovery_date': recovery,
        }
    return {'target_met': not deficits, 'deficits': deficits, 'materials': materials,
            'policy': 'replenishment_goal; shortfall does not invalidate physical feasibility'}


def read_ratio(path):
    raw = Path(path).read_text(encoding='utf-8-sig')
    match = re.search(r':\s*(\d+(?:\.\d+)?)\s*$', raw)
    if not match or not 0 <= float(match[1]) <= 1:
        raise ValueError('안전재고 설정은 0~1 숫자가 필요합니다')
    return float(match[1])


def compute(mean_daily, *, method='none', ratio=.05, errors=None, lead=1, service=.95):
    if not math.isfinite(mean_daily) or mean_daily < 0 or lead < 0:
        raise ValueError('안전재고 입력 오류')
    if method == 'none': return 0
    if method == 'ratio':
        if not 0 <= ratio <= 1: raise ValueError('비율 범위 오류')
        return math.ceil(mean_daily*ratio)
    if method == 'normal':
        if errors is None or len(errors) < 20: raise ValueError('정규근사: 검증 잔차 20건 필요')
        if not .5 < service < 1 or any(not math.isfinite(v) for v in errors): raise ValueError('서비스레벨/잔차 오류')
        return math.ceil(NormalDist().inv_cdf(service) * pstdev(errors) * math.sqrt(lead))
    raise ValueError('미등록 안전재고 정책')
