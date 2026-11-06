"""One cost ledger and explicit, provenance-bearing game rule scenarios."""
import math
from pathlib import Path

PRODUCTS = ('P1', 'P2')
MATERIALS = ('M1', 'M2', 'M3')
BOM = {'P1': {'M1': 1, 'M2': 2, 'M3': 0}, 'P2': {'M1': 0, 'M2': 2, 'M3': 1}}
COST_KEYS = ('purchase', 'ordering', 'setup', 'labor', 'fg_holding', 'material_holding', 'shortage', 'terminal')


def load_rules(path, overrides=None):
    values = {}
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        fields = line.split('\t')
        if len(fields) >= 2:
            values[fields[0].strip()] = fields[1].strip()
    def number(key):
        v = float(values[key])
        if not math.isfinite(v) or v < 0:
            raise ValueError(f'잘못된 설정: {key}')
        return v

    def integer(key):
        value = number(key)
        if not value.is_integer():
            raise ValueError(f'정수 설정 필요: {key}')
        return int(value)
    # PDF defines product/material membership; settings supply consumption amounts.
    bom = {p: {m: number(m+'_QTY_PER_ITEM') if used else 0 for m, used in row.items()}
           for p, row in BOM.items()}
    if any(value != int(value) for row in bom.values() for value in row.values()):
        raise ValueError('BOM 소요량은 정수여야 합니다')
    bom = {p: {m: int(value) for m, value in row.items()} for p, row in bom.items()}
    rules = {
        'bom': bom, 'items_per_job': integer('NUM_ITEMS_PER_JOB'),
        'max_jobs': integer('MAX_JOBS'), 'machines': integer('NUM_MACHINES'),
        'max_stock': integer('MAX_STOCK'),
        'price': {p: number('PRICE_PER_UNIT_' + p) for p in PRODUCTS},
        'setup': {p: number('PROD_SETUP_COST_' + p) for p in PRODUCTS},
        'regular_capacity': number('MAKESPAN_CAPA'), 'labor_per_100': number('LABOR_COST'),
        # EXT_PROD_COST=1 is the extra regular wage; PDF total overtime wage is 2x.
        'overtime_multiplier': 1 + number('EXT_PROD_COST'),
        'joint_production_cost': number('PROD_JOB_CHANGE_COST'),
        'safety_service_level': float(values.get('SAFETY_SERVICE_LEVEL', '.95')),
        'fg_holding': number('INV_COST_UNIT'),
        'shortage_unit': number('BACK_COST_UNIT'),
        'material_holding': {m: number(m+'_STOCK_COST') for m in MATERIALS},
        'lead': {m: {'normal': integer(m+'_NORMAL_LEADTIME')} for m in MATERIALS},
        'unit_cost': {m: {'normal': number(m+'_NORMAL_COST')} for m in MATERIALS},
        'order_cost': {m: {'normal': number(m+'_ORDER_COST')} for m in MATERIALS},
        'receipt_before_production': True, 'production_before_sales': True,
        'purchase_timing': 'order', 'ordering_timing': 'order', 'end_inclusive': True,
        'salvage': {k: 0.0 for k in (*PRODUCTS, *MATERIALS)},
        'discount_rates': [0, .05, .10], 'discount_elasticities': [0, 1, 2],
        'rule_source': str(path), 'operating_mode': 'manual',
        'unresolved': ['p2_setup', 'overtime_semantics', 'shortage_cost', 'cost_event_timing',
                       'm2_urgent_fixed_cost', 'discount_response', 'terminal_settlement'],
        'resolution_evidence': {},
    }
    rules['lead']['M2']['urgent'] = integer('M2_URGENT_LEADTIME')
    rules['unit_cost']['M2']['urgent'] = number('M2_URGENT_COST')
    rules['order_cost']['M2']['urgent'] = number('M2_ORDER_COST')
    if overrides:
        unknown = set(overrides) - set(rules)
        if unknown:
            raise ValueError(f'알 수 없는 규칙: {sorted(unknown)}')
        for key, value in overrides.items():
            if key in ('unresolved', 'operating_mode', 'rule_source', 'bom'):
                raise ValueError(f'{key}는 직접 덮어쓸 수 없습니다')
            if isinstance(value, dict) and isinstance(rules[key], dict):
                for child, item in value.items():
                    if child not in rules[key] and key != 'resolution_evidence':
                        raise ValueError(f'알 수 없는 규칙: {key}.{child}')
                    if isinstance(item, dict) and isinstance(rules[key].get(child), dict):
                        rules[key][child].update(item)
                    else:
                        rules[key][child] = item
            else:
                rules[key] = value
    # A recorded source is required to resolve a conflict, not a boolean "trust me" flag.
    evidence = rules['resolution_evidence']
    if not isinstance(evidence, dict) or any(not isinstance(value, str) for value in evidence.values()):
        raise ValueError('resolution_evidence는 항목별 근거 문자열 객체여야 합니다')
    rules['unresolved'] = [x for x in rules['unresolved'] if not evidence.get(x, '').strip()]
    validate_rules(rules)
    return rules


def validate_rules(rules):
    def check(value, path):
        if isinstance(value, dict):
            for k, v in value.items(): check(v, path+'.'+k)
        elif isinstance(value, list):
            for v in value: check(v, path)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f'규칙은 유한 비음수: {path}')
    check(rules, 'rules')
    if not .5 < rules['safety_service_level'] < 1:
        raise ValueError('SAFETY_SERVICE_LEVEL은 0.5 초과 1 미만이어야 합니다')
    for key in ('items_per_job', 'max_jobs', 'machines', 'max_stock'):
        if not isinstance(rules[key], int) or isinstance(rules[key], bool) or rules[key] <= 0:
            raise ValueError(f'양의 정수 설정 필요: {key}')
    for key in ('purchase_timing', 'ordering_timing'):
        if rules[key] not in ('order', 'receipt'):
            raise ValueError(f'{key}: order/receipt만 지원')
    for m, modes in rules['lead'].items():
        for mode, lead in modes.items():
            if not isinstance(lead, int) or isinstance(lead, bool) or lead < 1:
                raise ValueError('리드타임은 1 이상의 달력일 정수')
            if mode not in rules['unit_cost'][m] or mode not in rules['order_cost'][m]:
                raise ValueError('모드별 단가/주문비 필요')
    if any(d > 1 for d in rules['discount_rates']):
        raise ValueError('할인율은 0 이상 1 이하')
    for key in ('receipt_before_production', 'production_before_sales', 'end_inclusive'):
        if not isinstance(rules[key], bool):
            raise ValueError(f'불리언 설정 필요: {key}')


def production_cost(product, cmax, rules, *, active=True):
    if cmax < 0 or not math.isfinite(cmax):
        raise ValueError('잘못된 Makespan')
    units = math.floor(cmax / 100)
    regular = math.floor(rules['regular_capacity'] / 100)
    labor = rules['labor_per_100'] * (min(units, regular) + rules['overtime_multiplier'] * max(0, units-regular))
    return {'setup': rules['setup'][product] if active else 0, 'labor': labor if active else 0}


def order_cost(order, rules):
    m, mode, qty = order['material'], order['mode'], order['quantity']
    return {'purchase': qty * rules['unit_cost'][m][mode], 'ordering': rules['order_cost'][m][mode] if qty else 0}


def summarize(ledger, opening_balance=0):
    totals = {k: sum(row.get(k, 0) for row in ledger) for k in ('revenue', *COST_KEYS)}
    totals['total_cost'] = sum(totals[k] for k in COST_KEYS)
    totals['profit'] = totals['revenue'] - totals['total_cost']
    totals['opening_balance'] = opening_balance
    totals['closing_balance'] = opening_balance + totals['profit']
    return {k: round(v, 8) for k, v in totals.items()}
