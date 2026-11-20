"""게임 규칙 로더 — IOG_program_setting.txt 하나만을 비용·BOM·리드타임의 출처로 쓴다."""
import json
import math
from pathlib import Path

PRODUCTS = ('P1', 'P2')
MATERIALS = ('M1', 'M2', 'M3')
# 제품별 자재 사용 여부(게임 고정 구조). 소요량 숫자는 설정 파일의 M*_QTY_PER_ITEM에서 읽는다.
BOM_MEMBERSHIP = {'P1': ('M1', 'M2'), 'P2': ('M2', 'M3')}
# 게임 규칙: 작업시간 = floor(Makespan / 100)
MAKESPAN_PER_HOUR = 100


def _read_settings(path):
    values = {}
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        fields = line.split('\t')
        if len(fields) >= 2 and fields[0].strip():
            values[fields[0].strip()] = fields[1].strip()
    return values


def load_rules(path):
    values = _read_settings(path)

    def raw(key):
        if key not in values:
            raise ValueError(f'설정 파일에 {key} 항목이 없습니다: {path}')
        return values[key]

    def number(key):
        v = float(raw(key))
        if not math.isfinite(v) or v < 0:
            raise ValueError(f'설정값은 0 이상의 유한수여야 합니다: {key}={raw(key)}')
        return v

    def integer(key):
        v = number(key)
        if not v.is_integer():
            raise ValueError(f'정수 설정이 필요합니다: {key}={raw(key)}')
        return int(v)

    def boolean(key):
        v = raw(key)
        if v not in ('True', 'False'):
            raise ValueError(f'True/False 설정이 필요합니다: {key}={v}')
        return v == 'True'

    lead, unit_cost, order_cost = {}, {}, {}
    for m in MATERIALS:
        lead[m] = {'normal': integer(f'{m}_NORMAL_LEADTIME')}
        unit_cost[m] = {'normal': number(f'{m}_NORMAL_COST')}
        order_cost[m] = {'normal': number(f'{m}_ORDER_COST')}
        if f'{m}_URGENT_LEADTIME' in values:
            lead[m]['urgent'] = integer(f'{m}_URGENT_LEADTIME')
            unit_cost[m]['urgent'] = number(f'{m}_URGENT_COST')
            order_cost[m]['urgent'] = number(f'{m}_ORDER_COST')

    rules = {
        'source': str(path),
        'bom': {p: {m: (integer(f'{m}_QTY_PER_ITEM') if m in BOM_MEMBERSHIP[p] else 0)
                    for m in MATERIALS} for p in PRODUCTS},
        'items_per_job': integer('NUM_ITEMS_PER_JOB'),
        'max_jobs': integer('MAX_JOBS'),
        'machines': integer('NUM_MACHINES'),
        'max_stock': integer('MAX_STOCK'),
        'min_stock': integer('MIN_STOCK'),
        'price': {p: number(f'PRICE_PER_UNIT_{p}') for p in PRODUCTS},
        'dcode': {p: raw(f'DCODE_{p}') for p in PRODUCTS},
        'weekend_demand': {p: boolean(f'DCODE_{p}_WEEKEND') for p in PRODUCTS},
        'setup': {p: number(f'PROD_SETUP_COST_{p}') for p in PRODUCTS},
        'job_change_cost': number('PROD_JOB_CHANGE_COST'),
        'ext_rate': number('EXT_PROD_COST'),
        'regular_capacity': number('MAKESPAN_CAPA'),
        'labor_per_hour': number('LABOR_COST'),
        'fg_holding': number('INV_COST_UNIT'),
        'shortage_unit': number('BACK_COST_UNIT'),
        'material_holding': {m: number(f'{m}_STOCK_COST') for m in MATERIALS},
        'lead': lead,
        'unit_cost': unit_cost,
        'order_cost': order_cost,
    }
    for key in ('items_per_job', 'max_jobs', 'machines', 'max_stock'):
        if rules[key] <= 0:
            raise ValueError(f'양의 정수 설정이 필요합니다: {key}')
    return rules


def load_policy(path):
    """settings/policy.json — 사용자가 정한 운영 파라미터(모델 학습기간, IG, 할인 탄력도)."""
    policy = json.loads(Path(path).read_text(encoding='utf-8'))
    required = {
        'forecast': ('training_months', 'backtest_weeks'),
        'safety_stock': ('endgame_residual_ratio',),
        'scheduling': ('ig_destruction', 'ig_temperature', 'ig_time_rho_ms', 'seed'),
        'discount': ('elasticity', 'elasticity_source', 'rate_step'),
    }
    for section, keys in required.items():
        for key in keys:
            if key not in policy.get(section, {}):
                raise ValueError(f'policy.json에 {section}.{key} 항목이 없습니다')
    if not 0 <= policy['safety_stock']['endgame_residual_ratio'] <= 1:
        raise ValueError('endgame_residual_ratio는 0~1 범위여야 합니다')
    if not 0 < policy['discount']['rate_step'] <= 1:
        raise ValueError('rate_step은 0 초과 1 이하여야 합니다')
    return policy


def production_cost(product, makespan, rules):
    """게임 원장과 같은 분해: labor = 전체시간×단가, ext = 초과시간×단가×EXT_PROD_COST."""
    if makespan < 0 or not math.isfinite(makespan):
        raise ValueError(f'잘못된 Makespan: {makespan}')
    hours = math.floor(makespan / MAKESPAN_PER_HOUR)
    regular_hours = math.floor(rules['regular_capacity'] / MAKESPAN_PER_HOUR)
    labor = hours * rules['labor_per_hour']
    ext = max(0, hours - regular_hours) * rules['labor_per_hour'] * rules['ext_rate']
    return {'setup': rules['setup'][product], 'labor': labor, 'ext': ext,
            'total': rules['setup'][product] + labor + ext, 'hours': hours}
