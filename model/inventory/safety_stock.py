"""Newsvendor(뉴스벤더 모형), Critical Ratio(임계비율) 안전재고 및 Risk Pooling(리스크 풀링) 모듈."""

import math
from pathlib import Path
import re
from statistics import NormalDist, mean, pstdev


def _newsvendor_params(rules: dict | None = None) -> tuple[float, float, float, float]:
    """게임 설정(rules)으로부터 과잉비용(Co), 부족비용(Cu), 임계비율(CR), 표준정규 분위수(Z)를 실시간 동적 산출한다."""
    fg_hold = (rules or {}).get('fg_holding', {})
    short_cost = (rules or {}).get('shortage_unit', 250.0)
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


def compute_fg_safety_stock(prod: str, demand_series: dict, rules: dict, *, sigma: float | None = None, lead_days: int | None = None) -> int:
    """Newsvendor(CR=89.3%, Z*=1.242)와 수요 불확실성(sigma), 긴급 리드타임(L) 기반 완제품 안전재고(SS*)를 수리적으로 계산한다."""
    co, cu, cr, z_val = _newsvendor_params(rules)
    if lead_days is None:
        lead_m2_urgent = (rules or {}).get('lead', {}).get('M2', {}).get('urgent', 2)
        lead_days = max(1, int(lead_m2_urgent))
    items_per_job = (rules or {}).get('items_per_job', 1000)
    if sigma is None or sigma <= 0:
        vals = [float(v) for v in (demand_series or {}).values() if float(v) > 0]
        if len(vals) >= 2:
            sigma = pstdev(vals)
        elif vals:
            sigma = vals[0] * (0.0615 if prod == 'P1' else 0.0471)
        else:
            sigma = 185000.0 * 0.0615 if prod == 'P1' else 140000.0 * 0.0471
    # P2(BTC 연동) 극단치 변동성 상한 클리핑 (CV 20% 초과 방지)
    _vals_for_mu = [float(v) for v in (demand_series or {}).values() if float(v) > 0]
    _mu = mean(_vals_for_mu) if _vals_for_mu else (185000.0 if prod == 'P1' else 140000.0)
    max_cv = 0.20 if prod == 'P2' else 0.30
    if _mu > 0:
        sigma = min(sigma, _mu * max_cv)
    raw_ss = z_val * sigma * math.sqrt(max(1, lead_days))
    return math.ceil(raw_ss / items_per_job) * items_per_job


def compute_newsvendor_and_pooling(
    demand: dict,
    rules: dict,
    *,
    residuals: dict | None = None,
    backtests: dict | None = None,
    chosen_models: dict | None = None,
    observations: dict | None = None,
) -> dict:
    """Newsvendor(뉴스벤더 모형) Q* = μ + z·σ 및 M2 공용 자재 Risk Pooling(리스크 풀링) 효과를 실시간 계산한다."""
    co, cu, cr, z_val = _newsvendor_params(rules)
    p1_vals = [float(v) for v in demand.get('P1', {}).values() if float(v) > 0] or [0.0]
    p2_vals = [float(v) for v in demand.get('P2', {}).values() if float(v) > 0] or [0.0]

    mu_p1 = mean(p1_vals)
    mu_p2 = mean(p2_vals)

    def _resolve_sigma(prod: str, vals: list[float], mu_val: float) -> float:
        res_map = (residuals or {}).get(prod) or {}
        if isinstance(res_map, dict) and len(res_map) >= 2:
            r_std = pstdev(float(v) for v in res_map.values())
            if r_std > 0:
                return r_std
        model_id = (chosen_models or {}).get(prod)
        if model_id and backtests:
            val_metrics = (
                backtests.get(prod, {}).get('models', {}).get(model_id, {}).get('validation', {})
            )
            err_val = val_metrics.get('RMSE') or val_metrics.get('MAE')
            if isinstance(err_val, (int, float)) and err_val > 0:
                return float(err_val)
        if len(vals) > 1:
            v_std = pstdev(vals)
            if v_std > 0:
                return v_std
        obs_list = (observations or {}).get(prod) or []
        obs_vals = [float(r.get('value', r.get('quantity', r.get('demand', 0)))) for r in obs_list]
        obs_pos = [v for v in obs_vals if v > 0]
        if len(obs_pos) >= 2:
            o_std = pstdev(obs_pos)
            if o_std > 0:
                return o_std
        return mu_val * 0.10

    sigma_p1 = _resolve_sigma('P1', p1_vals, mu_p1)
    sigma_p2 = _resolve_sigma('P2', p2_vals, mu_p2)

    # 공통 날짜 기준 표본 상관계수 ρ(P1, P2) 실시간 동적 계산
    # 우선순위: ① 실제 관측치(역사 시장 데이터) → ② 검증 잔차 → ③ 예측치 시계열
    # 예측치 시계열을 마지막 순위로 두는 이유: 두 모델이 같은 기간 비슷한 추세를 보이면
    # 삼성↔BTC처럼 무관한 시장도 ρ가 과대 추정되는 아티팩트가 발생함
    def _pair_corr(pairs: list[tuple[float, float]]) -> float | None:
        if len(pairs) < 2:
            return None
        x_vals = [x for x, _ in pairs]
        y_vals = [y for _, y in pairs]
        mx, my = mean(x_vals), mean(y_vals)
        sx, sy = pstdev(x_vals), pstdev(y_vals)
        if sx <= 0 or sy <= 0:
            return None
        cov = sum((x - mx) * (y - my) for x, y in pairs) / len(pairs)
        return max(-1.0, min(1.0, cov / (sx * sy)))

    rho = None
    # ① 실제 관측치 우선 (가장 신뢰할 수 있는 실제 시장 상관)
    if observations:
        obs_by_date = {
            p: {
                str(r['date']): float(r.get('value', r.get('quantity', r.get('demand', 0))))
                for r in observations.get(p, [])
                if 'date' in r
            }
            for p in ('P1', 'P2')
        }
        common_obs = sorted(set(obs_by_date['P1']) & set(obs_by_date['P2']))
        obs_pairs = [
            (obs_by_date['P1'][d], obs_by_date['P2'][d])
            for d in common_obs
            if obs_by_date['P1'][d] > 0 and obs_by_date['P2'][d] > 0
        ]
        rho = _pair_corr(obs_pairs)
    # ② 검증 잔차 (예측 오차 간 공분산)
    if rho is None and isinstance((residuals or {}).get('P1'), dict) and isinstance((residuals or {}).get('P2'), dict):
        common_keys = sorted(set(residuals['P1']) & set(residuals['P2']))
        rho = _pair_corr([(float(residuals['P1'][k]), float(residuals['P2'][k])) for k in common_keys])
    # ③ 예측치 시계열 최후 수단 (모델 추세 아티팩트 주의)
    if rho is None:
        common_dates = sorted(set(demand.get('P1', {})) & set(demand.get('P2', {})))
        paired = [(float(demand['P1'][d]), float(demand['P2'][d])) for d in common_dates if float(demand['P1'][d]) > 0]
        rho = _pair_corr(paired)
    if rho is None:
        rho = 0.0

    # 완제품 동적 안전재고 SS* = Z * σ * √L (긴급 조달 리드타임 L 연동)
    lead_m2_urgent = (rules or {}).get('lead', {}).get('M2', {}).get('urgent', 2)
    fg_lead = max(1, int(lead_m2_urgent))
    items_per_job = (rules or {}).get('items_per_job', 1000)
    products_summary = {}
    for p, mu_val, sig_val in [('P1', mu_p1, sigma_p1), ('P2', mu_p2, sigma_p2)]:
        raw_ss = z_val * sig_val * math.sqrt(fg_lead)
        ss_jobs = math.ceil(raw_ss / items_per_job)
        ss = ss_jobs * items_per_job
        q_star = math.ceil(mu_val + ss)
        products_summary[p] = {
            'mu': round(mu_val, 2),
            'sigma': round(sig_val, 2),
            'z_value': z_val,
            'lead_days': fg_lead,
            'safety_stock': ss,
            'safety_jobs': ss_jobs,
            'q_star': q_star,
            'formula': f'SS*_{p} = Z({z_val:.2f}) × σ({sig_val:,.1f}) × √{fg_lead} = {ss:,}개 ({ss_jobs} Jobs)',
        }

    # M2 공용 자재(BOM: 2*P1 + 2*P2) 제품통합(Product Pooling) 리스크 풀링
    bom_p1_m2 = rules['bom']['P1']['M2']
    bom_p2_m2 = rules['bom']['P2']['M2']
    mu_m2 = bom_p1_m2 * mu_p1 + bom_p2_m2 * mu_p2
    sigma_m2_separate = bom_p1_m2 * sigma_p1 + bom_p2_m2 * sigma_p2
    var_m2_pooled = (
        (bom_p1_m2 * sigma_p1) ** 2
        + (bom_p2_m2 * sigma_p2) ** 2
        + 2.0 * rho * (bom_p1_m2 * sigma_p1) * (bom_p2_m2 * sigma_p2)
    )
    sigma_m2_pooled = math.sqrt(max(0.0, var_m2_pooled))

    lead_m1 = rules['lead']['M1']['normal']
    lead_m2 = rules['lead']['M2']['normal']
    lead_m3 = rules['lead']['M3']['normal']
    ss_m1 = math.ceil(z_val * (rules['bom']['P1']['M1'] * sigma_p1) * math.sqrt(max(1, lead_m1)))
    ss_m3 = math.ceil(z_val * (rules['bom']['P2']['M3'] * sigma_p2) * math.sqrt(max(1, lead_m3)))
    ss_separate = math.ceil(z_val * sigma_m2_separate * math.sqrt(max(1, lead_m2)))
    ss_pooled = math.ceil(z_val * sigma_m2_pooled * math.sqrt(max(1, lead_m2)))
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
        'material_buffers': {'M1': ss_m1, 'M2': ss_pooled, 'M3': ss_m3},
        'pooling': {
            'material': 'M2',
            'bom_expression': f'M2 = {bom_p1_m2}·P1 + {bom_p2_m2}·P2',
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
