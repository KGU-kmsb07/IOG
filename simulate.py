"""일별 시뮬레이터와 게임 원장 대조.

게임 원장에서 확인한 비용 시점:
  구매비(수량×단가 + 발주고정비)는 입고일, 재고유지비는 마감재고 기준, 품절비는 미충족 수요×BACK_COST_UNIT,
  생산비 = setup + labor(전체시간×단가) + ext(초과시간×단가×EXT_PROD_COST), 입고 당일 생산 투입·생산 당일 판매 가능.
"""
import math
import re

from discount import effective_demand
from rules import MATERIALS, PRODUCTS, production_cost


def simulate(days, opening, orders, production, demand, discounts, rules, elasticity):
    """orders: 기발주+신규 [{material, mode, quantity, arrival}], production: {(p, d): {'jobs', 'makespan'}},
    discounts: {(p, d): rate}. 자재가 모자라면 계획 오류로 중단한다."""
    ipj = rules['items_per_job']
    stock = dict(opening)
    rows, cumulative = [], 0.0
    for d in days:
        row = {'date': d, **{f'{m}_arrival': 0 for m in MATERIALS}}
        purchase = ordering = 0.0
        for o in orders:
            if o['arrival'] == d:
                stock[o['material']] += o['quantity']
                purchase += o['quantity'] * rules['unit_cost'][o['material']][o['mode']]
                ordering += rules['order_cost'][o['material']][o['mode']]
                row[f'{o["material"]}_arrival'] += o['quantity']
        setup = labor = ext = 0.0
        active = 0
        for p in PRODUCTS:
            plan = production.get((p, d))
            jobs = plan['jobs'] if plan else 0
            row[f'{p}_jobs'] = jobs
            row[f'{p}_makespan'] = plan['makespan'] if plan else 0
            if jobs:
                active += 1
                for m in MATERIALS:
                    need = rules['bom'][p][m] * ipj * jobs
                    if need > stock[m]:
                        raise RuntimeError(f'{d} {p} {jobs} Jobs: {m} 필요 {need:,} > 재고 {stock[m]:,}')
                    stock[m] -= need
                c = production_cost(p, plan['makespan'], rules)
                setup, labor, ext = setup + c['setup'], labor + c['labor'], ext + c['ext']
                stock[p] += jobs * ipj
        job_change = rules['job_change_cost'] if active == len(PRODUCTS) else 0.0
        revenue = stockout = 0.0
        for p in PRODUCTS:
            rate = discounts.get((p, d), 0.0)
            want = effective_demand(demand[p][d], rate, elasticity)
            sold = min(stock[p], want)
            stock[p] -= sold
            if stock[p] > rules['max_stock']:
                raise RuntimeError(f'{d} {p} 재고 {stock[p]:,}가 MAX_STOCK {rules["max_stock"]:,}를 넘습니다')
            revenue += sold * rules['price'][p] * (1 - rate)
            stockout += (want - sold) * rules['shortage_unit']
            row.update({f'{p}_demand': demand[p][d], f'{p}_discount': rate, f'{p}_effective_demand': want,
                        f'{p}_sales': sold, f'{p}_lost': want - sold, f'{p}_close': stock[p]})
        fg_holding = sum(stock[p] * rules['fg_holding'] for p in PRODUCTS)
        mat_holding = sum(stock[m] * rules['material_holding'][m] for m in MATERIALS)
        for m in MATERIALS:
            row[f'{m}_close'] = stock[m]
        expense = purchase + ordering + setup + labor + ext + job_change + fg_holding + mat_holding + stockout
        cumulative += revenue - expense
        row.update(revenue=revenue, purchase=purchase, ordering=ordering, setup=setup, labor=labor, ext=ext,
                   job_change=job_change, fg_holding=fg_holding, material_holding=mat_holding,
                   stockout=stockout, expense=expense, profit=revenue - expense, cumulative_profit=cumulative)
        rows.append(row)
    return rows


def summarize(rows):
    keys = ('revenue', 'purchase', 'ordering', 'setup', 'labor', 'ext', 'job_change',
            'fg_holding', 'material_holding', 'stockout', 'expense', 'profit')
    total = {k: sum(r[k] for r in rows) for k in keys}
    total['lost_sales'] = {p: sum(r[f'{p}_lost'] for r in rows) for p in PRODUCTS}
    return total


# ── 게임 원장 대조 ───────────────────────────────────────────────────────────

_NUM = r'(\d+(?:\.\d+)?)'
_PATTERNS = {
    'SALES': rf'(\d+) items \* \${_NUM}, dc {_NUM}',
    'INVENTORY': rf'(\d+) items \* \${_NUM}',
    'STOCKOUT': rf'(\d+) items \* \${_NUM}',
    'PURCHASE': rf'(\d+) items \* \${_NUM} \+ \${_NUM}',
    'PRODUCTION': r'(\d+) items \(labor: (\d+), ext: (\d+), setup: (\d+)\)',
    'JOB_CHANGE': r'(\d+) job change cost',
}


def _parse(kind, text):
    m = re.fullmatch(_PATTERNS[kind], text)
    if not m:
        raise ValueError(f'원장 설명 형식을 해석할 수 없습니다: {kind} {text!r}')
    return [float(x) for x in m.groups()]


def reconcile_ledger(state, rules):
    """원장 한 줄 한 줄을 설정 파일 규칙으로 다시 계산해 대조. 반환: 체크 행 목록."""
    checks = []

    def check(name, day, target, expected, actual):
        checks.append({'check': name, 'date': str(day), 'target': target, 'expected': expected,
                       'actual': actual, 'delta': actual - expected, 'matched': math.isclose(actual, expected)})

    produced = {(r['date'], r['product']): r for r in state['produced']}
    delivered = [r for r in state['sections']['MATERIAL_ORDERS']['rows'] if r['delivered_date'] not in ('NULL', 'None', '')]
    ipj = rules['items_per_job']
    for row in state['ledger']:
        a, d, text = row['action'], row['date'], row['description']
        if m := re.fullmatch(r'SALES_(P\d)', a):
            qty, price, dc = _parse('SALES', text)
            check('판매단가', d, m[1], rules['price'][m[1]], price)
            check('판매매출', d, m[1], qty * price * (1 - dc), row['revenue'])
        elif m := re.fullmatch(r'SALES_INVENTORY_(P\d)', a):
            qty, unit = _parse('INVENTORY', text)
            check('완제품 유지비', d, m[1], qty * rules['fg_holding'], row['expense'])
        elif m := re.fullmatch(r'MATERIAL_INVENTORY_(M\d)', a):
            qty, unit = _parse('INVENTORY', text)
            check('자재 유지비', d, m[1], qty * rules['material_holding'][m[1]], row['expense'])
        elif m := re.fullmatch(r'STOCKOUT_(P\d)', a):
            qty, unit = _parse('STOCKOUT', text)
            check('품절비', d, m[1], qty * rules['shortage_unit'], row['expense'])
        elif m := re.fullmatch(r'MATERIAL_PURCHASE_(M\d)_(NORMAL|URGENT)', a):
            mat, mode = m[1], m[2].lower()
            qty, unit, fixed = _parse('PURCHASE', text)
            check('구매비', d, f'{mat}/{mode}',
                  qty * rules['unit_cost'][mat][mode] + rules['order_cost'][mat][mode], row['expense'])
            hit = [o for o in delivered if o['material'] == mat and o['order_type'].lower() == mode
                   and int(o['qty']) == qty and o['delivered_date'] == str(d)]
            check('구매비 청구일=입고일', d, f'{mat}/{mode}', 1, len(hit))
        elif m := re.fullmatch(r'PRODUCTION_(P\d)', a):
            qty, labor, ext, setup = _parse('PRODUCTION', text)
            plan = produced.get((d, m[1]))
            if plan is None:
                raise ValueError(f'{d} {m[1]} 생산 원장에 대응하는 PRODUCTION_PLANS(Produced) 행이 없습니다')
            # 자재가 모자라면 게임은 계획의 일부만 생산한다(produced_qty). 생산 0개인 날은 비용 0.
            c = (production_cost(m[1], plan['makespan'], rules) if plan['produced_qty'] else
                 {'labor': 0, 'ext': 0, 'setup': 0, 'total': 0})
            check('생산량', d, m[1], plan['produced_qty'], qty)
            check('인건비(labor)', d, m[1], c['labor'], labor)
            check('잔업비(ext)', d, m[1], c['ext'], ext)
            check('작업준비비', d, m[1], c['setup'], setup)
            check('생산비 합계', d, m[1], c['total'], row['expense'])
        elif a == 'PRODUCTION_JOB_CHANGE':
            _parse('JOB_CHANGE', text)
            check('제품 전환비', d, 'P1+P2', rules['job_change_cost'], row['expense'])
        else:
            raise ValueError(f'알 수 없는 원장 항목: {a}')

    summary = state['sections']['LEDGER_SUMMARY']['values']
    revenue = sum(r['revenue'] for r in state['ledger'])
    expense = sum(r['expense'] for r in state['ledger'])
    check('누적 매출', state['snapshot_day'], 'ALL', revenue, float(summary['total_revenue']))
    check('누적 비용', state['snapshot_day'], 'ALL', expense, float(summary['total_expense']))
    check('누적 순이익', state['snapshot_day'], 'ALL', revenue - expense, float(summary['net_profit']))
    for section, key in (('MATERIAL_STOCK_SUMMARY', 'material'), ('SALES_STOCK_SUMMARY', 'product')):
        for r in state['sections'][section]['rows']:
            check('재고 수지(입고−출고)', state['snapshot_day'], r[key],
                  float(r['total_in']) - float(r['total_out']), float(r['current']))
    last = [r for r in state['ledger'] if r['date'] == state['snapshot_day']]
    for r in last:
        if m := re.fullmatch(r'(?:SALES|MATERIAL)_INVENTORY_(\w\d)', r['action']):
            qty = _parse('INVENTORY', r['description'])[0]
            check('마지막날 유지비 수량=현재고', state['snapshot_day'], m[1], float(state['inventory'][m[1]]), qty)
    return checks
