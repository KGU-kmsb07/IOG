"""산출물 — outputs/<run_id>/ 에 지침 CSV·검증 CSV·result.json·manual_instructions.html을 원자적으로 기록.

HTML은 4.x 보고서의 탭 UI·JobID 복사 방식을 그대로 쓰고, 내용(이론-코드 포함)은 5.x 계산 결과와
실제 함수 소스에 연결한다. 보고서에 필요한 값이 없으면 빈칸으로 넘기지 않고 오류로 중단한다.
"""
import ast
import csv
import hashlib
import json
import math
import re
import shutil
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

import safety_stock as ssm
from discount import MODE_LABELS
from rules import MAKESPAN_PER_HOUR, MATERIALS, PRODUCTS, production_cost

ROOT = Path(__file__).resolve().parent
INSTRUCTION_FIELDS = ('status', 'date', 'kind', 'target', 'quantity', 'jobs', 'sequence',
                      'mode', 'arrival', 'discount', 'input_timing')
KOR_WEEKDAYS = '월화수목금토일'
MODE_KOR = {'normal': '일반', 'urgent': '긴급'}


def entry_quantity(order, pending):
    """게임은 같은 날 같은 자재·방식 발주를 다시 입력하면 덮어쓰므로, 그날 이미 입력된 수량을 더한 값을 입력한다."""
    return order['quantity'] + sum(o['quantity'] for o in pending if o['order_date'] == order['date']
                                   and o['material'] == order['material'] and o['mode'] == order['mode'])


def instruction_rows(result):
    input_end, first = result['meta']['input_end'], result['meta']['order_day']
    status = lambda d: 'input' if d <= input_end else 'projection'
    rows = []
    for (p, d), s in sorted(result['schedules'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        rows.append({'status': 'locked' if (p, d) in result['locked'] else status(d), 'date': d,
                     'kind': 'production', 'target': p,
                     'quantity': len(s['sequence']) * result['rules']['items_per_job'], 'jobs': len(s['sequence']),
                     'sequence': ','.join(map(str, s['sequence'])), 'mode': 'CUSTOM', 'arrival': '',
                     'discount': '', 'input_timing': 'plan'})
    for o in result['supply']['orders']:
        # 발주는 그날 하루분만 입력할 수 있다 — 첫 입력일 이후 발주는 그날 다시 실행해 확정
        rows.append({'status': 'input' if o['date'] == first else 'projection', 'date': o['date'], 'kind': 'order',
                     'target': o['material'], 'quantity': entry_quantity(o, result['state']['pending_orders']),
                     'jobs': '', 'sequence': '', 'mode': o['mode'],
                     'arrival': o['arrival'], 'discount': '', 'input_timing': 'order_day'})
    for (p, d), rate in sorted(result['discounts'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if rate > 0:
            rows.append({'status': status(d), 'date': d, 'kind': 'discount', 'target': p, 'quantity': '',
                         'jobs': '', 'sequence': '', 'mode': '', 'arrival': '', 'discount': rate,
                         'input_timing': 'today_for_next_day'})
    return sorted(rows, key=lambda r: (r['date'], r['kind'], r['target']))


def _plain(obj):
    if isinstance(obj, dict):
        return {('|'.join(map(str, k)) if isinstance(k, tuple) else str(k)): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return obj


def _write_csv(path, rows, fields):
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: _plain(r.get(k, '')) for k in fields})


def publish(output_root, run_id, result):
    final = Path(output_root) / run_id
    if final.exists():
        raise FileExistsError(f'이미 존재하는 실행 폴더: {final}')
    staging = Path(output_root) / f'.{run_id}.staging'
    staging.mkdir(parents=True)
    try:
        rows = instruction_rows(result)
        _write_csv(staging / 'manual_instructions.csv', rows, INSTRUCTION_FIELDS)
        _write_csv(staging / 'weekly_instructions.csv', [r for r in rows if r['status'] == 'input'],
                   INSTRUCTION_FIELDS)
        days = [r['date'] for r in result['daily']]
        _write_csv(staging / 'forecast.csv',
                   [{'date': d, **{p: result['forecast'][p]['demand'][d] for p in PRODUCTS}} for d in days],
                   ('date', *PRODUCTS))
        bt_fields = ('product', 'model', 'chosen', 'status', 'MAE', 'RMSE', 'MAPE', 'Bias', 'n',
                     'training_days', 'seconds', 'reason')
        _write_csv(staging / 'backtest.csv',
                   [{'product': p, 'chosen': m == result['forecast'][p]['model'], **r}
                    for p in PRODUCTS for m, r in result['forecast'][p]['backtest']['models'].items()], bt_fields)
        daily_fields = list(result['daily'][0])
        _write_csv(staging / 'scenario_daily.csv', result['daily'], daily_fields)
        flow_fields = ['date', *[f'{k}_close' for k in (*PRODUCTS, *MATERIALS)], *[f'{p}_lost' for p in PRODUCTS]]
        _write_csv(staging / 'inventory_flow.csv', result['daily'], flow_fields)
        _write_csv(staging / 'game_checks.csv', result['checks'],
                   ('check', 'date', 'target', 'expected', 'actual', 'delta', 'matched'))
        (staging / 'result.json').write_text(json.dumps(_plain(result), ensure_ascii=False, indent=2),
                                             encoding='utf-8')
        (staging / 'manual_instructions.html').write_text(render_html(result, rows), encoding='utf-8')
        staging.rename(final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final


# ── HTML 조각 ────────────────────────────────────────────────────────────────

def _kdate(v):
    w = KOR_WEEKDAYS[v.weekday()]
    if isinstance(v, datetime):
        return f'{v:%Y.%m.%d}({w}) {v:%H:%M}'
    return f'{v:%Y.%m.%d}({w})'


def _n(v, digits=0):
    return f'{v:,.{digits}f}'


def _table(headers, body):
    if not body:
        return '<p class="empty">항목 없음</p>'
    return ('<div class="scroll"><table><thead><tr>' + ''.join(f'<th>{escape(h)}</th>' for h in headers)
            + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table></div>')


def _row(cells, head=True):
    first, rest = cells[0], cells[1:]
    return ('<tr>' + (f'<th>{first}</th>' if head else f'<td>{first}</td>')
            + ''.join(f'<td>{c}</td>' for c in rest) + '</tr>')


def _detail(title, body, ident=''):
    attr = f' id="{escape(ident, quote=True)}"' if ident else ''
    return f'<details{attr}><summary>{escape(title)}</summary><div class="detail-body">{body}</div></details>'


def _pairs(items):
    return _table(['항목', '값'], [_row([escape(str(k)), escape(str(v))]) for k, v in items])


# ── 그래프: plotly (교수님 대시보드와 같은 라이브러리) ─────────────────────────────
PLOTLY = '<script defer src="https://cdn.jsdelivr.net/npm/plotly.js-dist-min@2.35.2/plotly.min.js"></script>'
SERIES_COLOR = {'P1': '#2a78d6', 'P2': '#eb6834', 'M1': '#2a78d6', 'M2': '#eb6834', 'M3': '#1baf7a'}  # 색약 검증 통과


def _chart(dates, series, *, title, unit='개', boundary=None, height=320):
    """dates: 날짜 목록. series: dict(label, color, values[날짜순, None=값 없음], style=solid|hatch|line|dash, slot=막대 칸).
    같은 slot의 막대는 같은 자리(위 = 재고, 아래 = 결품). 사양(JSON)만 담고, 보일 때 그린다(숨은 div는 폭이 0)."""
    if not dates or all(v is None for s in series for v in s['values']):
        return ''
    xs = [d.isoformat() for d in dates]
    traces = []
    for s in series:
        style = s.get('style', 'solid')
        if style in ('solid', 'hatch'):
            t = {'type': 'bar', 'x': xs, 'y': [v or None for v in s['values']], 'name': s['label'],
                 'offsetgroup': str(s.get('slot', 0)), 'customdata': [abs(v) if v else None for v in s['values']],
                 'hovertemplate': f'%{{customdata:,.0f}}{unit}', 'marker': {'color': s['color']}}
            if style == 'hatch':
                t['marker'] = {'color': 'white', 'line': {'color': s['color'], 'width': 1},
                               'pattern': {'shape': '/', 'fgcolor': s['color'], 'solidity': .5}}
        else:
            t = {'type': 'scatter', 'mode': 'lines', 'x': xs, 'y': s['values'], 'name': s['label'],
                 'line': {'color': s['color'], 'width': 2, 'dash': 'dash' if style == 'dash' else 'solid'},
                 'hovertemplate': f'%{{y:,.0f}}{unit}'}
        traces.append(t)
    layout = {'height': height, 'barmode': 'group', 'bargap': .25, 'hovermode': 'x unified',
              'margin': {'l': 64, 'r': 12, 't': 10, 'b': 36}, 'legend': {'orientation': 'h', 'x': 0, 'y': 1.02, 'yanchor': 'bottom'},
              'font': {'family': 'system-ui, sans-serif', 'color': '#203143', 'size': 12},
              'paper_bgcolor': 'white', 'plot_bgcolor': 'white',
              'xaxis': {'type': 'date', 'tickformat': '%m/%d', 'gridcolor': '#eef1f4', 'hoverformat': '%m/%d (%a)'},
              'yaxis': {'tickformat': ',.0f', 'gridcolor': '#e5eaf0', 'zerolinecolor': '#8b96a2', 'zerolinewidth': 1}}
    if boundary:
        bx = (datetime.combine(boundary, datetime.min.time()) - timedelta(hours=12)).isoformat()   # 전날과 경계일 사이
        layout['shapes'] = [{'type': 'line', 'x0': bx, 'x1': bx, 'yref': 'paper', 'y0': 0, 'y1': 1,
                             'line': {'color': '#53677b', 'width': 1, 'dash': 'dot'}}]
        layout['annotations'] = [{'x': bx, 'y': 1, 'yref': 'paper', 'text': ' 계획 →', 'showarrow': False, 'xanchor': 'left',
                                  'yanchor': 'top', 'font': {'size': 11, 'color': '#53677b'}}]
    spec = json.dumps({'data': traces, 'layout': layout}, ensure_ascii=False)
    return (f'<figure class="chart"><figcaption>{escape(title)}</figcaption>'
            f'<div class="plot" data-plot="{escape(spec, quote=True)}" role="img" aria-label="{escape(title, quote=True)}">'
            '<p class="empty">그래프를 그리려면 인터넷 연결이 필요합니다 (plotly).</p></div></figure>')


def _pair(charts):
    """제품별 그래프를 좌우(P1 | P2)로. 좁은 화면에서는 위아래."""
    return f'<div class="chart-pair">{"".join(charts)}</div>'


def _stock_chart(rows, title, boundary=None, combined=False):
    """교수님 대시보드 형식: 남은 재고는 위로, 결품은 아래로(빗금). 기본은 P1 | P2 좌우, combined면 한 장에 같이."""
    dates = [r['date'] for r in rows]
    if combined:
        series = []
        for i, p in enumerate(PRODUCTS):
            series += [{'label': f'{p} 남은 재고', 'color': SERIES_COLOR[p], 'slot': i, 'values': [r[f'{p}_close'] for r in rows]},
                       {'label': f'{p} 결품 (아래)', 'color': SERIES_COLOR[p], 'style': 'hatch', 'slot': i,
                        'values': [-r[f'{p}_lost'] for r in rows]}]
        return _chart(dates, series, title=title, boundary=boundary)
    return _pair(_chart(dates, [{'label': '남은 재고', 'color': SERIES_COLOR[p], 'values': [r[f'{p}_close'] for r in rows]},
                                {'label': '결품 (아래)', 'color': SERIES_COLOR[p], 'style': 'hatch',
                                 'values': [-r[f'{p}_lost'] for r in rows]}],
                        title=f'{p} · {title}', boundary=boundary) for p in PRODUCTS)


def _card(reason, concept, formula, code):
    parts = (('tag-reason', '1. 이론 선정 이유', reason), ('tag-concept', '2. 이론 설명', concept),
             ('tag-math', '3. 공식 설명 · 이번 실행 대입값', formula), ('tag-code', '4. 투입된 코드', code))
    return ('<div class="theory-card">' + ''.join(
        f'<div class="theory-section"><div class="theory-tag {cls}">{title}</div>'
        f'<div class="theory-content">{body}</div></div>' for cls, title, body in parts) + '</div>')


def _formula(lines):
    return '<pre class="formula-box">' + escape('\n'.join(lines)) + '</pre>'


def _function_source(rel, name):
    path = ROOT / rel
    raw = path.read_bytes()
    text = raw.decode('utf-8')
    node = next((n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if node is None:
        raise ValueError(f'보고서 근거 코드: {rel}에 {name}() 함수가 없습니다')
    lines = text.splitlines()[node.lineno - 1:node.end_lineno]
    return {'id': 'code-' + re.sub(r'[^a-z0-9]+', '-', f'{rel}-{name}'.lower()).strip('-'),
            'rel': rel, 'name': name, 'start': node.lineno, 'end': node.end_lineno,
            'sha256': hashlib.sha256(raw).hexdigest(),
            'excerpt': '\n'.join(f'{node.lineno + i:>4}  {line}' for i, line in enumerate(lines))}


def _code_links(refs, registry):
    out = []
    for rel, name in refs:
        if (rel, name) not in registry:
            registry[(rel, name)] = _function_source(rel, name)
        src = registry[(rel, name)]
        out.append(f'<a class="source-link" href="#{src["id"]}"><code>{escape(rel)} · {escape(name)}()</code>'
                   f' <span class="muted">{src["start"]}–{src["end"]}행</span></a>')
    return '<p>아래 이름을 누르면 이 보고서 생성 시점의 실제 함수 소스로 이동합니다.</p>' + ''.join(out)


def _demand_module(model):
    family = model.partition('+')[0].split('.')[0]
    path = f'demand/{family}.py'
    if not (ROOT / path).exists():
        raise ValueError(f'수요모델 {model}의 소스 파일이 없습니다: {path}')
    return path


# ── 엑셀형 표 ────────────────────────────────────────────────────────────────

def _xd(d):
    return ('d', escape(_kdate(d)))


def _xv(v, kind):
    """수량 칸: 0이면 회색 빈칸."""
    return (f'x-{kind}', _n(v)) if v else ('off', '')


def _xs(v, target=None):
    """재고 칸: 0이면 노랑 '-', 안전재고 미달이면 연노랑, 그 외 초록."""
    if v == 0:
        return ('x-stock zero', '-')
    return ('x-stock low' if target is not None and v < target else 'x-stock', _n(v))


def _xm(v, kind):
    """금액 칸: 손익은 음수면 빨강, 비용·매출은 0이면 회색."""
    if kind == 'pl':
        return ('x-pl neg' if v < 0 else 'x-pl', _n(v))
    return (f'x-{kind}', _n(v)) if v else ('off', '')


def _xrow(cells, groups, cls):
    starts, i = set(), 0
    for _, width in groups:
        starts.add(i)
        i += width
    if i != len(cells):
        raise ValueError(f'엑셀형 표: 칸 수 {len(cells)} ≠ 머리글 {i}')
    tds = []
    for k, (c, body) in enumerate(cells):
        classes = ' '.join(x for x in (c, 'sep' if k in starts and k else '') if x)
        tds.append(f'<td class="{classes}">{body}</td>')
    return f'<tr class="{cls}">' + ''.join(tds) + '</tr>'


def _xtable(groups, heads, body, cls):
    starts, i = set(), 0
    for _, width in groups:
        starts.add(i)
        i += width
    sep = ' class="sep"'
    top = ''.join(f'<th colspan="{w}"{sep if k else ""}>{escape(g)}</th>' for k, (g, w) in enumerate(groups))
    sub = ''.join(f'<th{sep if k in starts and k else ""}>{escape(h)}</th>' for k, h in enumerate(heads))
    return (f'<div class="scroll xl-wrap"><table class="xl {cls}"><thead><tr class="g">{top}</tr>'
            f'<tr class="h">{sub}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


# ── 이론-코드 ────────────────────────────────────────────────────────────────

def _theory(result, registry):
    rules, policy, meta = result['rules'], result['policy'], result['meta']
    ss, supply, daily = result['safety'], result['supply'], result['daily']
    state, ipj = result['state'], rules['items_per_job']
    horizon_end, input_end = meta['horizon_end'], meta['input_end']
    blocks = []

    # 1. 수요예측
    rows = []
    for p in PRODUCTS:
        f = result['forecast'][p]
        r = f['backtest']['models'][f['model']]
        rows.append(_row([p, escape(f['model']) + (' (추천)' if f['model'] == f['backtest']['recommended'] else ''),
                          f'{r["training_days"]}일', _n(r['MAE']), _n(r['RMSE']), f'{r["MAPE"]:.2f}%', _n(r['Bias']),
                          f'{len(f["backtest"]["origins"])}주 · {r["n"]}일']))
    months = policy['forecast']['training_months']
    reason = ('<p>게임의 수요는 삼성전자 종가(P1)와 비트코인 종가(P2) 그 자체입니다. 따라서 수요예측은 시세 예측 문제이고, '
              '한 모형을 고정하지 않고 후보 모형들을 <strong>같은 조건의 walk-forward 백테스트</strong>로 비교해 MAPE가 가장 작은 '
              '모형을 추천합니다. 최종 선택은 사용자가 합니다. 모형 코드는 4.x에서 그대로 승계했습니다.</p>')
    concept = (
        '<ul>'
        '<li><strong>게임일 정렬</strong>: P1의 게임일 d 수요 = KRX d일 종가(장 마감 시 확정), '
        'P2의 게임일 d 수요 = BTC UTC (d−1)일 종가(d일 09:00 KST 확정). 원장에 실현수요(판매+품절)가 있는 날은 원장 값을 씁니다.</li>'
        '<li><strong>백테스트 기준점</strong>: 주간 입력 마감인 <strong>토요일 23:59</strong>. 그 시각까지 확정된 관측만 학습에 쓰고 '
        '(Point-in-Time), 다음 일~토를 예측해 실제값과 비교합니다. P1 비거래일은 수요 0이라 오차 계산에서 제외합니다.</li>'
        '<li><strong>학습기간</strong>: 모델군별 달력 개월 × 30일 — '
        + ', '.join(f'{escape(k)} {v}개월' for k, v in months.items()) + '.</li>'
        '<li><strong>Technical Trend vs RSI</strong>: Trend는 SMA5/SMA20 비율로 추세를 연장(추세장), '
        'RSI는 14일 상대강도가 50에서 벗어난 만큼 반대로 되돌림(박스권). 둘 다 감쇠(0.9ᵏ)로 무한 외삽을 막습니다.</li>'
        '<li><strong>WMA3</strong>: 최근 3일 가중평균(3:2:1)을 다음 날 값으로 쓰고, 그 예측값을 다시 입력으로 굴려 '
        '이어갑니다(Recursive).</li>'
        '<li><strong>LightGBM · Chronos2 · TimesFM</strong>: 지연값 기반 부스팅 트리와 사전학습 시계열 파운데이션 모형. '
        '모델 ID의 <code>+fx</code> 같은 접미사는 외생변수 그룹(환율·나스닥·반도체·펀딩비·거래량·VIX·달력)으로, '
        '과거 구간은 각 시점에 공개돼 있던 값, 미래 구간은 기준시각 값을 그대로 유지합니다(미래 실현값 미사용).</li>'
        '</ul>')
    formula = _formula([
        'WMA3            : ŷ(t+1) = (3·y(t) + 2·y(t−1) + y(t−2)) / 6',
        'Technical Trend : drift = clip(ln(SMA5/SMA20) / 7.5, ±0.03)',
        'Technical RSI   : drift = −(RSI14 − 50)/50 · min(0.03, σ20)',
        '                  ŷ(t+h) = y(t) · exp(drift · Σ_{k<h} 0.9^k)',
        'MAE = Σ|ŷ−y|/n,  RMSE = √(Σ(ŷ−y)²/n),  MAPE = Σ|ŷ−y|/y /n ×100,  Bias = Σ(ŷ−y)/n',
    ]) + _table(['제품', '선택 모델', '학습기간', 'MAE', 'RMSE', 'MAPE', 'Bias', '백테스트'], rows)
    refs = [('forecast.py', 'predict'), ('forecast.py', 'backtest_origins'), ('forecast.py', 'backtest'),
            ('forecast.py', 'final_forecast'), ('load.py', 'load_market')]
    refs += [(_demand_module(result['forecast'][p]['model']), 'predict') for p in PRODUCTS]
    blocks.append(_detail('수요예측 · 후보 모형 walk-forward 백테스트 펼치기',
                          _card(reason, concept, formula, _code_links(list(dict.fromkeys(refs)), registry)),
                          'theory-forecast'))

    # 2. 안전재고
    cu, co, lead = rules['shortage_unit'], rules['fg_holding'], ss['lead_days']
    ratio = policy['safety_stock']['endgame_residual_ratio']
    fg_rows = [_row([p, _n(ss['sigma'][p]), f'{_n(ss["fg"][p])}개', f'{_n(ss["fg_targets"][p][horizon_end])}개',
                     escape(f'ceil({ss["z_star"]:.4f} × {ss["sigma"][p]:,.0f} × √{lead} / {ipj:,}) × {ipj:,}'
                            + (f' = {ss["fg_base"][p]:,} → 생산 배수 ×{ss["fg_multiplier"]:g}'
                               if ss.get('fg_multiplier', 1.0) != 1.0 else ''))])
              for p in PRODUCTS]
    separate = ssm.material_safety_stock(ss['sigma'], 1.0, rules)      # ρ=1 = 제품별로 따로 쌓은 경우
    mat_rows = []
    for m in MATERIALS:
        uses = ' + '.join(f'{rules["bom"][p][m]}·σ_{p}' for p in PRODUCTS if rules['bom'][p][m])
        saved = separate[m] - ss['material'][m]
        mat_rows.append(_row([m, escape(uses), f'{rules["lead"][m]["normal"]}일', f'{_n(separate[m])}개',
                              f'<strong>{_n(ss["material"][m])}개</strong>', f'{_n(saved)}개' if saved else '—']))
    reason = (f'<p>완제품이 모자라면 1개당 품절비 C<sub>u</sub>={_n(cu)}원, 남으면 하루 재고유지비 C<sub>o</sub>={_n(co)}원이 듭니다. '
              '이 비대칭을 직접 최적화하는 Newsvendor 임계비율로 서비스수준을 정하고, 두 제품이 함께 쓰는 M2는 '
              '리스크 풀링으로 안전재고를 줄입니다.</p>')
    concept = (
        '<ul>'
        r'<li><strong>임계비율</strong>: $CR = \frac{C_u}{C_u + C_o}$, $Z^* = \Phi^{-1}(CR)$.</li>'
        '<li><strong>σ</strong>: 선택한 수요모델의 백테스트 예측오차 RMSE — 가정이 아니라 실제로 틀린 크기입니다.</li>'
        f'<li><strong>L</strong>: 완제품을 다시 채우는 가장 빠른 경로인 M2 긴급 리드타임({lead}일).</li>'
        '<li><strong>Job 단위 올림</strong>: 생산이 1 Job 단위라 SS*도 1 Job 배수로 올립니다.</li>'
        f'<li><strong>종료일 축소</strong>: 잔존가치가 0이므로 종료일까지 남은 날이 L보다 짧아지면 목표재고를 선형으로 줄여 '
        f'종료일에는 SS*×{ratio}만 남깁니다(변동 수요 대비분).</li>'
        '<li><strong>생산 배수</strong>: 생산 탭 슬라이더에서 SS*×배수(×1~×3)로 미리 계산한 생산 계획을 비교합니다. '
        '배수는 생산에만 걸리고, 실행 계획·발주는 ×1입니다.</li>'
        '<li><strong>자재 SS*</strong>: 자재별 일반 리드타임 동안의 수요 오차(BOM 배수). M2는 P1·P2 예측오차의 '
        '같은 날 상관계수 ρ로 풀링합니다. 자재 목표재고는 종료일 전 일반 리드타임 안쪽에서 0까지 줄입니다.</li>'
        '</ul>')
    formula = _formula([
        f'CR = {_n(cu)} / ({_n(cu)} + {_n(co)}) = {ss["critical_ratio"]:.4f},  Z* = Φ⁻¹(CR) = {ss["z_star"]:.4f}',
        f'완제품 SS* = ceil(Z*·σ·√L / {ipj:,}) × {ipj:,},  L = {lead}일',
        f'목표재고(d) = ceil(SS*·[{ratio} + (1−{ratio})·min(1, 남은일수/L)] / {ipj:,}) × {ipj:,}',
        f'자재 SS* = ceil(Z*·σ_m·√L_m),  M2: σ = √((2σ_P1)² + (2σ_P2)² + 2ρ·(2σ_P1)(2σ_P2)),  ρ = {ss["rho"]:.3f}',
    ]) + _table(['제품', 'σ (백테스트 RMSE)', 'SS*', f'{horizon_end} 목표', '대입'], fg_rows) \
        + _table(['자재', 'BOM 구성', '일반 리드타임', '따로 관리 시 (ρ=1)', '이번 SS*', '풀링 절감'], mat_rows)
    refs = [('safety_stock.py', n) for n in ('critical_ratio', 'z_star', 'forecast_sigma', 'residual_correlation',
                                             'fg_safety_stock', 'fg_targets', 'material_safety_stock',
                                             'material_targets')]
    blocks.append(_detail('안전재고 · Newsvendor & M2 리스크 풀링 & 종료일 축소 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-safety'))

    # 3. 생산량 & 자재 수지
    caps = supply['caps']
    cap_text = ', '.join(f'{d} {p} ≤ {c} Jobs' for (p, d), c in sorted(caps.items(), key=lambda kv: kv[0][1])) or '없음'
    reason = ('<p>매일 마감 재고가 SS* 목표재고 이상이 되도록 <strong>필요한 만큼만</strong> 생산합니다. '
              '별도의 로트 규칙 없이 목표재고와 예측수요만으로 Jobs가 정해지므로 과잉 생산과 결품을 동시에 막습니다.</p>')
    concept = (
        '<ul>'
        '<li><strong>생산 가능일</strong>: 주말 수요가 없는 제품(P1)은 거래일에만, 주말 수요가 있는 제품(P2)은 매일 '
        '(설정 DCODE_*_WEEKEND).</li>'
        f'<li><strong>상한</strong>: 하루 제품당 MAX_JOBS={_n(rules["max_jobs"])} Jobs.</li>'
        '<li><strong>자재 도착 불가</strong>: 새 발주가 닿기 전 날짜에 자재를 제때 들일 수 없다고 판단하면 그날 Jobs 상한을 고정하고 '
        f'다시 계산합니다. 부족분은 다음 날들의 Jobs 공식이 자동으로 따라잡습니다. 이번 실행 상한: {escape(cap_text)} '
        f'(반복 {supply["rounds"]}회).</li>'
        '<li><strong>자재 수지표</strong>: GR(총소요=BOM×생산량), SR(기발주 입고), PR(신규 발주 입고), OH(마감 재고), '
        '안전재고, PO(그날 낼 신규 발주).</li>'
        '</ul>')
    mrp = ''
    for m in MATERIALS:
        body = []
        for r in daily:
            d = r['date']
            gr = sum(rules['bom'][p][m] * ipj * r[f'{p}_jobs'] for p in PRODUCTS)
            sr = sum(o['quantity'] for o in state['pending_orders'] if o['material'] == m and o['arrival'] == d)
            pr = sum(o['quantity'] for o in supply['orders'] if o['material'] == m and o['arrival'] == d)
            po = [o for o in supply['orders'] if o['material'] == m and o['date'] == d]
            target = ss['material_targets'][m][d]
            oh = r[f'{m}_close']
            badge = ' <span class="badge warn">안전재고 미달</span>' if oh < target else ''
            body.append(_row([escape(_kdate(d)), _n(gr), _n(sr), _n(pr), f'{_n(oh)}{badge}', _n(target),
                              '<strong>' + ', '.join(f'{_n(o["quantity"])} ({MODE_KOR[o["mode"]]})' for o in po)
                              + '</strong>' if po else '—']))
        mrp += _detail(f'{m} 자재 수지표 (기초 {_n(state["inventory"][m])}개)',
                       _table(['날짜', 'GR', 'SR(기발주)', 'PR(신규)', 'OH', '안전재고', 'PO'], body), f'mrp-{m}')
    formula = _formula([
        f'Jobs(d) = min({rules["max_jobs"]}, ceil(max(0, 수요(d) − 기초재고(d) + 목표재고(d)) / {ipj:,}))',
        'OH(d) = OH(d−1) + SR(d) + PR(d) − GR(d),   GR(d) = Σ_p BOM[p][m] · 1Job · Jobs_p(d)',
    ]) + mrp
    refs = [('safety_stock.py', 'production_allowed'), ('safety_stock.py', 'target_jobs'),
            ('safety_stock.py', 'production_plan'), ('ordering.py', 'plan_supply')]
    blocks.append(_detail('생산량 · SS* 목표재고 정책 & 자재 수지표 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-production'))

    # 4. 발주 DP
    order_rows = []
    for o in supply['orders']:
        cost = o['quantity'] * rules['unit_cost'][o['material']][o['mode']] + rules['order_cost'][o['material']][o['mode']]
        order_rows.append(_row([escape(_kdate(o['date'])), o['material'], MODE_KOR[o['mode']], _n(o['quantity']),
                                escape(_kdate(o['arrival'])), _n(cost)]))
    order_cost = ', '.join(f'{m} {_n(c)}원' for m, by in rules['order_cost'].items() for mode, c in by.items()
                           if mode == 'normal')
    reason = (f'<p>발주마다 고정비({escape(order_cost)})가 들고, 미리 사두면 자재 유지비가 듭니다. 여기에 리드타임, '
              '자재 안전재고 하한, M2의 일반/긴급 선택이 겹치므로, 규칙형(EOQ·L4L)이 아니라 <strong>계획 구간 전체의 최소비용을 '
              '정확히 구하는 동적계획법(Wagner–Whitin)</strong>으로 정합니다. 생산량이 정해지면 자재별 소요가 확정되므로 '
              'M1·M2·M3를 따로 풉니다.</p>')
    concept = (
        '<ul>'
        '<li><strong>핵심 성질</strong>: 발주비가 고정비 + 단가×수량이면, 최적 계획은 재고가 하한선에 닿는 날에만 새 물량이 '
        '도착합니다(Wagner &amp; Whitin 1958). 그래서 "이번 입고가 며칠분을 덮을지"만 고르면 되고, 34일 구간도 1초 안에 '
        '정확한 최적이 나옵니다.</li>'
        '<li><strong>목적</strong>: 구매비 + 발주고정비 + 자재 유지비 최소화. M2 일반/긴급은 도착일마다 그날 닿을 수 있는 '
        '방식 중 싼 쪽(일반이 닿는 날부터는 긴급을 쓸 이유가 없음).</li>'
        '<li><strong>자재 SS* 하한</strong>: 일반 발주가 도착할 수 있는 날(일반 리드타임)부터 적용. 그 전에는 실제 소요만 '
        '맞추며, 긴급 발주는 생산이 끊길 때만 선택됩니다(하한을 긴급 리드부터 걸면 긴급 발주가 강제됨).</li>'
        '<li><strong>입력 완료 생산일</strong>: 이번 주에 이미 입력된 생산은 입력값으로 고정합니다. 자재가 모자라면 '
        '게임처럼 날짜 순서대로 자재가 닿는 Job 수만 생산(부분 생산)되는 것으로 계산합니다.</li>'
        '<li><strong>구매비 시점</strong>: 게임 원장 대조 결과 입고일에 청구됩니다. 계획 구간 안에서는 금액이 같습니다.</li>'
        '<li><strong>생산 삭감</strong>은 새 발주가 닿기 전(리드타임 안쪽)에 자재가 모자랄 때만 생기며, 게임처럼 날짜 순서대로 '
        '자재가 닿는 Job만 생산합니다(M2 공용 부족은 두 제품에 똑같이 분할).</li>'
        '<li>종료 시 남는 자재는 이미 구매비로 목적함수에 들어가 있어 별도 패널티를 두지 않습니다.</li>'
        '</ul>')
    formula = _formula([
        '자재별  min  Σ (발주고정비 + 단가·q) + Σ 자재유지비·재고',
        's.t. 재고(t) = 재고(t−1) + 기발주입고(t) + 신규입고(t) − BOM·1Job·Jobs(t),   재고(t) ≥ 자재 SS*(t)',
        'DP:  F(j) = min_t [ F(t) + 발주비(t, t..j−1일 소요) + 유지비 ],   F(0) = 0   (t = 마지막 입고일)',
        f'이번 실행: 신규 발주 {len(supply["orders"])}건 · 반복 {supply["rounds"]}회',
    ]) + _table(['발주일', '자재', '방식', '수량', '입고일', '구매비+발주비(원)'], order_rows)
    refs = [('ordering.py', '_lot_sizing'), ('ordering.py', '_shortage_cuts'), ('ordering.py', 'optimize_orders'),
            ('ordering.py', 'plan_supply')]
    blocks.append(_detail('발주 · 동적계획법(Wagner–Whitin) 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-ordering'))

    # 5. 스케줄링 & 노무비
    cfg = policy['scheduling']
    regular = rules['regular_capacity'] // MAKESPAN_PER_HOUR
    sched_rows = []
    for (p, d), s in sorted(result['schedules'].items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if d > input_end:
            continue
        c = production_cost(p, s['makespan'], rules)
        st = s['stages']
        gain = (st['NEH'] - s['makespan']) / st['NEH'] * 100
        ig = s.get('ig')
        sched_rows.append(_row([escape(_kdate(d)), p, len(s['sequence']), _n(st['NEH']),
                                _n(st['IG']) if 'IG' in st else '—', f'{gain:.2f}%',
                                f'{ig["iterations"]:,}회' if ig else '—',
                                f'{_n(s["lower_bound"])} ({s["lower_bound"] // MAKESPAN_PER_HOUR}h)',
                                f'{c["hours"]}h (잔업 {max(0, c["hours"] - regular)}h)',
                                _n(c['labor'] + c['ext']), f'{s["seconds"]:.1f}s']))
    reason = ('<p>인건비는 Makespan으로 정해집니다(작업시간 = ⌊Makespan/100⌋). 같은 Jobs라도 순서에 따라 Makespan이 달라지므로, '
              '20대 기계 순열 플로우숍의 Makespan 최소화를 <strong>NEH → Iterated Greedy</strong> 2단계로 풉니다. '
              'IG는 더 좋은 해만 최선으로 기록하므로 결과는 NEH보다 나빠지지 않습니다.</p>')
    concept = (
        '<ul>'
        '<li><strong>NEH</strong> (Nawaz·Enscore·Ham 1983): 총 처리시간이 긴 Job부터 하나씩 꺼내 Makespan이 가장 작아지는 '
        '위치에 삽입. 삽입 평가는 Taillard(1990) 가속(앞/뒤 누적표)으로 위치 전체를 한 번에 계산합니다.</li>'
        f'<li><strong>Iterated Greedy</strong> (Ruiz &amp; Stützle 2007): d={cfg["ig_destruction"]}개 Job을 빼서 다시 최적 삽입 → '
        f'삽입 지역탐색 → 나빠진 해도 온도 T에 따라 확률적으로 수용. 인건비 시간이 마지막으로 줄어든 뒤 {cfg["ig_patience"]}회 더 줄지 않거나, 이론 하한(Taillard 1993)의 시간에 닿으면 종료. '
        '실행마다 같은 결과.</li>'
        '<li>입력 주간만 IG까지 돌리고, 그 뒤 날짜는 NEH 추정(참고용)입니다.</li>'
        '</ul>')
    formula = _formula([
        'C(i,j) = max(C(i−1,j), C(i,j−1)) + p(i,j),   Makespan = C(n, 20)',
        f'IG 온도 T = {cfg["ig_temperature"]} · Σp / (n·m·10),   종료: 인건비 무절감 {cfg["ig_patience"]}회,   수용확률 = exp(−Δ/T)',
        f'인건비 = H·{_n(rules["labor_per_hour"])} + max(0, H−{regular})·{_n(rules["labor_per_hour"])}·{rules["ext_rate"]},  '
        f'H = ⌊Makespan/{MAKESPAN_PER_HOUR}⌋',
    ]) + _table(['날짜', '제품', 'Jobs', 'NEH', 'IG', 'NEH 대비', 'IG 반복', '하한(시간)', '작업시간', '인건비(원)', '계산시간'],
                sched_rows)
    refs = [('scheduling.py', n) for n in ('_insertion_kernel', '_best_insertion', 'neh', '_insertion_local_search',
                                           'iterated_greedy', 'schedule')]
    refs.append(('rules.py', 'production_cost'))
    blocks.append(_detail('생산 순서 · NEH → Iterated Greedy & 인건비 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-scheduling'))

    # 6. 할인
    disc = policy['discount']
    rate_rows = [_row([escape(_kdate(d)), p, f'{r * 100:.2f}%', escape(_kdate(d - timedelta(days=1)))])
                 for (p, d), r in sorted(result['discounts'].items(), key=lambda kv: (kv[0][1], kv[0][0])) if r > 0]
    reason = ('<p>교수님 안내 PDF 예시처럼 할인은 항상 이득이 아닙니다(단가 하락 > 수요 증가일 수 있음). '
              '그래서 할인은 세 가지 모드 중 사용자가 고릅니다: 안 함 / 사용(날짜별 최적 할인율) / 엔드게임(종료일 재고 소진).</p>')
    concept = (
        '<ul>'
        f'<li><strong>수요 반응</strong>: 탄력도 e={disc["elasticity"]} ({escape(disc["elasticity_source"])}).</li>'
        '<li><strong>게임 할인 규칙 (원장 확인)</strong>: 할인 수요 = ⌊수요 × (1 + e·r)⌋, 할인가 = ⌊가격 × (1 − r)⌋ '
        '(5% 할인: 183,100개 → 192,255개, 250원 → 237원). 팀원이 할인한 날은 원장 할인가로 대조하고, 그날 판매량은 '
        '할인 전 수요로 되돌려 학습합니다.</li>'
        f'<li><strong>할인율 격자</strong>: 0~100%, {disc["rate_step"] * 100:.0f}% 간격 중 하루 하나를 고르는 MILP.</li>'
        '<li><strong>판매 규칙</strong>: 게임처럼 재고가 있으면 다 팝니다(품절은 재고가 0일 때만).</li>'
        '<li><strong>할인은 잉여만</strong>: 매일 재고 ≥ min(SS* 목표재고, 할인 없는 계획의 재고).</li>'
        '<li><strong>사용 모드</strong>: 내일~입력 주간 마지막 날, 마지막 날 재고는 단위 변동비(자재 일반단가+평균 인건비)로 평가.</li>'
        f'<li><strong>엔드게임 모드</strong>: 내일~종료일, 종료일 재고 ≤ SS*×{policy["safety_stock"]["endgame_residual_ratio"]}, '
        '잔존가치 0. 100% 할인으로도 안 되면 오류로 멈춥니다.</li>'
        '</ul>')
    formula = _formula([
        'D(r) = ⌊D · (1 + e·r)⌋',
        'max Σ 가격·(1−r)·판매 − 재고유지비·재고 − 품절비·(D(r) − 판매) + 잔여가치·마지막날 재고',
        f'이번 실행 모드: {MODE_LABELS[meta["discount_mode"]]}',
    ]) + (_table(['적용일', '제품', '할인율', '게임 입력일(전날)'], rate_rows) if rate_rows
          else '<p class="empty">할인이 0보다 큰 날이 없습니다.</p>')
    refs = [('discount.py', 'effective_demand'), ('discount.py', 'optimize')]
    blocks.append(_detail('할인 · 3가지 모드 MILP 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-discount'))

    # 7. 검증
    checks = result['checks']
    reason = ('<p>계획이 맞으려면 비용 계산이 게임과 같아야 합니다. 그래서 게임 원장의 모든 줄을 설정 파일 규칙만으로 다시 계산해 대조하고, '
              '한 건이라도 다르면 실행을 멈춥니다.</p>')
    concept = ('<ul><li>생산량·셋업비·인건비·잔업비·구매비·발주비·재고유지비·품절비를 날짜별로 재계산.</li>'
               '<li>자재가 모자라면 게임은 가능한 만큼만 생산하고, 생산량 0이면 비용도 0입니다(원장 확인).</li>'
               '<li>계획 시뮬레이터도 같은 규칙을 씁니다. 자재가 모자라면 게임처럼 자재가 닿는 Job만 생산하고(M2 공용 부족은 '
               '두 제품에 똑같이 분할), MAX_STOCK을 넘으면 계획 오류로 멈춥니다.</li></ul>')
    formula = f'<p><strong>원장 대조 {sum(c["matched"] for c in checks)}/{len(checks)}건 일치</strong> (상세는 원본 입력값 탭).</p>'
    refs = [('simulate.py', 'simulate'), ('simulate.py', 'reconcile_ledger')]
    blocks.append(_detail('검증 · 게임 원장 재계산 대조 펼치기',
                          _card(reason, concept, formula, _code_links(refs, registry)), 'theory-validation'))
    return ''.join(blocks)


# ── 보고서 ───────────────────────────────────────────────────────────────────

def render_html(result, rows):
    meta, rules, policy = result['meta'], result['rules'], result['policy']
    state, supply, ss = result['state'], result['supply'], result['safety']
    ipj = rules['items_per_job']
    as_of, input_end, endgame, horizon_end = meta['as_of'], meta['input_end'], meta['endgame'], meta['horizon_end']
    today = as_of.date()
    daily = {r['date']: r for r in result['daily']}
    days = list(daily)
    production_days = {p: set(v) for p, v in result['production_days'].items()}
    schedules, rates = result['schedules'], result['discounts']
    entered = {(r['product'], r['date']): r['jobs'] for r in state['planned_production']}
    locked = result['locked']
    counter = [0]

    def sequence(value, copyable):
        counter[0] += 1
        key = f'sequence-{counter[0]}'
        field = (f'<textarea id="{key}" aria-label="JobID 순서" readonly spellcheck="false" rows="4">'
                 f'{escape(value)}</textarea>')
        button = f'<button type="button" class="copy" data-copy="{key}">JobID 순서 복사</button>' if copyable else ''
        return _detail('JobID 순서 펼치기', field + button)

    def production_cell(p, d, copyable, sched=None):
        schedules_ = schedules if sched is None else sched
        note = ''
        if (p, d) in locked:   # 이미 입력돼 고칠 수 없는 날 — 생산될 수량과 Jobs만 (자재 부족 사유는 주의 목록)
            # 배수와 무관하게 같은 생산이라 실행 계획 값을 쓴다 (배수별 순서는 입력 주간만 계산돼 있음)
            ours = len(schedules[(p, d)]['sequence']) if (p, d) in schedules else 0
            return (f'<div class="production-amount"><strong class="value">{_n(ours * ipj)}</strong><span>개</span>'
                    f'<span class="badge">{ours} Jobs</span></div>')
        if (p, d) in entered:
            ours = len(schedules_[(p, d)]['sequence']) if (p, d) in schedules_ else 0
            if entered[(p, d)] != ours:
                note = f'<p class="warning">게임에 이미 입력된 계획 {entered[(p, d)]} Jobs → {ours} Jobs로 수정</p>'
        s = schedules_.get((p, d))
        if not s:
            empty = '신규 생산 없음' if d in production_days[p] else '생산 불가일 (비거래일)'
            return f'<span class="empty">{empty}</span>' + note
        jobs = len(s['sequence'])
        c = production_cost(p, s['makespan'], rules)
        stages = ' → '.join(f'{k} {v:,}' for k, v in s['stages'].items())
        return (f'<div class="production-amount"><strong class="value">{_n(jobs * ipj)}</strong><span>개</span>'
                f'<span class="badge">{jobs} Jobs</span></div>'
                f'<small>Makespan {_n(s["makespan"])} · {c["hours"]}시간 · {escape(stages)}</small>'
                + note + sequence(','.join(map(str, s['sequence'])), copyable))

    def production_table(day_list, sched=None):
        return _table(['생산일', *PRODUCTS], [
            f'<tr data-production-date="{d}"><th>{escape(_kdate(d))}</th>'
            + ''.join(f'<td>{production_cell(p, d, d <= input_end, sched)}</td>' for p in PRODUCTS) + '</tr>'
            for d in day_list])

    # ── 수요예측 탭
    bt_rows = []
    for p in PRODUCTS:
        f = result['forecast'][p]
        for m, r in f['backtest']['models'].items():
            name = escape(m) + (' <span class="badge">선택</span>' if m == f['model'] else '') \
                + (' <span class="badge">추천</span>' if m == f['backtest']['recommended'] else '') \
                + (' <span class="badge">기준선 · 어제 값 그대로</span>' if m == 'naive' else '')
            if r['status'] == 'ok':
                bt_rows.append(_row([p, name, f'{r["training_days"]}일', _n(r['MAE']), _n(r['RMSE']),
                                     f'{r["MAPE"]:.2f}%', _n(r['Bias'])]))
            else:
                bt_rows.append(_row([p, name, f'{r["training_days"]}일',
                                     f'<span class="missing">실패 · {escape(r["reason"][:120])}</span>', '', '', '']))
    fc_rows, totals = [], {p: 0 for p in PRODUCTS}
    for d in days:
        cells = []
        for p in PRODUCTS:
            v = result['forecast'][p]['demand'][d]
            totals[p] += v
            off = '' if rules['weekend_demand'][p] or d in production_days[p] else '<small>비거래일 · 수요 0</small>'
            cells.append(f'<td><strong class="value">{_n(v)}</strong>{off}</td>')
        fc_rows.append(f'<tr data-forecast-date="{d}"><th>{escape(_kdate(d))}</th>{"".join(cells)}</tr>')
    fc_rows.append('<tr class="forecast-total"><th>합계(개)</th>'
                   + ''.join(f'<td>{_n(totals[p])}</td>' for p in PRODUCTS) + '</tr>')
    origins = result['forecast'][PRODUCTS[0]]['backtest']['origins']
    plan_start = meta['plan_start']

    def demand_chart(p):
        act = {r['date']: r[f'{p}_sales'] + r[f'{p}_lost'] for r in result['actuals']}
        pred = result['forecast'][p]['demand']
        ds = sorted(d for d in {*act, *pred} if act.get(d) or pred.get(d))      # 수요 0(비거래일)은 빼서 선을 잇는다
        return _chart(ds, [{'label': f'{p} 실제 수요 (원장)', 'color': SERIES_COLOR[p], 'style': 'line',
                            'values': [act.get(d) or None for d in ds]},
                           {'label': f'{p} 예측 ({result["forecast"][p]["model"]})', 'color': SERIES_COLOR[p], 'style': 'dash',
                            'values': [pred.get(d) or None for d in ds]}],
                      title=f'{p} 수요 · 실제 → 예측', boundary=next((d for d in ds if d >= plan_start), None))

    forecast_html = (_pair(demand_chart(p) for p in PRODUCTS) +
        '<p class="hint">선택 모델 · ' + ' / '.join(f'{p}: {escape(result["forecast"][p]["model"])}' for p in PRODUCTS)
        + f' · 백테스트 기준점 토요일 23:59 {len(origins)}주 ({origins[0]} ~ {origins[-1]})</p>'
        + '<h3>수요예측 · 예상 수량</h3>'
        + _table(['날짜', 'P1 예측 수요(개)', 'P2 예측 수요(개)'], fc_rows)
        + _detail('후보 모델 백테스트 · MAPE 최소 모델 추천',
                  '<p class="hint">MAPE가 가장 작은 모델을 추천합니다. 실패한 모델은 선택지에서 빠집니다.</p>'
                  + _table(['제품', '모델', '학습기간', 'MAE', 'RMSE', 'MAPE', 'Bias'], bt_rows), 'candidate-backtest'))

    # ── 재고·발주 탭
    channels = [(m, mode) for m in MATERIALS for mode in rules['lead'][m]]
    heads = [f'{m} {MODE_KOR[mode]}({rules["lead"][m][mode]}일)' for m, mode in channels]

    def order_table(day_list):
        body = []
        for d in day_list:
            cells = []
            for m, mode in channels:
                hit = [o for o in supply['orders'] if o['date'] == d and o['material'] == m and o['mode'] == mode]
                cells.append('<td>' + (''.join(
                    f'<strong class="value">{_n(entry_quantity(o, state["pending_orders"]))}</strong>'
                    + (f'<small>기존 입력 {_n(entry_quantity(o, state["pending_orders"]) - o["quantity"])} 포함 · 덮어쓰기</small>'
                       if entry_quantity(o, state['pending_orders']) != o['quantity'] else '')
                    + f'<small>입고 {escape(_kdate(o["arrival"]))}</small>' for o in hit)
                                       or '<span class="empty">신규 발주 없음</span>') + '</td>')
            body.append(f'<tr data-order-date="{d}"><th>{escape(_kdate(d))}</th>{"".join(cells)}</tr>')
        return _table(['발주일 · 입력일', *heads], body)

    pending_rows = [_row([escape(_kdate(o['order_date'])), o['material'], MODE_KOR[o['mode']], _n(o['quantity']),
                          escape(_kdate(o['arrival']))]) for o in state['pending_orders']]
    ss_rows = [_row([k, f'{_n(ss["fg"][k])}개' if k in ss['fg'] else f'{_n(ss["material"][k])}개',
                     _n(daily[input_end][f'{k}_close']), _n(daily[horizon_end][f'{k}_close'])])
               for k in (*PRODUCTS, *MATERIALS)]
    material_chart = _chart(days, [{'label': f'{m} (자재 SS {_n(ss["material"][m])})', 'color': SERIES_COLOR[m], 'slot': i,
                                    'values': [daily[d][f'{m}_close'] for d in days]} for i, m in enumerate(MATERIALS)],
                            title='자재 마감 재고 예상 (계획)')
    order_html = (material_chart +
        '<h3>현재 재고 · 개</h3>' + _pairs([(k, _n(state['inventory'][k])) for k in (*PRODUCTS, *MATERIALS)])
        + '<h3>안전재고와 예상 재고 · 개</h3>'
        + _table(['품목', 'SS*', f'{input_end} 마감 예상', f'{horizon_end} 마감 예상'], ss_rows)
        + '<h3>신규 발주</h3><p class="hint">발주는 그날 하루분만 입력할 수 있습니다. 입고일은 수량 아래에 표시합니다. '
        '기확정 발주는 다시 입력하지 마세요.</p>' + order_table(sorted({meta['order_day'], *days}))
        + _detail('기확정 발주 · 재입력 금지', _table(['발주일', '자재', '방식', '수량', '입고 예정'], pending_rows),
                  'committed-orders'))

    # ── 생산 탭
    def multiplier_html():
        """배수별로 미리 계산한 계획을 슬라이더로 바꿔 본다. 입력 주간 생산량·JobID 순서가 그 배수 기준(생산만 바뀜)."""
        opts = result.get('multipliers') or []
        week = [d for d in days if d <= input_end]
        later = [d for d in days if d > input_end]
        if len(opts) <= 1:
            return (_stock_chart(result['daily'], '완제품 남은 재고 · 결품 (계획)', combined=True)
                    + f'<p class="hint">입력 주간(~{escape(_kdate(input_end))})은 NEH → IG 결과이니 JobID 순서를 복사해 '
                    'CUSTOM으로 입력하세요. 그 뒤는 NEH 추정입니다.</p>' + production_table(days))
        base = opts[0]['summary']['profit']
        panes, neg = [], ' class="neg"'
        for i, o in enumerate(opts):
            s = o['summary']
            kpis = [('P1 · P2 안전재고', f'{_n(o["ss"]["P1"])} · {_n(o["ss"]["P2"])}개', False),
                    (f'예상 손익 (×1 대비 {s["profit"] - base:+,.0f})', f'{_n(s["profit"])}원', s['profit'] < 0),
                    ('예상 결품', f'{_n(sum(s["lost_sales"].values()))}개', False),
                    ('재고유지비', f'{_n(s["fg_holding"])}원', False),
                    ('잔업 우려 (입력 주간)', f'+{_n(o["overtime_extra"])}원' if o['overtime_extra'] > 0 else '없음',
                     o['overtime_extra'] > 0)]
            panes.append(f'<div class="mult-pane" data-mult="{i}"{"" if i == 0 else " hidden"}>'
                         '<div class="kpis">' + ''.join(f'<div class="kpi"><span>{escape(t)}</span><b{neg if bad else ""}>'
                                                       f'{escape(v)}</b></div>' for t, v, bad in kpis) + '</div>'
                         + ('<p class="soft-note">×1이 아니면 종료일에 잉여 재고가 많이 남을 수 있습니다.</p>'
                            if o['multiplier'] != 1.0 else '')
                         + _stock_chart(o['daily'], f'×{o["multiplier"]:g} · 완제품 남은 재고 · 결품 (생산 순서는 NEH 추정)',
                                      combined=True)
                         + f'<h4>입력 주간 생산 · ×{o["multiplier"]:g} (NEH → IG, JobID 복사해 CUSTOM 입력)</h4>'
                         + production_table(week, o['week_schedules']) + '</div>')
        labels = ','.join(f'×{o["multiplier"]:g}' for o in opts)
        return ('<h3>생산 안전재고 배수</h3><p class="hint">슬라이더를 움직이면 그 배수로 미리 계산한 계획으로 바뀝니다 — 손익·결품·'
                '잔업 우려·그래프(종료일까지, NEH 추정)와 입력 주간 생산량·JobID 순서. 배수는 생산에만 걸리고, 재고·발주·재고 흐름·'
                '손익 탭과 CSV는 ×1 기준입니다.</p>'
                f'<div class="mult-bar"><input type="range" id="ss-mult" min="0" max="{len(opts) - 1}" step="1" value="0" '
                f'data-labels="{escape(labels, quote=True)}" aria-label="생산 안전재고 배수">'
                f'<output id="ss-mult-value">×1</output></div>' + ''.join(panes)
                + (_detail('입력 주간 이후 (×1 · NEH 추정 · 매 실행 다시 계산)', production_table(later), 'later-production')
                   if later else ''))

    production_html = multiplier_html()

    # ── 할인 탭
    mode = meta['discount_mode']

    def rate_cell(p, d):
        if not rules['weekend_demand'][p] and d not in production_days[p]:
            return '<span class="empty">수요 없음 (비거래일)</span>'
        if (p, d) in rates:
            r = rates[(p, d)]
            return f'<strong class="rate">{r * 100:.2f}%</strong><small>입력값 {r:.2f}</small>'
        return '<strong class="rate">0.00%</strong><small>' + (
            '할인 안 함 모드' if mode == 'none' else '할인 계산 구간 밖 · 입력 안 함') + '</small>'

    def discount_table(day_list):
        body = []
        for d in day_list:
            applied = d <= today
            first = '이미 적용 중 · 소급 변경 불가' if applied else escape(_kdate(d - timedelta(days=1)))
            mark = ' class="applied"' if applied else ''
            body.append(f'<tr data-discount-date="{d}"{mark}>'
                        f'<th>{first}</th><td>{escape(_kdate(d))}</td>'
                        + ''.join(f'<td>{rate_cell(p, d)}</td>' for p in PRODUCTS) + '</tr>')
        return _table(['게임 입력일', '할인 적용일', 'P1 입력값', 'P2 입력값'], body)

    discount_days = sorted({d for _, d in rates})
    discount_chart = _pair(_chart(discount_days, [{'label': '할인율', 'color': SERIES_COLOR[p], 'values':
                                                    [rates.get((p, d), 0) * 100 for d in discount_days]}],
                                  title=f'{p} · 날짜별 할인율 (%)', unit='%') for p in PRODUCTS) if rates else ''
    discount_html = (discount_chart +
        f'<p class="hint">할인 모드: <strong>{escape(MODE_LABELS[mode])}</strong> · 게임에는 다음 날 적용할 값을 전날 입력합니다 '
        '(0~1, 0.05 = 5%).</p>' + discount_table(days))

    # ── 재고 흐름 탭 (엑셀형: 원장 실적 + 계획)
    total = result['summary']
    fg_t, mat_t = ss['fg_targets'], ss['material_targets']
    flow_groups = [('', 2), ('생산량 (개)', len(PRODUCTS))] \
        + [(f'{p} ({rules["dcode"][p]}) 판매·재고', 5) for p in PRODUCTS] + [('자재 재고 (개)', len(MATERIALS))]
    flow_heads = ['날짜', '구분', *PRODUCTS, *(['수요', '판매량', '품절량', '재고', '안전재고'] * len(PRODUCTS)),
                  *MATERIALS]
    flow_body = []
    for r in result['actuals']:
        cells = [_xd(r['date']), ('d', '<span class="tag actual">실적</span>')]
        cells += [_xv(r[f'{p}_produced'], 'prod') for p in PRODUCTS]
        for p in PRODUCTS:
            cells += [_xv(r[f'{p}_sales'] + r[f'{p}_lost'], 'dem'), _xv(r[f'{p}_sales'], 'sale'),
                      _xv(r[f'{p}_lost'], 'lost'), _xs(r[f'{p}_close']), ('x-ss none', '—')]
        cells += [('off', '')] * len(MATERIALS)
        flow_body.append(_xrow(cells, flow_groups, 'actual'))
    for i, r in enumerate(result['daily']):
        d = r['date']
        cells = [_xd(d), ('d', '<span class="tag plan">입력</span>' if d <= input_end
                          else '<span class="tag proj">계획</span>')]
        cells += [_xv(r[f'{p}_jobs'] * ipj, 'prod') for p in PRODUCTS]
        for p in PRODUCTS:
            cells += [_xv(r[f'{p}_effective_demand'], 'dem'), _xv(r[f'{p}_sales'], 'sale'), _xv(r[f'{p}_lost'], 'lost'),
                      _xs(r[f'{p}_close'], fg_t[p][d]), ('x-ss', _n(fg_t[p][d]))]
        cells += [_xs(r[f'{m}_close'], mat_t[m][d]) for m in MATERIALS]
        flow_body.append(_xrow(cells, flow_groups, 'plan' + (' boundary' if i == 0 else '')))
    mat_groups = [('', 1)] + [(m, 4) for m in MATERIALS]
    mat_heads = ['날짜', *(['입고', '사용', '재고', '안전재고'] * len(MATERIALS))]
    mat_body = []
    for r in result['daily']:
        d = r['date']
        cells = [_xd(d)]
        for m in MATERIALS:
            use = sum(rules['bom'][p][m] * ipj * r[f'{p}_jobs'] for p in PRODUCTS)
            cells += [_xv(r[f'{m}_arrival'], 'arr'), _xv(use, 'prod'), _xs(r[f'{m}_close'], mat_t[m][d]),
                      ('x-ss', _n(mat_t[m][d]))]
        mat_body.append(_xrow(cells, mat_groups, 'plan'))
    legend = ('<p class="legend"><span class="x-prod">생산·사용</span><span class="x-sale">판매</span>'
              '<span class="x-lost">품절</span><span class="x-stock">재고</span><span class="x-ss">안전재고</span><span class="x-stock low">안전재고 미달</span>'
              '<span class="x-stock zero">재고 0</span><span class="x-arr">입고</span><span class="x-off">해당 없음</span></p>')
    flow_html = (_stock_chart([*[r for r in result['actuals'] if r['date'] < plan_start], *[daily[d] for d in days]],
                              '완제품 남은 재고 · 결품 — 원장 실적 + 계획', boundary=plan_start) +
        f'<p class="hint">원장 실적({result["actuals"][0]["date"]} ~ {meta["snapshot_day"]})에 이번 계획({meta["plan_start"]} ~ '
        f'{horizon_end})을 이어 붙였습니다. 실적 재고는 현재 재고에서 생산·판매를 거꾸로 되짚은 값입니다. '
        '계획 구간의 수요는 할인 반영 수요입니다. 안전재고 열은 그날 마감 재고가 지켜야 할 목표(SS*, 종료일 직전에는 축소값)이며, '
        '실적 구간은 당시 기록이 없어 —로 표시합니다.</p>' + legend
        + '<h3>완제품 생산 · 판매 · 재고</h3>' + _xtable(flow_groups, flow_heads, flow_body, 'flow')
        + '<h3>자재 입고 · 사용 · 재고 (계획)</h3>' + _xtable(mat_groups, mat_heads, mat_body, 'mat'))

    # ── 손익 탭
    start_profit = meta['net_profit_to_date']
    running = [start_profit + r['cumulative_profit'] for r in result['daily']]
    turn = next((r['date'] for r, v, prev in zip(result['daily'], running, [start_profit, *running]) if prev < 0 <= v),
                None)
    turn_text = ('이미 흑자' if start_profit >= 0 else _kdate(turn) if turn
                 else f'{_kdate(meta["horizon_end"])}까지 전환 없음')
    cards = [('현재 누적 순이익 (원장)', start_profit), ('계획 구간 예상 순이익', total['profit']),
             (f'{_kdate(meta["horizon_end"])} 예상 누적 순이익', start_profit + total['profit'])]
    card_html = '<div class="kpis">' + ''.join(
        f'<div class="kpi"><span>{escape(k)}</span><b class="{"neg" if v < 0 else ""}">{_n(v)}원</b></div>'
        for k, v in cards) + (f'<div class="kpi"><span>누적 흑자 전환 예상</span><b>{escape(turn_text)}</b></div>'
                              f'<div class="kpi"><span>예상 결품</span><b>{_n(sum(total["lost_sales"].values()))}개</b>'
                              '</div></div>')
    pnl_groups = [('', 2), ('수익', 1), ('생산비', 2), ('조달비', 2), ('재고·품절', 3), ('손익', 2)]
    pnl_heads = ['날짜', '구분', '매출', '셋업비', '인건비', '구매비', '발주비', '완제품 유지', '자재 유지', '품절비',
                 '일 손익', '누적 순이익']

    def money_cells(r):
        return [_xm(r['revenue'], 'sale'), _xm(r['setup'], 'cost'), _xm(r['labor'] + r['ext'], 'cost'),
                _xm(r['purchase'], 'cost'), _xm(r['ordering'], 'cost'), _xm(r['fg_holding'], 'cost'),
                _xm(r['material_holding'], 'cost'), _xm(r['stockout'], 'lost'), _xm(r['profit'], 'pl')]

    pnl_body, cum = [], 0.0
    for r in result['actual_pnl']:
        cum += r['profit']
        pnl_body.append(_xrow([_xd(r['date']), ('d', '<span class="tag actual">실적</span>'), *money_cells(r),
                               _xm(cum, 'pl')], pnl_groups, 'actual'))
    for i, (r, v) in enumerate(zip(result['daily'], running)):
        d = r['date']
        tag = '<span class="tag plan">입력</span>' if d <= input_end else '<span class="tag proj">계획</span>'
        if d == turn:
            tag += ' <span class="badge">흑자 전환</span>'
        pnl_body.append(_xrow([_xd(d), ('d', tag), *money_cells(r), _xm(v, 'pl')], pnl_groups,
                              'plan' + (' boundary' if i == 0 else '')))
    pnl_body.append(_xrow([('d', '합계'), ('d', '계획'), _xm(total['revenue'], 'sale'), _xm(total['setup'], 'cost'),
                           _xm(total['labor'] + total['ext'], 'cost'), _xm(total['purchase'], 'cost'),
                           _xm(total['ordering'], 'cost'), _xm(total['fg_holding'], 'cost'),
                           _xm(total['material_holding'], 'cost'), _xm(total['stockout'], 'lost'),
                           _xm(total['profit'], 'pl'), _xm(start_profit + total['profit'], 'pl')], pnl_groups, 'total'))
    costs = [('구매비', total['purchase']), ('인건비 (잔업 포함)', total['labor'] + total['ext']), ('셋업비', total['setup']),
             ('발주비', total['ordering']), ('자재 유지비', total['material_holding']),
             ('완제품 유지비', total['fg_holding']), ('품절비', total['stockout']), ('제품 전환비', total['job_change'])]
    share_rows = [_row([k, _n(v), f'{v / total["expense"] * 100:.1f}%' if total['expense'] else '—'])
                  for k, v in sorted(costs, key=lambda kv: -kv[1])]
    cum, pnl_days, actual_cum, plan_cum = 0.0, [], [], []
    for r in result['actual_pnl']:
        cum += r['profit']; pnl_days.append(r['date']); actual_cum.append(cum); plan_cum.append(None)
    plan_cum[-1] = cum                                                    # 실적 마지막 점에서 계획 선을 잇는다
    for d in days:
        cum += daily[d]['profit']; pnl_days.append(d); actual_cum.append(None); plan_cum.append(cum)
    pnl_chart = _chart(pnl_days, [{'label': '실적 누적 순이익', 'color': SERIES_COLOR['P1'], 'style': 'line', 'values': actual_cum},
                                  {'label': '계획 누적 순이익', 'color': SERIES_COLOR['P1'], 'style': 'dash', 'values': plan_cum}],
                       title='누적 순이익 — 원장 실적 + 계획', unit='원', boundary=plan_start)
    pnl_html = (pnl_chart + card_html + f'<p class="hint">원장 실적({result["actual_pnl"][0]["date"]} ~ {meta["snapshot_day"]})에 '
                f'이번 계획({meta["plan_start"]} ~ {horizon_end})을 이어 붙였습니다 · 단위: 원 · '
                '누적이 처음 0 이상이 되는 날을 흑자 전환으로 표시합니다.</p>'
                + _xtable(pnl_groups, pnl_heads, pnl_body, 'pnl')
                + '<h3>비용 구성</h3>' + _table(['비용 항목', '금액(원)', '총비용 대비'], share_rows))

    # ── 선택·이론 탭
    months = result['policy']['forecast']['training_months']
    selections = [_row(['학습기간', escape(', '.join(f'{k} {v}개월' for k, v in months.items()))])]
    selections += [_row([f'{p} 수요모델', escape(result['forecast'][p]['model'])
                         + (' (추천)' if result['forecast'][p]['model'] == result['forecast'][p]['backtest']['recommended']
                            else ' (사용자 지정)')
                         + f' · 7일 방향 [{escape(result["forecast"][p].get("outlook", {}).get(result["forecast"][p]["model"], ""))}]'])
                   for p in PRODUCTS]
    selections.append(_row(['생산 안전재고 배수', '실행 계획 ×1 · 배수별 계획은 생산 탭 슬라이더에서 비교']))
    selections.append(_row(['할인 모드', escape(MODE_LABELS[mode])]))
    strategy_html = (
        '<h3>사용자가 선택한 항목</h3><p class="hint">5.1.5에서 사용자가 고르는 것은 학습기간·수요모델·할인 모드뿐이고(생산 안전재고 배수는 생산 탭 슬라이더로 비교), '
        '나머지는 계산 결과입니다.</p>' + _table(['항목', '선택'], selections)
        + '<h3>주의</h3>' + ('<ul>' + ''.join(f'<li>{escape(w)}</li>' for w in result['warnings']) + '</ul>'
                            if result['warnings'] else '<p class="empty">없음</p>'))

    # ── 이론-코드 탭
    registry = {}
    theory = _theory(result, registry)
    code_html = ('<h3 id="calculation-code">근거 코드</h3><p class="hint">이 보고서를 만든 시점의 실제 소스입니다. '
                 'SHA-256은 파일 전체 기준입니다.</p>')
    for src in registry.values():
        code_html += _detail(f'{src["rel"]} · {src["name"]}()  ({src["start"]}–{src["end"]}행)',
                             f'<p class="muted">SHA-256 <code>{src["sha256"]}</code></p>'
                             f'<pre class="source-code">{escape(src["excerpt"])}</pre>', src['id'])
    theory_html = strategy_html + ('<h3>이론 + 이론 적용 결과</h3><p class="hint">각 단계는 선정 이유 · 이론 설명 · 공식과 이번 실행 대입값 · '
                   '투입된 코드 순서로 정리했습니다.</p>' + theory + code_html)

    # ── 원본 입력값 탭
    checks = result['checks']
    mc_rows = [_row([p, escape(c['symbol']), c['overlap_days'],
                     _n(c['mean_abs_diff'], 1) if c['overlap_days'] else '겹치는 날 없음',
                     _n(c['mean_diff'], 1) if c['overlap_days'] else '—'])
               for p, c in result['market_check'].items()]
    entered_rows = [_row([escape(_kdate(r['date'])), r['product'], r['jobs'], escape(r['algo'])])
                    for r in state['planned_production']]
    check_rows = [_row([escape(c['check']), escape(str(c['date'])), escape(c['target']), _n(c['expected']),
                        _n(c['actual']), _n(c['delta']), '일치' if c['matched'] else '<span class="missing">불일치</span>'])
                  for c in checks]
    input_html = (
        '<p class="hint">이 실행에서 읽어들인 값입니다.</p><h3>실행 설정</h3>' + _pairs([
            ('실행 ID', meta['run_id']), ('계산 기준시각', _kdate(as_of)), ('게임 sys_today', _kdate(meta['sys_today'])),
            ('원장 마지막 실적일', _kdate(meta['snapshot_day'])), ('계획 시작일', _kdate(meta['plan_start'])),
            ('입력 주간 마지막 날', _kdate(input_end)), ('계산 구간 마지막 날', _kdate(horizon_end)),
            ('게임 종료일', _kdate(endgame)),
            ('거래일 달력', meta['calendar']['source']), ('STATUS SHA-256', meta['status_sha256']),
            ('처리시간표 SHA-256', meta['tables_sha256'])])
        + '<h3>원본 재고 · 개</h3>' + _pairs([(k, _n(state['inventory'][k])) for k in (*PRODUCTS, *MATERIALS)])
        + _detail('게임에 이미 입력된 생산 계획', _table(['날짜', '제품', 'Jobs', '방식'], entered_rows))
        + _detail('시세 출처 대조 (yfinance vs 게임 원장 실현수요)',
                  '<p class="hint">원장에 실현수요가 있는 날은 원장 값을 씁니다. 차이 = yfinance − 원장.</p>'
                  + _table(['제품', '심볼', '겹치는 날', '평균 절대차', '평균 차'], mc_rows))
        + _detail(f'게임 원장 대조 {sum(c["matched"] for c in checks)}/{len(checks)}건 일치',
                  _table(['항목', '날짜', '대상', '원장', '규칙 계산', '차이', '결과'], check_rows), 'ledger-checks')
        + _detail('IOG Settings (교수님 설정 파일)',
                  f'<pre>{escape(json.dumps(_plain(rules), ensure_ascii=False, indent=2))}</pre>')
        + _detail('settings/policy.json', f'<pre>{escape(json.dumps(policy, ensure_ascii=False, indent=2))}</pre>'))

    panels = [('reference', '수요예측', forecast_html), ('order-schedule', '재고·발주', order_html),
              ('production-schedule', '생산', production_html), ('discount-schedule', '할인', discount_html),
              ('flow', '재고 흐름', flow_html), ('pnl', '손익', pnl_html), ('theory', '선택·이론', theory_html),
              ('user-inputs', '원본 입력값', input_html)]
    nav = []
    for i, (key, label, _) in enumerate(panels):
        if i == 4:
            nav.append('<span class="tab-divider" role="separator" aria-orientation="vertical"></span>')
        nav.append(f'<button type="button" role="tab" id="tab-{key}" aria-controls="{key}" '
                   f'aria-selected="{"true" if i == 0 else "false"}" tabindex="{0 if i == 0 else -1}">{label}</button>')
    body = ''.join(f'<section id="{key}" class="tab-panel" role="tabpanel" aria-labelledby="tab-{key}"'
                   f'{"" if i == 0 else " hidden"}><h2>{label}</h2>{html}</section>'
                   for i, (key, label, html) in enumerate(panels))
    warning = ''
    if result['warnings']:
        warning = '<div class="warning"><strong>확인 필요</strong><ul>' + ''.join(
            f'<li>{escape(w)}</li>' for w in result['warnings']) + '</ul></div>'
    header = (f'<header><span class="eyebrow">IOG 5.1.5</span><h1>입력값 + 참고자료</h1>'
              f'<p class="period">{escape(_kdate(today))} ~ {escape(_kdate(input_end))}'
              f'<span>(게임 종료: {escape(_kdate(endgame))})</span></p>'
              f'<p class="muted">{escape(meta["round_id"])} · {escape(meta["team"])} · 계산 기준시각 {escape(_kdate(as_of))}'
              f' · 원장 마지막 실적일 {escape(_kdate(meta["snapshot_day"]))}</p>'
              f'<p class="muted">계획 구간 예상 순이익 {_n(total["profit"])}원 · 예상 결품 '
              f'{_n(sum(total["lost_sales"].values()))}개 · 수량 단위: 개 · 할인 입력: 0~1 · 기확정 기록은 재입력하지 마세요.</p>'
              + warning + '</header>')
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>IOG 5.1.5 게임 입력 · {today}</title>' + KATEX + PLOTLY + f'<style>{CSS}</style></head><body><main>'
            + header + '<nav role="tablist" aria-label="게임 입력 보고서">' + ''.join(nav) + '</nav>' + body
            + '<footer><p>made by kgu-kmsb07 (IOG 5.1.5)</p></footer></main>'
            f'<div id="copy-status" role="status" aria-live="polite"></div><script>{SCRIPT}</script></body></html>')


# ── 4.x 보고서 스타일·스크립트 (그대로 승계) ─────────────────────────────────

KATEX = ('<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/katex.min.css">'
         '<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/katex.min.js"></script>'
         '<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/contrib/auto-render.min.js" '
         'onload="renderMathInElement(document.body,{delimiters:[{left:\'$$\',right:\'$$\',display:true},'
         '{left:\'$\',right:\'$\',display:false}]});"></script>')

CSS = '''*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#203143;font:15px/1.65 system-ui,sans-serif}main{max-width:1220px;width:100%;margin:0 auto;padding:24px 20px 24px}header{margin-bottom:20px}.eyebrow{font-size:13px;letter-spacing:.12em;color:#08766c;font-weight:700}h1{margin:3px 0 5px;font-size:30px;letter-spacing:-1px}.period{font-size:18px;font-weight:650;margin:0}.period span{font-size:13px;color:#667686;margin-left:18px;font-weight:400}.muted,.hint,small{color:#667686;font-size:13px}.muted{margin:6px 0}.warning{padding:12px 16px;background:#fff1d9;border-left:4px solid #d5a040;border-radius:5px;font-size:13px}.warning ul{margin:4px 0 0;padding-left:18px}nav{display:flex;gap:5px;border-bottom:1px solid #d5dde6;margin:20px 0 0;overflow-x:auto;position:sticky;top:0;z-index:10;background:#f3f5f8}.tab-divider{width:1px;height:20px;background:#cbd5e1;margin:auto 6px;align-self:center;flex-shrink:0}nav button{appearance:none;white-space:nowrap;background:transparent;border:0;border-bottom:3px solid transparent;padding:12px 20px;color:#627487;font:inherit;cursor:pointer}nav button[aria-selected="true"]{border-color:#08766c;color:#08766c;font-weight:700}.tab-panel{background:white;border:1px solid #dce3e9;border-top:0;border-radius:0 0 10px 10px;padding:22px;scroll-margin-top:58px}.tab-panel[hidden]{display:none}.tab-panel>*:last-child{margin-bottom:0}h2{margin:0 0 5px;font-size:20px}h3{font-size:16px;margin:24px 0 10px}h4{font-size:13px;margin:15px 0 5px}.hint{margin:0 0 20px;max-width:960px}.scroll{position:relative;overflow:auto;border:1px solid #e0e6ed;border-radius:7px;max-height:700px;margin-bottom:12px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;vertical-align:top;padding:13px 16px;border-bottom:1px solid #e5eaf0}thead th{background:#edf2f6;color:#53677b;font-size:12px;position:sticky;top:0;z-index:1;white-space:nowrap}tbody tr:last-child>th,tbody tr:last-child>td{border-bottom:0}tbody tr:nth-child(even){background:#fafbfd}tbody>tr>th{white-space:nowrap;font-size:13px;font-weight:600}tbody tr:hover{background:#f2f8f7}.value,.rate{font-variant-numeric:tabular-nums;color:#1e3446;font-size:17px;font-weight:650}.production-amount{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.production-amount>span{font-size:12px}.badge{display:inline-block;font-size:11px;background:#edf1f5;color:#53677b;padding:3px 8px;border-radius:4px;white-space:nowrap}.badge.warn{background:#ffe3e3;color:#b02a37}small{display:block}.empty{color:#8b96a2;font-size:12px;margin:0}.missing{font-size:12px;color:#a66318}.applied{opacity:.7}details{margin:14px 0;border:1px solid #dde5ec;border-radius:6px;background:white}summary{cursor:pointer;font-size:13px;font-weight:600;padding:10px 13px;color:#203143}summary:hover{background:#f7fafc}.detail-body{padding:4px 13px 14px}td details{margin:8px 0 0;border-style:dashed;background:#fbfcfd}td summary{padding:6px 10px;font-size:12px}textarea{display:block;width:100%;min-width:240px;border:1px solid #c7d3dd;border-radius:5px;background:#f5f8fa;padding:10px;resize:vertical;font:13px/1.6 ui-monospace,monospace;word-break:break-all}.copy{margin-top:8px;background:#08766c;color:white;border:0;border-radius:5px;padding:8px 14px;cursor:pointer;font-size:12px}#production-schedule table{min-width:680px}#production-schedule td{width:39%}#order-schedule table{min-width:790px}#discount-schedule table{min-width:780px}#discount-schedule .scroll{max-height:none}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 ui-monospace,monospace;margin:0;max-height:450px;overflow:auto}.formula-box{background:#f0f7f6;border-left:4px solid #08766c;padding:10px 14px;margin:8px 0 14px;border-radius:4px;color:#143d38;font-weight:600}.theory-card{background:#ffffff;border:1px solid #dce4eb;border-radius:8px;padding:18px 20px;margin-bottom:18px;box-shadow:0 1px 3px rgba(0,0,0,0.04)}.theory-section{margin-bottom:16px}.theory-section:last-child{margin-bottom:0}.theory-tag{display:inline-block;font-size:12px;font-weight:700;padding:3px 10px;border-radius:4px;margin-bottom:8px}.tag-reason{background:#e8f4f8;color:#0b6678;border-left:3px solid #0b6678}.tag-concept{background:#f0f8ed;color:#2e7d32;border-left:3px solid #2e7d32}.tag-math{background:#fdf6e7;color:#b26a00;border-left:3px solid #b26a00}.tag-code{background:#f3f0f9;color:#5e35b1;border-left:3px solid #5e35b1}.theory-content{font-size:13.5px;line-height:1.65;color:#2c3e50}.theory-content p{margin:4px 0 8px}.theory-content ul{margin:4px 0 8px;padding-left:20px}.theory-content li{margin-bottom:4px}.source-link{display:block;color:#08766c;font:12px/1.8 ui-monospace,monospace;overflow-wrap:anywhere;text-decoration:none}.source-link:hover code{text-decoration:underline}.source-code{background:#f5f8fa;border:1px solid #e0e6ed;padding:12px 14px;max-height:550px;white-space:pre;overflow:auto;font-size:12px}code{overflow-wrap:anywhere}footer{margin-top:20px;padding-top:12px;border-top:1px solid #d5dde6;color:#84909d;font-size:12px;text-align:center}footer p{margin:4px 0}#copy-status{position:fixed;right:20px;bottom:18px;background:#203143;color:white;padding:9px 15px;border-radius:6px;font-size:13px}#copy-status:empty{display:none}.legend{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 14px}.legend span{padding:3px 10px;border-radius:3px;font-size:12px;border:1px solid #e3e8ee}.xl-wrap{max-height:760px}.xl{font-size:13px;border-collapse:separate;border-spacing:0}.xl.flow{min-width:1500px}.xl.mat{min-width:1200px}.xl.pnl{min-width:1150px}.xl th,.xl td{padding:5px 10px;border-bottom:1px solid #e6eaef;border-right:1px solid #eef1f4;text-align:right;white-space:nowrap;vertical-align:middle}.xl thead th{background:#1f2b3d;color:#fff;text-align:center;font-size:12px;border-right:1px solid #33435a}.xl thead tr.g th{top:0;height:32px;font-size:13px;font-weight:700}.xl thead tr.h th{top:32px;background:#2c3c53;color:#dfe7f1}.xl tbody tr:nth-child(even){background:transparent}.xl tbody tr:hover td{filter:brightness(.96)}.xl td.d{text-align:left;font-weight:600;color:#203143;background:#fff;position:sticky;left:0;z-index:1}.xl .sep{border-left:3px solid #b9c4d1}.xl thead .sep{border-left:3px solid #55667f}.x-prod{color:#c00000;font-style:italic}.x-sale{color:#1f6fd1;font-style:italic}.x-dem{color:#203143}.x-lost{background:#ffd7da;color:#c00000;font-style:italic;font-weight:600}.off{background:#dfe2e6}.x-stock{background:#d5e8c8;font-weight:700;color:#1d2b1a}.x-stock.low{background:#fff2cc}.x-stock.zero{background:#ffe08a}.x-arr{color:#2e7d32;font-style:italic;font-weight:600}.x-ss{background:#e3ecf8;color:#1d3a66;font-weight:600}.x-ss.none{background:#eef1f4;color:#9aa5b1;font-weight:400;text-align:center}.x-cost{color:#53677b}.x-pl{font-weight:700;color:#1e3446}.x-pl.neg{color:#c00000}.xl tr.actual td{opacity:.92}.xl tr.boundary td{border-top:3px solid #08766c}.xl tr.total td{border-top:2px solid #1f2b3d;font-weight:700;background:#f2f5f8}.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:3px;font-weight:600}.tag.actual{background:#e9edf2;color:#53677b}.tag.plan{background:#08766c;color:#fff}.tag.proj{background:#d9efec;color:#08766c}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin:0 0 18px}.kpi{border:1px solid #dce3e9;border-radius:8px;padding:12px 14px;background:#fafbfd}.kpi span{display:block;font-size:12px;color:#667686}.kpi b{font-size:20px;font-variant-numeric:tabular-nums}.kpi b.neg{color:#c00000}.chart-pair{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:0 0 18px}.chart-pair .chart{margin:0;min-width:0}@media(max-width:900px){.chart-pair{grid-template-columns:1fr}}.chart{margin:0 0 18px;border:1px solid #e0e6ed;border-radius:7px;padding:12px 14px 6px}.chart figcaption{font-size:13px;font-weight:650}.plot{min-height:120px}.soft-note{color:#9aa5b1;font-size:12px;margin:-6px 0 12px}.mult-bar{display:flex;align-items:center;gap:14px;margin:0 0 14px}.mult-bar input{flex:1;max-width:520px;accent-color:#08766c}.mult-bar output{font-size:18px;font-weight:700;color:#08766c;min-width:150px}.mult-pane{animation:mult-in .25s ease}@keyframes mult-in{from{opacity:0;transform:translateX(14px)}to{opacity:1;transform:none}}@media(prefers-reduced-motion:reduce){.mult-pane{animation:none}}@media(max-width:680px){main{padding:16px 10px}h1{font-size:26px}.period{font-size:15px}.period span{display:block;margin:0}nav button{padding:10px 13px;font-size:13px}.tab-panel{padding:16px 10px}th,td{padding:11px 12px}}@media print{nav,button,#copy-status{display:none!important}.tab-panel[hidden]{display:block}.tab-panel{border:0;padding:12px 0}.scroll,pre{max-height:none;overflow:visible}thead th{position:static}}'''

SCRIPT = '''const tabs=[...document.querySelectorAll('[role="tab"]')];function activate(id,focus=false){const chosen=tabs.find(t=>t.getAttribute('aria-controls')===id);if(!chosen)return;for(const tab of tabs){const on=tab===chosen;tab.setAttribute('aria-selected',String(on));tab.tabIndex=on?0:-1;document.getElementById(tab.getAttribute('aria-controls')).hidden=!on}if(focus)chosen.focus();drawPlots()}for(const tab of tabs){tab.addEventListener('click',()=>{const id=tab.getAttribute('aria-controls');activate(id);history.replaceState(null,'','#'+id);window.scrollTo({top:0,behavior:'instant'})});tab.addEventListener('keydown',event=>{let i=tabs.indexOf(tab);if(event.key==='ArrowRight')i=(i+1)%tabs.length;else if(event.key==='ArrowLeft')i=(i-1+tabs.length)%tabs.length;else if(event.key==='Home')i=0;else if(event.key==='End')i=tabs.length-1;else return;event.preventDefault();activate(tabs[i].getAttribute('aria-controls'),true);window.scrollTo({top:0,behavior:'instant'})})}function revealHash(){const target=document.getElementById(location.hash.slice(1));if(!target)return;const panel=target.closest('.tab-panel');if(panel)activate(panel.id);if(target.tagName==='DETAILS'){target.open=true;target.scrollIntoView({block:'start'})}}revealHash();window.addEventListener('hashchange',revealHash);document.addEventListener('click',async event=>{const button=event.target.closest('button[data-copy]');if(!button||button.disabled)return;const field=document.getElementById(button.dataset.copy);let ok=false;try{if(navigator.clipboard){await navigator.clipboard.writeText(field.value);ok=true}}catch(error){}if(!ok){field.focus();field.select();field.setSelectionRange(0,field.value.length);try{ok=document.execCommand('copy')}catch(error){}}const status=document.getElementById('copy-status');status.textContent=ok?'생산 순서를 복사했습니다':'선택된 JobID 순서를 직접 복사하세요.';setTimeout(()=>status.textContent='',3500)});const mult=document.getElementById('ss-mult');if(mult){const panes=[...document.querySelectorAll('[data-mult]')],out=document.getElementById('ss-mult-value'),labels=mult.dataset.labels.split(',');mult.addEventListener('input',()=>{for(const pane of panes)pane.hidden=pane.dataset.mult!==mult.value;out.textContent=labels[mult.value];drawPlots()})}function drawPlots(){if(!window.Plotly)return;for(const el of document.querySelectorAll('[data-plot]:not([data-drawn])')){if(!el.offsetParent)continue;const spec=JSON.parse(el.dataset.plot);el.textContent='';Plotly.newPlot(el,spec.data,spec.layout,{displaylogo:false,responsive:true});el.dataset.drawn='1'}}window.addEventListener('load',drawPlots);'''
