"""데이터 적재 — STATUS(게임 실측 원장) 파싱과 yfinance 시세 수집."""
import hashlib
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from discount import base_demand
from rules import PRODUCTS, MATERIALS
from settings.time import KST, parse_date

REQUIRED_SECTIONS = (
    'META', 'DEMAND_METRICS', 'MATERIAL_STOCK_SUMMARY', 'MATERIAL_ORDERS', 'MATERIAL_MOVEMENTS',
    'PRODUCTION_PERFORMANCE', 'PRODUCTION_PLANS', 'SALES_STOCK_SUMMARY', 'SALES_PROMOTIONS',
    'SALES_MOVEMENTS', 'LEDGER_SUMMARY', 'LEDGER_ENTRIES',
)
NULLS = ('NULL', 'None', '')

# 게임 DCODE → (yfinance 심볼, 종가 확정 방식). 고정 티커.
#   krx_close   : KRX 정규장 종가. 게임일 d 수요 = d일 종가, d일 장 마감 시각에 확정.
#   utc_day_end : 24시간 시장의 UTC 일봉. 게임일 d 수요 = UTC (d-1)일 종가, d일 09:00 KST 확정.
MARKETS = {'005930': ('005930.KS', 'krx_close'), 'BTC': ('BTC-USD', 'utc_day_end')}


# ── STATUS ───────────────────────────────────────────────────────────────────

def parse_status(raw):
    sections, current = {}, None
    for lineno, line in enumerate(raw.splitlines(), 1):
        text = line.strip()
        if not text:
            continue
        if re.fullmatch(r'\[[A-Z_]+\]', text):
            name = text[1:-1]
            if name in sections:
                raise ValueError(f'STATUS {lineno}행: 중복 섹션 [{name}]')
            current = sections[name] = {'values': {}, 'columns': [], 'rows': []}
        elif current is None:
            raise ValueError(f'STATUS {lineno}행: 섹션 밖 데이터')
        elif '|' in text:
            cells = [c.strip() for c in text.split('|')]
            if not current['columns']:
                current['columns'] = cells
            elif len(cells) != len(current['columns']):
                raise ValueError(f'STATUS {lineno}행: 열 수 불일치')
            else:
                current['rows'].append(dict(zip(current['columns'], cells)))
        elif '=' in text:
            key, value = (s.strip() for s in text.split('=', 1))
            current['values'][key] = value
        else:
            raise ValueError(f'STATUS {lineno}행: 형식을 알 수 없습니다: {text[:60]}')
    missing = [s for s in REQUIRED_SECTIONS if s not in sections]
    if missing:
        raise ValueError(f'STATUS 필수 섹션 누락: {missing}')
    return sections


def _int(value, what):
    if not re.fullmatch(r'-?\d+', value):
        raise ValueError(f'{what}: 정수가 아닙니다 ({value!r})')
    return int(value)


def parse_ledger(sections):
    rows = []
    for r in sections['LEDGER_ENTRIES']['rows']:
        rows.append({'date': parse_date(r['date']), 'revenue': _int(r['revenue'], 'revenue'),
                     'expense': _int(r['expense'], 'expense'), 'action': r['action'],
                     'description': r['description']})
    return rows


def _sales_and_stockout(ledger):
    """원장 SALES_P*, STOCKOUT_P* → {('SALES'|'STOCKOUT', 제품, 날짜): 수량}."""
    out = {}
    for row in ledger:
        m = re.fullmatch(r'(SALES|STOCKOUT)_(P\d)', row['action'])
        if m:
            qty = _int(row['description'].split()[0], f'{row["action"]} 수량')
            key = (m[1], m[2], row['date'])
            out[key] = out.get(key, 0) + qty
    return out


def discount_rates(ledger):
    """원장 SALES_P* 설명의 dc → {(제품, 날짜): 할인율}. 대시보드 할인 표에는 제품이 없어 원장 값을 쓴다."""
    rates = {}
    for row in ledger:
        m = re.fullmatch(r'SALES_(P\d)', row['action'])
        dc = re.search(r'dc (\d+(?:\.\d+)?)', row['description']) if m else None
        if dc and float(dc[1]):
            rates[(m[1], row['date'])] = float(dc[1])
    return rates


def realized_demand(ledger, elasticity):
    """게임일별 수요 = 판매량 + 품절량 (원장 SALES_P*, STOCKOUT_P*). 팀원이 할인한 날은 할인으로 늘어난 몫을 빼
    할인 전 수요로 되돌린다 — 수요예측 학습·백테스트의 실제값은 할인 전 수요여야 한다."""
    demand = {p: {} for p in PRODUCTS}
    for (_, p, d), qty in _sales_and_stockout(ledger).items():
        demand[p][d] = demand[p].get(d, 0) + qty
    for (p, d), rate in discount_rates(ledger).items():
        demand[p][d] = base_demand(demand[p][d], rate, elasticity)
    return demand


def actual_flow(state):
    """원장 실적일별 생산·판매·품절과 완제품 마감 재고.
    마감 재고는 현재 재고에서 거꾸로 되짚는다: 전날 마감 = 당일 마감 − 당일 생산 + 당일 판매."""
    moves = _sales_and_stockout(state['ledger'])
    produced = {}
    for r in state['produced']:
        produced[(r['product'], r['date'])] = produced.get((r['product'], r['date']), 0) + r['produced_qty']
    days = sorted({r['date'] for r in state['ledger']} | {d for _, d in produced})
    rows = {d: {'date': d} for d in days}
    for p in PRODUCTS:
        close = state['inventory'][p]
        for d in reversed(days):
            r = rows[d]
            r[f'{p}_produced'] = produced.get((p, d), 0)
            r[f'{p}_sales'] = moves.get(('SALES', p, d), 0)
            r[f'{p}_lost'] = moves.get(('STOCKOUT', p, d), 0)
            r[f'{p}_close'] = close
            close = close - r[f'{p}_produced'] + r[f'{p}_sales']
            if close < 0:
                raise ValueError(f'{p} {d} 전날 마감 재고가 음수({close})로 되짚어집니다. STATUS 생산·판매 기록을 확인하세요.')
    return [rows[d] for d in days]


def load_status(path, elasticity):
    raw_bytes = Path(path).read_bytes()
    raw = raw_bytes.decode('utf-8-sig')
    if not raw.strip():
        raise ValueError(f'STATUS 파일이 비어 있습니다: {path}')
    sections = parse_status(raw)
    meta = sections['META']['values']
    for key in ('round_id', 'team', 'sys_today'):
        if key not in meta:
            raise ValueError(f'STATUS [META]에 {key}가 없습니다')
    sys_today = parse_date(meta['sys_today'])
    ledger = parse_ledger(sections)
    if not ledger:
        raise ValueError('STATUS 원장(LEDGER_ENTRIES)이 비어 있습니다')
    snapshot_day = max(r['date'] for r in ledger)
    if snapshot_day not in (sys_today - timedelta(days=1), sys_today):
        raise ValueError(f'원장 마지막 날({snapshot_day})이 sys_today({sys_today}) 전날 또는 당일이 아닙니다. '
                         'STATUS를 새로 받아 주세요.')
    plan_start = snapshot_day + timedelta(days=1)

    inventory = {}
    for section, key, names in (('MATERIAL_STOCK_SUMMARY', 'material', MATERIALS),
                                ('SALES_STOCK_SUMMARY', 'product', PRODUCTS)):
        for r in sections[section]['rows']:
            if r[key] not in names or r[key] in inventory:
                raise ValueError(f'{section}: 알 수 없거나 중복된 항목 {r[key]}')
            inventory[r[key]] = _int(r['current'], f'{r[key]} 재고')
    if set(inventory) != {*PRODUCTS, *MATERIALS}:
        raise ValueError(f'STATUS 재고 항목 누락: {sorted({*PRODUCTS, *MATERIALS} - set(inventory))}')

    pending = []
    for r in sections['MATERIAL_ORDERS']['rows']:
        if r['delivered_date'] not in NULLS:
            continue
        arrival = parse_date(r['scheduled_arrival_date'])
        if arrival < plan_start:
            raise ValueError(f'미입고 발주의 예정일({arrival})이 지났습니다: {r["material"]} {r["qty"]}개. '
                             '확정 입고일을 확인하세요.')
        pending.append({'material': r['material'], 'mode': r['order_type'].lower(),
                        'order_date': parse_date(r['order_date']), 'arrival': arrival,
                        'quantity': _int(r['qty'], '발주 수량')})

    planned, produced = [], []
    for r in sections['PRODUCTION_PLANS']['rows']:
        row = {'date': parse_date(r['date']), 'product': r['product'], 'algo': r['algo'],
               'jobs': _int(r['planned_jobs'], 'planned_jobs'),
               'produced_qty': _int(r['produced_qty'], 'produced_qty'), 'makespan': _int(r['makespan'], 'makespan')}
        if r['status'] == 'Produced':
            produced.append(row)
        elif r['status'] == 'Planned' and row['date'] >= plan_start:
            planned.append(row)

    return {
        'meta': meta, 'sys_today': sys_today, 'snapshot_day': snapshot_day, 'plan_start': plan_start,
        'inventory': inventory, 'pending_orders': pending, 'planned_production': planned,
        'produced': produced, 'ledger': ledger, 'realized_demand': realized_demand(ledger, elasticity),
        'discount_rates': discount_rates(ledger),
        'promotion_rows': sections['SALES_PROMOTIONS']['rows'], 'sections': sections,
        'source': {'path': str(path), 'sha256': hashlib.sha256(raw_bytes).hexdigest()},
    }


# ── 시세 ─────────────────────────────────────────────────────────────────────

def _available_at(game_day, timing, calendar):
    if timing == 'krx_close':
        return calendar.close(game_day)
    return datetime.combine(game_day, datetime.min.time(), tzinfo=KST).replace(hour=9)


def load_market(rules, calendar, as_of, history_days, state):
    """yfinance 일봉 → 게임일 기준 관측치. 원장에 실현수요가 있는 날은 게임 값을 쓴다."""
    import yfinance as yf

    start = as_of.date() - timedelta(days=history_days + 2)
    end = as_of.date() + timedelta(days=1)
    observations, comparison = {}, {}
    for p in PRODUCTS:
        code = rules['dcode'][p]
        if code not in MARKETS:
            raise ValueError(f'DCODE_{p}={code}에 대한 yfinance 심볼이 load.py MARKETS에 없습니다')
        symbol, timing = MARKETS[code]
        hist = yf.Ticker(symbol).history(start=start.isoformat(), end=end.isoformat(),
                                         interval='1d', auto_adjust=False)
        if hist.empty:
            raise ConnectionError(f'yfinance에서 {symbol} 시세를 받지 못했습니다')
        rows, diffs = {}, []
        for stamp, close in hist['Close'].items():
            game_day = stamp.date() if timing == 'krx_close' else stamp.date() + timedelta(days=1)
            if game_day in state['realized_demand'][p]:   # 원장 실현수요가 정답 — 아래에서 원장 값을 쓴다
                if close is not None and math.isfinite(float(close)) and float(close) > 0:
                    diffs.append(math.floor(float(close)) - state['realized_demand'][p][game_day])   # 시세 대조용
                continue   # yfinance가 그날 빈 값을 줘도 무관
            if close is None or not math.isfinite(float(close)) or float(close) <= 0:
                raise ValueError(f'{symbol} {stamp.date()} 종가가 유효하지 않습니다: {close}')
            if timing == 'krx_close' and not calendar.is_session(game_day):
                raise ValueError(f'{symbol} {game_day}는 XKRX 거래일이 아닌데 시세가 있습니다')
            available = _available_at(game_day, timing, calendar)
            if available > as_of:
                continue
            rows[game_day] = {'date': game_day.isoformat(), 'value': float(math.floor(float(close))),
                              'available_at': available.isoformat(), 'source': f'yfinance:{symbol}'}

        for day, qty in state['realized_demand'][p].items():
            rows[day] = {'date': day.isoformat(), 'value': float(qty),
                         'available_at': _available_at(day, timing, calendar).isoformat(),
                         'source': 'game_ledger'}
        observations[p] = [rows[d] for d in sorted(rows)]
        comparison[p] = {'symbol': symbol, 'overlap_days': len(diffs),
                         'mean_abs_diff': (sum(abs(x) for x in diffs) / len(diffs)) if diffs else None,
                         'mean_diff': (sum(diffs) / len(diffs)) if diffs else None}
        if not observations[p]:
            raise ValueError(f'{p} 관측치가 없습니다')
    return observations, comparison
