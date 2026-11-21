"""안전재고(SS*)와 SS* 목표재고 기반 생산 Jobs 산출.

SS*  = ceil(Z* · σ · √L / 1Job) · 1Job,  Z* = Φ⁻¹(Cu / (Cu + Co))
Jobs = min(MAX_JOBS, ceil(max(0, D − 기초재고 + 목표재고) / 1Job))
σ는 선택한 수요모델의 백테스트 예측오차(RMSE)에서만 구한다.
"""
import math
from statistics import NormalDist


def critical_ratio(rules):
    cu, co = rules['shortage_unit'], rules['fg_holding']
    if cu + co <= 0:
        raise ValueError('품절비와 재고유지비가 모두 0이면 임계비율을 정의할 수 없습니다')
    return cu / (cu + co)


def z_star(rules):
    return NormalDist().inv_cdf(critical_ratio(rules))


def forecast_sigma(residuals):
    """백테스트 오차(예측−실제)의 RMSE."""
    if len(residuals) < 2:
        raise ValueError(f'σ 산출에 필요한 백테스트 오차가 부족합니다 ({len(residuals)}건)')
    return math.sqrt(sum(e * e for e in residuals) / len(residuals))


def residual_correlation(res_a, res_b):
    """같은 날짜의 두 제품 예측오차 상관계수 ρ (M2 공용자재 리스크 풀링용)."""
    common = sorted(set(res_a) & set(res_b))
    if len(common) < 3:
        raise ValueError(f'P1·P2 공통 날짜 백테스트 오차가 부족해 ρ를 구할 수 없습니다 ({len(common)}일)')
    xs, ys = [res_a[d] for d in common], [res_b[d] for d in common]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        raise ValueError('예측오차 분산이 0이라 ρ를 구할 수 없습니다')
    return sxy / (sx * sy)


def _fg_lead(rules):
    if 'urgent' not in rules['lead']['M2']:
        raise ValueError('완제품 SS*의 리드타임으로 쓸 M2 긴급 리드타임 설정이 없습니다')
    return rules['lead']['M2']['urgent']


def fg_safety_stock(sigma, rules):
    """완제품 SS* — 가장 빠른 보충 경로(M2 긴급 리드타임) 동안의 수요 불확실성."""
    ipj = rules['items_per_job']
    return math.ceil(z_star(rules) * sigma * math.sqrt(_fg_lead(rules)) / ipj) * ipj


FG_MULTIPLIERS = (1.0, 1.3, 1.5, 1.8, 2.0, 2.3, 2.5, 2.8, 3.0)


def scale_fg(ss, multiplier, rules):
    """생산용 완제품 SS* × 배수, 1 Job 단위로 올림. round로 부동소수 오차(35000×1.8 = 63000.000…01)를 먼저 없앤다."""
    ipj = rules['items_per_job']
    return math.ceil(round(ss * multiplier) / ipj) * ipj


def fg_targets(ss, days, endgame, ratio, rules):
    """일별 완제품 목표재고. 종료일까지 남은 날이 보충 리드타임보다 짧으면 선형으로 줄여
    종료일 당일에는 SS* × ratio만 남긴다 (잔존가치 0)."""
    lead, ipj = _fg_lead(rules), rules['items_per_job']
    targets = {}
    for day in days:
        remaining = (endgame - day).days
        factor = ratio + (1 - ratio) * min(1.0, remaining / lead)
        targets[day] = math.ceil(ss * factor / ipj) * ipj
    return targets


def material_safety_stock(sigma_fg, rho, rules):
    """자재 SS*. 공용 자재(M2)는 σ = √(Σ(bom·σ_p)² + 2ρ·Π(bom·σ_p))로 풀링한다."""
    z, result = z_star(rules), {}
    for m in rules['lead']:
        parts = [rules['bom'][p][m] * sigma_fg[p] for p in sigma_fg if rules['bom'][p][m]]
        var = sum(x * x for x in parts)
        if len(parts) == 2:
            var += 2 * rho * parts[0] * parts[1]
        elif len(parts) > 2:
            raise ValueError(f'{m}: 세 제품 이상 공용 자재 풀링은 지원하지 않습니다')
        result[m] = math.ceil(z * math.sqrt(max(0.0, var)) * math.sqrt(rules['lead'][m]['normal']))
    return result


def material_targets(ss_m, days, endgame, rules):
    """일별 자재 목표재고. 종료일에 남는 자재는 전액 손실이므로 일반 리드타임 안쪽에서 0까지 줄인다."""
    targets = {}
    for m, ss in ss_m.items():
        lead = rules['lead'][m]['normal']
        targets[m] = {d: math.ceil(ss * min(1.0, (endgame - d).days / lead)) for d in days}
    return targets


def production_allowed(product, day, rules, calendar):
    """주말 수요가 없는 제품(P1)은 거래일에만 생산, 주말 수요가 있는 제품(P2)은 매일 생산."""
    return rules['weekend_demand'][product] or calendar.is_session(day)


def target_jobs(demand, opening, target, rules):
    ipj = rules['items_per_job']
    return min(rules['max_jobs'], math.ceil(max(0, demand - opening + target) / ipj))


def production_plan(days, demand, opening, targets, rules, calendar, caps=None, locked=None):
    """SS* 목표재고 정책으로 제품별 일별 Jobs를 전진 계산.
    caps={(p, day): 최대 Jobs}, locked={(p, day): 게임에 이미 입력된 Jobs (공식 대신 이 값)}."""
    caps, locked = caps or {}, locked or {}
    ipj, jobs = rules['items_per_job'], {}
    for p in demand:
        stock = opening[p]
        for day in days:
            j = 0
            if (p, day) in locked:
                j = locked[(p, day)]
            elif production_allowed(p, day, rules, calendar):
                j = target_jobs(demand[p][day], stock, targets[p][day], rules)
            j = min(j, caps.get((p, day), j))
            jobs[(p, day)] = j
            available = stock + j * ipj
            stock = available - min(available, demand[p][day])
    return jobs
