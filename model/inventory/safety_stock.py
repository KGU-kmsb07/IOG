"""Newsvendor(뉴스벤더 모형), Critical Ratio(임계비율) 안전재고 및 Risk Pooling(리스크 풀링) 모듈."""

import math
from pathlib import Path
import re
from statistics import NormalDist, mean, pstdev


def _newsvendor_params(rules: dict | None = None) -> tuple[float, float, float, float]:
    """게임 설정(rules)으로부터 과잉비용(Co), 부족비용(Cu), 임계비율(CR), 표준정규 분위수(Z)를 실시간 동적 산출한다."""
    fg_hold = (rules or {}).get('fg_holding', {})
    short_cost = (rules or {}).get('shortage_cost', {})
    co = float(fg_hold.get('P1', 30.0)) if isinstance(fg_hold, dict) else float(fg_hold or 30.0)
    cu = float(short_cost.get('P1', 250.0)) if isinstance(short_cost, dict) else float(short_cost or 250.0)
    cr = cu / (co + cu) if (co + cu) > 0 else 0.5
    cr_clamped = min(max(cr, 0.0001), 0.9999)
    z = round(NormalDist().inv_cdf(cr_clamped), 4)
    return co, cu, cr, z


def read_ratio(path) -> float:
    """안전재고 비율 설정 파일(0~1)을 읽는다."""
    raw = Path(path).read_text(encoding='utf-8-sig')
    match = re.search(r':\s*(\d+(?:\.\d+)?)\s*$', raw)
    if not match or not 0 <= float(match[1]) <= 1:
        raise ValueError('안전재고 설정은 0~1 숫자가 필요합니다')
    return float(match[1])


def compute(mean_daily, *, method='none', ratio=0.05, errors=None, lead=1, service=0.95, std_daily=None, rules=None, material=None) -> int:
    """자재별 안전재고(Safety Stock) 목표 수량을 산출한다."""
    if not math.isfinite(mean_daily) or mean_daily < 0 or lead < 0:
        raise ValueError('안전재고 입력 오류')
    if method == 'none':
        return 0
    if method == 'ratio':
        if not 0 <= ratio <= 1:
            raise ValueError('비율 범위 오류')
        return math.ceil(mean_daily * ratio)
    if method == 'newsvendor':
        _, _, _, z_val = _newsvendor_params(rules)
        sigma = std_daily if (std_daily is not None and std_daily > 0) else (
            pstdev(errors) if (errors and len(errors) >= 2) else mean_daily * 0.15
        )
        return math.ceil(z_val * sigma * math.sqrt(max(1, lead)))
    if method == 'normal':
        if errors is None or len(errors) < 20:
            raise ValueError('정규근사: 검증 잔차 20건 필요')
        if not 0.5 < service < 1 or any(not math.isfinite(v) for v in errors):
            raise ValueError('서비스레벨/잔차 오류')
        return math.ceil(NormalDist().inv_cdf(service) * pstdev(errors) * math.sqrt(lead))
    raise ValueError(f'미등록 안전재고 정책: {method}')


def compute_newsvendor_and_pooling(demand: dict, rules: dict) -> dict:
    """Newsvendor(뉴스벤더 모형) Q* = μ + z·σ 및 M2 공용 자재 Risk Pooling(리스크 풀링) 효과를 실시간 계산한다."""
    co, cu, cr, z_val = _newsvendor_params(rules)
    p1_vals = [float(v) for v in demand.get('P1', {}).values() if float(v) > 0] or [0.0]
    p2_vals = [float(v) for v in demand.get('P2', {}).values() if float(v) > 0] or [0.0]

    mu_p1 = mean(p1_vals)
    mu_p2 = mean(p2_vals)
    sigma_p1 = pstdev(p1_vals) if len(p1_vals) > 1 else mu_p1 * 0.10
    sigma_p2 = pstdev(p2_vals) if len(p2_vals) > 1 else mu_p2 * 0.10

    # 공통 날짜 기준 표본 상관계수 ρ(P1, P2) 실시간 동적 계산
    common_dates = sorted(set(demand.get('P1', {})) & set(demand.get('P2', {})))
    paired = [(float(demand['P1'][d]), float(demand['P2'][d])) for d in common_dates if float(demand['P1'][d]) > 0]
    if len(paired) >= 2:
        x_vals = [x for x, _ in paired]
        y_vals = [y for _, y in paired]
        mx, my = mean(x_vals), mean(y_vals)
        sx, sy = pstdev(x_vals), pstdev(y_vals)
        cov = sum((x - mx) * (y - my) for x, y in paired) / len(paired)
        rho = max(-1.0, min(1.0, cov / (sx * sy))) if sx > 0 and sy > 0 else 0.0
    else:
        rho = 0.0

    # 제품별 Newsvendor 최적 목표량 Q* = μ + Z * σ
    products_summary = {}
    for p, mu_val, sig_val in [('P1', mu_p1, sigma_p1), ('P2', mu_p2, sigma_p2)]:
        ss = math.ceil(z_val * sig_val)
        q_star = math.ceil(mu_val + z_val * sig_val)
        products_summary[p] = {
            'mu': round(mu_val, 2),
            'sigma': round(sig_val, 2),
            'z_value': z_val,
            'safety_stock': ss,
            'q_star': q_star,
            'formula': f'Q*_{p} = μ({mu_val:,.1f}) + {z_val:.2f} × σ({sig_val:,.1f}) = {q_star:,}개 (안전재고 {ss:,}개)',
        }

    # M2 공용 자재(BOM: 2*P1 + 2*P2) 제품통합(Product Pooling) 리스크 풀링
    bom_p1 = rules['bom']['P1']['M2']
    bom_p2 = rules['bom']['P2']['M2']
    mu_m2 = bom_p1 * mu_p1 + bom_p2 * mu_p2
    sigma_m2_separate = bom_p1 * sigma_p1 + bom_p2 * sigma_p2
    var_m2_pooled = (
        (bom_p1 * sigma_p1) ** 2
        + (bom_p2 * sigma_p2) ** 2
        + 2.0 * rho * (bom_p1 * sigma_p1) * (bom_p2 * sigma_p2)
    )
    sigma_m2_pooled = math.sqrt(max(0.0, var_m2_pooled))

    lead_m2 = rules['lead']['M2']['normal']
    ss_separate = math.ceil(z_val * sigma_m2_separate * math.sqrt(lead_m2))
    ss_pooled = math.ceil(z_val * sigma_m2_pooled * math.sqrt(lead_m2))
    reduction_qty = max(0, ss_separate - ss_pooled)
    reduction_pct = (
        round((1.0 - sigma_m2_pooled / sigma_m2_separate) * 100, 2)
        if sigma_m2_separate > 0 else 0.0
    )

    return {
        'co': co,
        'cu': cu,
        'critical_ratio': round(cr, 6),
        'critical_ratio_pct': round(cr * 100, 2),
        'z_score': z_val,
        'cr_formula': f'CR = Cu / (Co + Cu) = {cu:.0f} / ({co:.0f} + {cu:.0f}) = {cu:.0f} / {co + cu:.0f} ≈ {cr * 100:.2f}%  ⇒  Z = Φ⁻¹({cr:.4f}) ≈ {z_val:.2f}',
        'q_star_formula': 'Q* = μ + Z·σ  (리드타임 L일 반영 시 SS_L = Z·σ·√L)',
        'products': products_summary,
        'pooling': {
            'material': 'M2',
            'bom_expression': f'M2 = {bom_p1}·P1 + {bom_p2}·P2',
            'rho': round(rho, 4),
            'mu_m2': round(mu_m2, 2),
            'sigma_separate': round(sigma_m2_separate, 2),
            'sigma_pooled': round(sigma_m2_pooled, 2),
            'lead_days': lead_m2,
            'ss_separate': ss_separate,
            'ss_pooled': ss_pooled,
            'saved_safety_stock': reduction_qty,
            'volatility_reduction_pct': reduction_pct,
            'pooling_formula': (
                f'σ_M2,pool = √[(2σ_P1)² + (2σ_P2)² + 2ρ(2σ_P1)(2σ_P2)] = {sigma_m2_pooled:,.2f} '
                f'≤ 분리 합산(2σ_P1 + 2σ_P2 = {sigma_m2_separate:,.2f}) '
                f'[변동성 {reduction_pct:.2f}% 절감, 안전재고 {reduction_qty:,}개 절감]'
            ),
        },
    }


def assess(daily, targets):
    """목표 안전재고 미달 일수와 지속 회복일을 물리적 결품과 분리하여 평가한다."""
    deficits = []
    materials = {}
    for material, target in targets.items():
        short = [
            {'date': row['date'], 'material': material, 'quantity': target - row['closing'][material]}
            for row in daily
            if row['closing'][material] < target
        ]
        deficits.extend(short)
        last_short = max((i for i, row in enumerate(daily) if row['closing'][material] < target), default=-1)
        recovery = daily[last_short + 1]['date'] if last_short + 1 < len(daily) else None
        materials[material] = {
            'target': target,
            'shortfall_days': len(short),
            'max_shortfall': max((r['quantity'] for r in short), default=0),
            'closing_shortfall': short[-1]['quantity'] if daily and last_short == len(daily) - 1 else 0,
            'sustained_recovery_date': recovery,
        }
    return {
        'target_met': not deficits,
        'deficits': deficits,
        'materials': materials,
        'policy': 'replenishment_goal; shortfall does not invalidate physical feasibility',
    }
