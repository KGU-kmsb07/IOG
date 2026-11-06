"""Standalone presentation of saved game instructions; no planning or profit calculation."""
import csv
import ast
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html import escape
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import webbrowser


STAGES = {'demand.P1':'P1 수요예측', 'demand.P2':'P2 수요예측',
          'inventory':'재고 확인', 'ordering':'자재발주',
          'production.P1':'P1 생산', 'production.P2':'P2 생산', 'discount':'할인', 'endgame':'Endgame'}
KINDS = {'production':'생산', 'order':'발주', 'discount':'할인',
         'committed_production':'기확정 생산', 'committed_order':'기확정 발주'}
LIMITS = {'p2_setup':'P2 셋업비는 현재 설정값 적용; 문서 예시와 차이 있음', 'overtime_semantics':'잔업비는 매뉴얼의 정규시간 2배 적용',
          'shortage_cost':'품절비는 설정 BACK_COST_UNIT 적용', 'cost_event_timing':'실제 장부 대조가 일치하면 입고일에 발주·구매비 반영',
          'm2_urgent_fixed_cost':'M2 긴급발주 고정비의 실측 확인', 'discount_response':'할인 수요반응은 가정',
          'terminal_settlement':'종료 시 잔여 자산 정산 규칙 미확인',
          'game_market_source_not_verified':'외부 참고 시세는 게임 실측 수요와 출처가 다름',
          'calendar_not_officially_verified':'과거 거래일 공지 시점까지 인증한 것은 아님',
          'selected_demand_training_gaps':'선택 모델의 과거 입력에 일부 공백 있음',
          'safety_ratio_meaning_unverified':'안전재고 비율의 게임상 의미 미확인',
          'status_snapshot_timing_unverified':'게임 상태의 정확한 관측 시각 미확인',
          'status_unverified:intraday_snapshot_time':'원본 게임 상태의 일중 관측 시각 미확인',
          'status_unverified:future_custom_sequences':'원본 미래 CUSTOM 순서는 미제공이며 선택한 새 생산 순서로 재계획됨',
          'status_unverified:pending_order_payment_status':'기존 미입고 발주의 비용 지급 상태 확인 필요'}
LIMITS['stale_status_review_only']='저장된 재고 기준일과 입력일이 다릅니다. 재고 갱신 여부를 확인하세요.'
LIMITS['stale_game_inventory']='현재 날짜의 게임 재고 파일로 갱신해야 합니다. 시세 조회 날짜는 오늘로 유지됩니다.'


def ordering_result_label(candidate):
    """Describe procurement evidence without changing selection or solver results."""
    if candidate.get('feasibility_status',candidate.get('status'))=='unavailable':
        return '평가할 수 없는 발주안 — 필요한 입력·실행환경과 원인을 확인하세요.'
    if not candidate.get('selectable'):
        return '실행할 수 없는 발주안 — 표시된 납기·자재 사유 확인'
    certificates=candidate.get('certificates',[])
    certified=candidate.get('optimal') or (bool(certificates) and all(c.get('solver_status')==0 for c in certificates))
    if certified and candidate.get('solver_executed'):
        basis='재계획한 생산계획' if candidate.get('repair') else '선택한 생산계획'
        return basis+' 기준 발주비용 최적해 확인'
    if candidate.get('solver_executed'):
        return 'Solver가 찾은 실행 가능한 발주안 — 최적성 확인 전'
    if candidate.get('repair'):
        return '생산·발주 재계획 대안 중 선택한 실행 가능안'
    return '리드타임·자재 제약을 만족한 발주안'


def number(value):
    if value is None or value == '': return '미제공'
    try:
        n = Decimal(str(value))
        if not n.is_finite(): return '미제공'
        text = format(n, ',f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    except InvalidOperation:
        return str(value)


def read_instructions(report, directory):
    ready = report.get('game_inputs_ready', report.get('live_ready', False))
    path = Path(directory)/('manual_instructions.csv' if ready else 'scenario_instructions.csv')
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return path, list(csv.DictReader(handle))


def today_summary(report, rows):
    """Use CSV input_timing, including next-day discounts, rather than replan dates."""
    today = report['context']['as_of'][:10]
    lines = [f'지금 IOG 게임에 입력할 결정값 · {today}']
    if not report.get('game_inputs_ready', report.get('live_ready', False)):
        reason=report.get('state_error')
        if report.get('snapshot_review'):
            reason='재고 기준일 '+str(report['snapshot_review']['state_date'])+' · 오늘 재고와의 차이를 확인해야 합니다.'
        elif not report.get('all_stages_selected'):
            reason='아직 선택하지 않은 전략이 있습니다.'
        elif not report.get('prove',{}).get('passed'):
            reason='생산·자재 제약 검증 결과를 확인해야 합니다.'
        return lines+['입력표 확인 사항: '+(reason or '계산 기준과 원본 입력을 참고자료 탭에서 확인하세요.')]
    immediate = sorted([r for r in rows if r['input_timing'] in ('today_decision','today_for_next_day')],
                       key=lambda r:({'order':0,'production':1,'discount':2}.get(r['kind'],3),r['date'],r['target']))
    if not immediate: lines.append('입력할 항목 없음')
    for r in immediate:
        if r['kind'] == 'production':
            lines += [f"{r['date']} {r['target']} 생산: {number(r['quantity'])}개 / {r['jobs']} Job / MANUAL·CUSTOM",
                      '  JobID 순서: '+r['sequence']]
        elif r['kind'] == 'order':
            mode = {'normal':'일반','urgent':'긴급'}.get(r['mode'],r['mode'])
            lines.append(f"{r['target']} {mode}발주: {number(r['quantity'])}개 / 입고 {r['arrival']}")
        elif r['kind'] == 'discount':
            percent = number(Decimal(r['discount'])*100)
            lines.append(f"{r['date']} 적용 {r['target']} 할인: {percent}% / 0~1 입력란 값 {r['discount']}")
    lines.append('기존 확정 생산·발주는 재입력하지 마세요. 미래 계획은 해당 날짜의 최신 상태로 재검토하세요.')
    return lines


def future_summary(report, rows):
    """Render the final CSV actions verbatim; never recalculate a plan or profit."""
    today=report['context']['as_of'][:10]
    lines=['향후 게임 종료일까지의 최종 입력 계획 — 해당 날짜에 최신 상태로 다시 검토하세요.']
    for row in sorted(rows,key=lambda r:(r['date'],{'order':0,'production':1,'discount':2}.get(r['kind'],3),r['target'])):
        if row['date']<=today or row['input_timing']!='future_plan' or row['kind'] not in ('production','order','discount'):
            continue
        if row['kind']=='production':
            lines.extend([f"{row['date']} {row['target']} 생산 {number(row['quantity'])}개 / {row['jobs']} Jobs",
                          '  JobID 순서: '+row['sequence']])
        elif row['kind']=='order':
            mode='긴급' if row['mode']=='urgent' else '일반'
            lines.append(f"{row['date']} {row['target']} {mode} 발주 {number(row['quantity'])}개 / 입고 {row['arrival']}")
        else:
            lines.append(f"{row['date']} 적용 {row['target']} 할인 {number(Decimal(row['discount'])*100)}% / 입력값 {row['discount']}")
    return lines


def generate_manual_report(report, directory, labeler=None):
    """Display saved instructions only. Terminal and planning code are independent."""
    directory=Path(directory)
    csv_path,rows=read_instructions(report,directory)
    context=report['context'];final=report['final'];sim=final['simulation']
    state=report.get('state') or {};rules=report.get('rules',{})
    ready=bool(report.get('game_inputs_ready',report.get('live_ready',False)))
    today=context['as_of'][:10];start=date.fromisoformat(today)
    through=start+timedelta(days=(6-start.weekday())%7+7)
    if context.get('endgame_date'):through=min(through,date.fromisoformat(context['endgame_date']))
    days=[str(start+timedelta(days=i)) for i in range(max(0,(through-start).days+1))]
    labeler=labeler or str
    indexed=list(enumerate(rows));shown=set();sequence_id=0

    def table(headers,body):
        if not body:return '<p class="empty">입력할 항목 없음</p>'
        return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+escape(h)+'</th>' for h in headers)+\
               '</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>'
    def detail(title,body,identifier=''):
        return '<details'+(' id="'+escape(identifier,quote=True)+'"' if identifier else '')+'><summary>'+escape(title)+'</summary><div class="detail-body">'+body+'</div></details>'
    def plain(value):
        return '<strong class="value" data-value="'+escape(str(value),quote=True)+'">'+escape(number(value))+'</strong>'
    def marked(index,row,body):
        shown.add(index)
        return '<div class="record" data-csv-row="'+str(index)+'" data-date="'+escape(row['date'],quote=True)+'" data-target="'+escape(row['target'],quote=True)+'" data-kind="'+escape(row['kind'],quote=True)+'" data-mode="'+escape(row.get('mode',''),quote=True)+'"><span class="sr-only">'+escape(row['date']+' '+row['target'])+'</span>'+body+'</div>'
    def sequence(value,copyable):
        nonlocal sequence_id
        if not value:return '<span class="missing">JobID 순서 미제공 — 임의 입력 금지</span>'
        sequence_id+=1;key='sequence-'+str(sequence_id)
        field='<textarea id="'+key+'" aria-label="JobID 순서" readonly spellcheck="false" rows="4">'+escape(value)+'</textarea>'
        button=('<button type="button" class="copy" data-copy="'+key+'" '+('' if ready else 'disabled')+'>순서 복사</button>') if copyable else ''
        return detail('JobID 순서 펼치기',field+button)
    def production_value(index,row):
        return marked(index,row,'<div class="production-amount">'+plain(row['quantity'])+'<span>개</span><span class="badge">'+escape(number(row['jobs']))+' Jobs</span></div>'+sequence(row['sequence'],True))
    def order_value(index,row):
        return marked(index,row,plain(row['quantity'])+'<small>입고 '+escape(row['arrival'] or '미제공')+'</small>')
    def rate_value(index,row):
        if row['discount']=='':return marked(index,row,'<span class="missing">미제공 — 임의 입력 금지</span>')
        return marked(index,row,'<strong class="rate" data-value="'+escape(row['discount'],quote=True)+'">'+escape(row['discount'])+'</strong><span class="percent">'+escape(number(Decimal(row['discount'])*100))+'%</span>')
    def panel(identifier,title,body,active=False):
        return '<section id="'+identifier+'" class="tab-panel" role="tabpanel" aria-labelledby="tab-'+identifier+'"'+('' if active else ' hidden')+'><h2>'+escape(title)+'</h2>'+body+'</section>'
    def pairs(values):
        return table(['항목','저장된 값'],['<tr><th>'+escape(str(k))+'</th><td>'+escape(str(v) if v is not None else '미제공')+'</td></tr>' for k,v in values])

    production=[]
    for day in days:
        cells=[]
        for p in ('P1','P2'):
            items=[production_value(i,r) for i,r in indexed if r['kind']=='production' and r['date']==day and r['target']==p]
            cells.append('<td>'+(''.join(items) or '<span class="empty">신규 생산 없음</span>')+'</td>')
        production.append('<tr data-production-date="'+day+'"><th>'+day+'</th>'+''.join(cells)+'</tr>')
    later_production=[(i,r) for i,r in indexed if r['kind']=='production' and r['date'] not in days]
    later_body=[]
    for i,r in sorted(later_production,key=lambda x:(x[1]['date'],x[1]['target'])):
        later_body.append('<tr><td>'+escape(r['date'])+'</td><td>'+escape(r['target'])+'</td><td>'+production_value(i,r)+'</td></tr>')
    production_html='<p class="hint">단위: 개 · 선택한 생산 순서를 적용하려면 게임에서 Job sequence를 선택하고 펼친 JobID 배열을 입력하세요. Job 수는 수량 확인용입니다. Job qty 입력은 게임의 SPT 순서로 실행됩니다.</p>'+\
        table(['생산일','P1','P2'],production)
    if later_body:production_html+=detail('이후 게임 종료일까지의 생산 계획',table(['생산일','제품','생산 수량 · JobID'],later_body))
    replaced=state.get('replaced_future_production',[])
    if any(r['date'] in days and not any(x['kind']=='production' and x['date']==r['date'] and x['target']==r['product'] for x in rows) for r in replaced):
        production_html+='<p class="warning">기존 변경 가능 예정 생산 중 최종 CSV에 새 생산이 없는 날짜가 있습니다. 기존 예정 계획의 조정 여부를 확인하세요. 누락 행을 취소 지시로 해석하지 마세요.</p>'

    order_body=[]
    channels=(('M1','normal'),('M2','normal'),('M2','urgent'),('M3','normal'))
    for day in days:
        cells=[]
        for material,mode in channels:
            values=[order_value(i,r) for i,r in indexed if r['kind']=='order' and r['date']==day and r['target']==material and r['mode']==mode]
            cells.append('<td>'+(''.join(values) or '<span class="empty">신규 발주 없음</span>')+'</td>')
        order_body.append('<tr data-order-date="'+day+'"><th>'+day+'</th>'+''.join(cells)+'</tr>')
    order_html='<p class="hint">각 날짜에 발주할 수량입니다. 단위: 개 · 입고일은 수량 아래 표시 · 기존 확정 발주는 다시 입력하지 마세요.</p>'+table(['발주일 · 입력일','M1 일반','M2 일반','M2 긴급','M3 일반'],order_body)

    searched={s['date'] for s in report.get('discount_search',{}).get('daily_searches',[]) if s.get('data_ready')}
    discount_body=[];later_discount_body=[]
    later_discount_days=sorted({r['date'] for r in rows if r['kind']=='discount' and r['date']>str(through)})
    for day in days+later_discount_days:
        cells=[]
        for p in ('P1','P2'):
            values=[rate_value(i,r) for i,r in indexed if r['kind']=='discount' and r['date']==day and r['target']==p]
            cells.append('<td>'+(''.join(values) or '<span class="missing">미제공 — 임의 입력 금지</span>')+'</td>')
        status=('이미 적용 중 · 소급 변경 금지' if day==today else '잠정 계획' if day in searched else '기존 계획값')
        basis=('CSV 계획값, 실측 확정 아님' if day==today else '사전 탐색·전체 손익 검증 후 선택한 계획' if day in searched else '해당 날짜 할인 탐색 미실행')
        input_day='이미 적용 중' if day==today else str(date.fromisoformat(day)-timedelta(days=1))
        body=discount_body if day in days else later_discount_body
        marker='data-discount-date' if day in days else 'data-discount-forecast-date'
        body.append('<tr '+marker+'="'+day+'"'+(' class="applied"' if day==today else '')+'><th>'+day+'</th><td>'+input_day+'</td>'+''.join(cells)+'<td><span class="badge" title="'+escape(basis,quote=True)+'">'+status+'</span></td></tr>')
    discount_html='<p class="hint">게임에는 다음 날 적용할 값만 입력합니다. <strong>입력일</strong>을 보고 P1/P2 숫자를 옮기세요. 0.05 = 5% · 미래 값은 매일 재검토하는 잠정 계획입니다.</p>'+table(['할인 적용일','게임 입력일','P1 입력값','P2 입력값','구분'],discount_body)
    if later_discount_body:
        discount_html+=detail('다음 주 일요일 이후 예측 종료일까지의 할인 계획',table(['할인 적용일','게임 입력일','P1 입력값','P2 입력값','구분'],later_discount_body))
    discount_html+='<p class="hint">예상 손익은 위 할인 일정 전체와 생산·발주·재고 비용을 반영한 최종 계획 기준입니다.</p>'

    inventory=state.get('inventory',{})
    input_html='<p class="hint">이 실행에서 읽어들인 값입니다. 현재 파일을 새로 읽거나 값을 재계산하지 않습니다.</p>'
    input_html+='<h3>실행 설정</h3>'+pairs([('예측·계획 기준시각',context.get('as_of')),('게임 기준일',context.get('game_date')),('주간 시작일',context.get('plan_start')),('주간 종료일',context.get('plan_end')),('게임 종료일',context.get('endgame_date')),('원본 상태 관측일',state.get('snapshot_date')),('운영 모드',report.get('operating_mode'))])
    input_html+='<h3>원본 재고 · 개</h3>'+pairs([(p,number(inventory.get(p))) for p in ('P1','P2','M1','M2','M3')])
    def stored_rows(title,items):
        if not items:return detail(title,'<p class="empty">저장된 항목 없음</p>')
        keys=list(dict.fromkeys(k for r in items for k in r))
        return detail(title,table(keys,['<tr>'+''.join('<td>'+escape(json.dumps(r.get(k),ensure_ascii=False) if isinstance(r.get(k),(list,dict)) else str(r.get(k,'')))+'</td>' for k in keys)+'</tr>' for r in items]))
    input_html+=stored_rows('원본 발주 내역',state.get('orders',[]))
    input_html+=stored_rows('원본 생산 내역 · 변경 가능한 예정 계획 포함',state.get('production',[])+replaced)
    rule_names={'bom':'제품별 BOM','lead':'입고 리드타임(일)','price':'판매단가','unit_cost':'자재 단가','order_cost':'발주비용','items_per_job':'Job당 생산 수량','max_jobs':'Job 상한','setup':'셋업비','fg_holding':'완제품 보유비','material_holding':'원자재 보유비','max_stock':'재고 상한','regular_capacity':'정규 생산능력','labor_per_100':'노무비 설정','overtime_multiplier':'잔업 배율'}
    rule_rows=['<tr><th>'+escape(rule_names.get(k,k))+'</th><td><pre>'+escape(json.dumps(v,ensure_ascii=False,indent=2))+'</pre></td></tr>' for k,v in rules.items()]
    input_html+=detail('읽어들인 규칙·설정 전체 · 사용자 수정 여부가 별도로 기록되지 않은 값 포함',table(['설정','값'],rule_rows))
    observed=state.get('observed_game',{}).get('sections')
    if observed:input_html+=detail('원본 게임 입력의 전체 섹션', '<pre>'+escape(json.dumps(observed,ensure_ascii=False,indent=2))+'</pre>')

    strategies=[]
    for stage in STAGES:
        if stage not in report.get('decisions',{}).get('selected',{}):continue
        value=report['decisions']['selected'][stage]
        strategies.append('<tr><th>'+escape(STAGES.get(stage,stage))+'</th><td>'+escape(labeler(value))+'</td></tr>')
    strategy_html='<h3>사용자가 선택한 전략</h3><p class="hint">재고·발주·생산·할인표는 후속 재계산을 반영한 최종 결과입니다.</p>'+table(['단계','선택한 전략'],strategies)
    selected_order=report.get('decisions',{}).get('selected',{}).get('ordering')
    order_candidate=next((c for c in report.get('comparisons',{}).get('ordering',[]) if c['id']==selected_order),None)
    if order_candidate:
        strategy_html+='<p class="hint">발주 계산 결과: '+escape(ordering_result_label(order_candidate))+'. 발주 최적화는 선택한 생산계획에 필요한 자재를 조달하는 비용을 비교합니다.</p>'
    selected_inventory=report.get('decisions',{}).get('selected',{}).get('inventory')
    inventory_candidate=next((c for c in report.get('comparisons',{}).get('inventory',[]) if c['id']==selected_inventory),None)
    if inventory_candidate:
        goal_rows=[]
        # Endgame may change the selected plan; prefer its final inventory trajectory.
        final_endgame=report.get('decisions',{}).get('selected',{}).get('endgame')
        last_candidate=next((c for c in report.get('comparisons',{}).get('endgame',[]) if c['id']==final_endgame),{})
        assessment=last_candidate.get('safety_assessment', inventory_candidate.get('safety_assessment',{}))
        for material,goal in assessment.get('materials',{}).items():
            goal_rows.append('<tr>'+''.join('<td>'+escape(str(value))+'</td>' for value in (
                material,number(goal['target']),goal['shortfall_days'],number(goal['max_shortfall']),
                goal['sustained_recovery_date'] or '기간 내 미회복',number(goal['closing_shortfall'])))+'</tr>')
        if goal_rows:
            strategy_html+='<h3>안전재고 목표와 최종 계획</h3><p class="hint">목표 미달은 운영 위험으로 표시합니다. 실제 자재 부족으로 실행할 수 없는 생산과 구분하며, 미달에 임의 비용을 추가하지 않습니다.</p>'+table(['자재','목표 · 개','미달 일수','최대 부족 · 개','지속 회복일','종료 부족 · 개'],goal_rows)
    history=report.get('decisions',{}).get('history',[])
    strategy_html+=stored_rows('선택·변경 이력',history)

    # Capture source as text only. Never import or execute planning modules here.
    project=Path(__file__).resolve().parents[1]
    captured=datetime.now(timezone(timedelta(hours=9))).isoformat()
    sources={}
    def source_path(stage,identifier):
        if stage.startswith('demand.'):
            base=identifier.split('+',1)[0]
            module='wma3' if base in ('naive','sma3','wma3.fixed','wma3.recursive') else 'technical' if base in ('technical.trend','technical.rsi') else base if base in ('lightgbm','chronos2','timesfm') else None
            if module is None:return []
            paths=['model/demand/'+module+'.py','prove/benchmark.py']
            if '+' in identifier:paths.append('model/demand/exogenous.py')
            return paths
        if stage.startswith('production.'):
            seq=identifier.split(':')[-1]
            module={'fcfs':'dispatching','lpt':'dispatching','spt.machine1':'spt','spt.total':'spt','neh':'neh','local_search':'local_search','annealing':'metaheuristics','ga':'metaheuristics','ils':'metaheuristics'}.get(seq)
            paths=['model/production/lot_sizing.py','model/production/makespan.py']
            if module:paths.append('model/production/'+module+'.py')
            if seq in ('local_search','annealing','ga','ils'):paths.append('model/production/neh.py')
            return paths
        if stage=='inventory':return ['model/inventory/mrp.py','model/inventory/'+('dynamic_lot' if identifier.startswith('ww.') else 'eoq_rop' if identifier.startswith('eoq.') else 'mrp')+'.py','model/inventory/safety_stock.py']
        if stage=='ordering':return ['model/ordering/'+('ordering_optimization' if identifier=='milp' else 'normal_emergency')+'.py']+(['model/production/lot_sizing.py'] if identifier=='supply_replan' else [])
        if stage=='discount':return ['model/discount/discount_optimization.py','model/discount/demend_response.py']
        if stage=='endgame':return ['model/endgame/endgame_optimization.py']
        return []
    def capture(path):
        if path in sources:return sources[path]
        file=project/path
        try:
            data=file.read_bytes();digest=hashlib.sha256(data).hexdigest();text=data.decode('utf-8')
        except (OSError,UnicodeError) as exc:
            sources[path]={'id':'','body':'<p class="missing">소스 읽기 불가: '+escape(str(exc))+'</p>'};return sources[path]
        key='code-'+str(len(sources)+1)
        recorded=report.get('source_code_hashes',{}).get(path)
        evidence=('실행 기록 해시와 일치' if recorded==digest else '실행 기록 해시와 불일치' if recorded else '실행 당시 코드 해시 미기록 · 동일성 미검증')
        lines=''.join('<span class="code-line"><span class="line-number">'+str(i)+'</span>'+escape(line)+'</span>' for i,line in enumerate(text.splitlines(),1))
        body='<p class="muted">'+escape(evidence)+'<br>현재 소스 SHA-256: <code>'+digest+'</code></p><pre class="source-code"><code>'+lines+'</code></pre>'
        sources[path]={'id':key,'body':detail(path,body,key),'text':text}
        return sources[path]
    code_html='<p class="hint">선택한 전략과 공통 계산 경로의 <strong>현재 소스</strong>를 읽어 이 HTML 안에 보관했습니다. 생성 시각 '+escape(captured)+'. 과거 실행 시 소스 해시가 기록되지 않은 파일은 당시 실행 코드와 동일하다고 인증할 수 없습니다. 코드 조회만 수행하며 계산은 다시 실행하지 않습니다.</p>'
    for stage in STAGES:
        if stage not in report.get('decisions',{}).get('selected',{}):continue
        identifier=report['decisions']['selected'][stage]
        candidates=report.get('comparisons',{}).get(stage,[])
        chosen=next((c for c in candidates if c['id']==identifier),{})
        settings={k:chosen[k] for k in ('context_window','training_count','training_start','training_end','feature_groups','anchor','horizon_including_bridge','input_hash','backend','context_selection','rates','planning_start','planning_end','elasticity_assumption','response_model','replanned','optimality_status','global_optimal','buffer','assumptions','comparison_ordering_policy','solver_executed','optimal','method','scope','metrics','baseline_profit','cost_delta','loss_risk','worst_tested_delta','weights','coefficients','checkpoint','checkpoint_path','model_id','model_id_or_path','weight_sha256') if k in chosen}
        paths=list(dict.fromkeys(source_path(stage,identifier)))
        links=[]
        for path in paths:
            item=capture(path)
            links.append('<a class="source-link" href="#'+item['id']+'">'+escape(path)+'</a>' if item['id'] else item['body'])
        block='<p><strong>'+escape(labeler(identifier))+'</strong></p>'+(''.join(links))
        if settings:block+='<h4>실행 결과에 저장된 설정</h4><pre>'+escape(json.dumps(settings,ensure_ascii=False,indent=2))+'</pre>'
        if stage.startswith('demand.') and paths:
            text=sources.get(paths[0],{}).get('text','')
            try:
                function=next((node for node in ast.parse(text).body if isinstance(node,ast.FunctionDef) and node.name=='predict'),None)
                if function:
                    excerpt='\n'.join(str(i+1).rjust(4)+'  '+line for i,line in enumerate(text.splitlines()) if function.lineno<=i+1<=function.end_lineno)
                    block+=detail('현행 예측 함수 · 공식·가중치 적용 부분 확인','<pre>'+escape(excerpt)+'</pre>')
            except SyntaxError:
                pass
        if stage.startswith('demand.') and identifier.split('+')[0] in ('chronos2','timesfm'):
            block+='<p class="muted">가중치 로딩 API와 기본 모델 ID는 아래 소스에서 확인할 수 있습니다. 실제 체크포인트 경로·가중치 해시·학습 가중치/회귀계수 값이 보고서에 없으면 해당 항목은 미기록입니다. 현재 코드를 읽어 그 값을 추정하지 않습니다.</p>'
        code_html+=detail(STAGES.get(stage,stage)+' · '+identifier,block)
    for path in ('IOG.py','result/simulation.py','result/profit.py','prove/market_fetcher.py','settings/time.py'):
        capture(path)
    if report.get('adopted_demand_settings'):
        code_html+=detail('기록된 모델·외생변수 설정과 데이터 해시','<pre>'+escape(json.dumps(report['adopted_demand_settings'],ensure_ascii=False,indent=2))+'</pre>')
    if report.get('environment'):
        code_html+=detail('실행 당시 기록된 Python·라이브러리 환경','<pre>'+escape(json.dumps(report['environment'],ensure_ascii=False,indent=2))+'</pre>')
    code_html+='<h3>소스 원문 · 줄 번호 포함</h3>'+''.join(item['body'] for item in sources.values() if item['id'])

    metrics=final.get('metrics',{})
    financial=[('잔여 기간 예상 매출',metrics.get('revenue')),('잔여 기간 예상 총비용',metrics.get('total_cost')),('잔여 기간 예상 순이익',metrics.get('profit')),('기준 계획 대비 예상 손익 변화',report.get('profit_comparison',{}).get('total_delta')),('현재까지 관측 장부 순이익',report.get('observed_totals',{}).get('profit')),('게임 종료 누적 예상 순이익',report.get('expected_round_profit'))]
    reference=detail('손익 · 원',table(['항목','금액'],['<tr><th>'+escape(k)+'</th><td>'+escape(number(v))+'</td></tr>' for k,v in financial]),'profit')
    closing_today=next((r['closing'] for r in sim.get('daily',[]) if r['date']==today),{})
    closing_end=sim.get('closing_inventory',final.get('remaining_inventory',{}))
    reference+=detail('예상 재고 · 개',table(['제품·자재','원본 재고','기준일 예상 마감','종료 예상 잔여'],['<tr><th>'+p+'</th>'+''.join('<td>'+escape(number(d.get(p)))+'</td>' for d in (inventory,closing_today,closing_end))+'</tr>' for p in ('P1','P2','M1','M2','M3')]))
    forecasts={}
    other=[];committed=[]
    for i,r in sorted(indexed,key=lambda x:(x[1]['date'],x[1]['kind'],x[1]['target'])):
        if i in shown:continue
        if r['kind']=='demand_forecast':
            forecasts[(r['date'],r['target'])]=(i,r);continue
        if r['kind'] in ('committed_production','committed_order'):
            value=(escape(number(r['quantity']))+'개 · '+escape(number(r['jobs']))+' Jobs'+sequence(r['sequence'],False) if r['kind']=='committed_production' else escape(number(r['quantity']))+'개 · '+escape(r['mode'])+' · 입고 '+escape(r['arrival']))
            committed.append('<tr><td>'+escape(r['date'])+'</td><td>'+escape(r['target'])+'</td><td>'+marked(i,r,value)+'</td></tr>');continue
        value=order_value(i,r) if r['kind']=='order' else rate_value(i,r) if r['kind']=='discount' else marked(i,r,escape(str(r)))
        other.append('<tr><td>'+escape(r['date'])+'</td><td>'+escape(KINDS.get(r['kind'],r['kind']))+'</td><td>'+escape(r['target'])+'</td><td>'+value+'</td></tr>')
    first=min((d for d,p in forecasts),default=today)
    last=context.get('endgame_date') or max((d for d,p in forecasts),default=today)
    forecast_days=[str(date.fromisoformat(first)+timedelta(days=i))
                   for i in range(max(0,(date.fromisoformat(last)-date.fromisoformat(first)).days+1))]
    metadata=report.get('calendar',{})
    closed={d for d in forecast_days if date.fromisoformat(d).weekday()>=5}
    closed.update(metadata.get('additional_holidays',[]))
    if metadata.get('source','').endswith('/XKRX') and forecast_days:
        try:
            from settings.time import MarketCalendar
            calendar=MarketCalendar(date.fromisoformat(first),date.fromisoformat(last))
            if calendar.source==metadata['source']:
                closed.update(d for d in forecast_days if not calendar.is_session(d))
        except (ImportError,ValueError):
            pass  # No market/model calls or guessed weekday holidays during reporting.
    forecast_rows=[];totals={'P1':Decimal(0),'P2':Decimal(0)}
    missing={'P1':0,'P2':0};counts={'P1':0,'P2':0}
    for day in forecast_days:
        cells=[]
        for product in ('P1','P2'):
            entry=forecasts.get((day,product))
            quantity=entry[1]['quantity'] if entry else ''
            try:
                value=Decimal(quantity)
                if not value.is_finite():raise InvalidOperation
            except InvalidOperation:
                value=None
            note=' · 비거래일' if product=='P1' and day in closed else ''
            if value is None:
                missing[product]+=1
                cell='<span class="missing">미제공'+note+'</span>'
            else:
                totals[product]+=value;counts[product]+=1
                cell=plain(quantity)+('<small>비거래일'+(' · 저장값 확인 필요' if value else '')+'</small>' if note else '')
            if entry:cell=marked(entry[0],entry[1],cell)
            cells.append('<td>'+cell+'</td>')
        forecast_rows.append('<tr data-forecast-date="'+day+'"><th>'+day+'</th>'+''.join(cells)+'</tr>')
    total_cells=[]
    for product in ('P1','P2'):
        total=escape(number(totals[product])) if counts[product] else '미제공'
        if missing[product]:total+='<small>미제공 '+str(missing[product])+'일 제외 · 부분 합계</small>'
        total_cells.append('<td>'+total+'</td>')
    if forecast_rows:forecast_rows.append('<tr class="forecast-total"><th>합계(개)</th>'+''.join(total_cells)+'</tr>')
    selected=report.get('decisions',{}).get('selected',{})
    models='<p class="hint">선택 모델 · '+ ' / '.join(p+': '+escape(labeler(selected['demand.'+p]) if 'demand.'+p in selected else '미선택') for p in ('P1','P2'))+'</p>'
    forecast_html=models+'<div id="demand-forecast"><h3>수요예측 · 예상 수량</h3>'+table(['날짜','P1 예측 수요(개)','P2 예측 수요(개)'],forecast_rows)+'</div>'
    reference+=detail('이후 종료일까지의 발주·할인 계획',table(['날짜','구분','제품·자재','계획값'],other),'future-plan')
    reference+=detail('기확정 기록 · 재입력 금지',table(['날짜','제품·자재','기록'],committed),'committed-records')
    excluded=[]
    for stage,candidates in report.get('comparisons',{}).items():
        for c in candidates:
            if c.get('selectable'):continue
            reason=c.get('reason') or c.get('issues') or c.get('execution_issues') or '세부 사유 미제공'
            if not isinstance(reason,str):reason=json.dumps(reason,ensure_ascii=False)
            excluded.append('<tr><td>'+escape(STAGES.get(stage,stage))+'</td><td>'+escape(labeler(c['id']))+'</td><td>'+escape(reason)+'</td></tr>')
    limits=''.join('<li>'+escape(LIMITS.get(v,v))+'</li>' for v in report.get('limitations',[])) or '<li>기록된 추가 제약 없음</li>'
    reference+=detail('실행 불가 대안·제약·가정',table(['단계','대안','사유'],excluded)+'<ul>'+limits+'</ul><p>계획 검증: '+('통과' if report.get('prove',{}).get('passed') else '미통과/미제공')+' · 미래 순이익은 수요 예측에 따라 달라집니다. 발주비용 최적해는 선택한 생산계획을 기준으로 하며, 생산·할인까지 모두 바꾼 전체 계획의 최고 이익을 뜻하지 않습니다.</p>','constraints')
    order_html='<h3>현재 재고 · 개</h3>'+pairs([(p,number(inventory.get(p))) for p in ('P1','P2','M1','M2','M3')])+order_html
    panels=[('reference','수요예측','수요예측',forecast_html),
            ('order-schedule','재고·발주','재고 확인 · 매일 입력할 자재발주',order_html),
            ('production-schedule','생산','매일 입력할 생산',production_html),
            ('discount-schedule','할인','매일 입력할 할인',discount_html),
            ('strategies','Endgame·최종 결과','Endgame · 최종 계획·손익·선택 전략',strategy_html+reference),
            ('user-inputs','원본 입력값','읽어들인 입력값',input_html),
            ('calculation-code','계산 코드','선택한 계산의 코드·설정',code_html)]
    nav='<nav role="tablist" aria-label="게임 입력 보고서">'+''.join('<button type="button" role="tab" id="tab-'+key+'" aria-controls="'+key+'" aria-selected="'+('true' if i==0 else 'false')+'" tabindex="'+('0' if i==0 else '-1')+'">'+label+'</button>' for i,(key,label,title,body) in enumerate(panels))+'</nav>'
    warning=''
    if not ready:warning='입력표 확인 사항: '+str(report.get('state_error') or '계산 기준·원본 재고·제약 검증 결과를 확인하세요.')
    if report.get('snapshot_review'):
        review=report['snapshot_review'];warning+=' 저장된 재고 기준일: '+str(review['state_date'])+' / 실행 '+str(review['requested_as_of'])+' · 이후 갱신된 재고·실적은 이 저장 파일에 포함되지 않습니다.'
    header='<header><span class="eyebrow">IOG 2.0</span><h1>게임 입력표</h1><p class="period">'+escape(today)+' ~ '+str(through)+'<span>게임 종료 '+escape(str(context.get('endgame_date','미제공')))+'</span></p><p class="muted">계산 기준시각 '+escape(str(context.get('as_of','미기록')))+' · 원본 실적 기준일 '+escape(str(state.get('snapshot_date','미기록')))+'</p><p class="muted">저장된 최종 계획 · 수량: 개 · 할인 입력: 0~1 · 과거 확정 기록은 재입력하지 마세요.</p>'+('<p class="warning">'+escape(warning)+'</p>' if warning else '')+'</header>'
    css='''*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#203143;font:15px/1.65 system-ui,sans-serif}main{max-width:1220px;margin:auto;padding:28px 24px 40px}header{margin-bottom:22px}.eyebrow{font-size:13px;letter-spacing:.12em;color:#08766c;font-weight:700}h1{margin:3px 0 5px;font-size:30px;letter-spacing:-1px}.period{font-size:18px;font-weight:650;margin:0}.period span{font-size:13px;color:#667686;margin-left:18px;font-weight:400}.muted,.hint,small{color:#667686;font-size:13px}.muted{margin:6px 0}.warning{padding:12px 16px;background:#fff1d9;border-left:4px solid #d5a040;border-radius:5px;font-size:13px}nav{display:flex;gap:5px;border-bottom:1px solid #d5dde6;margin:20px 0 0;overflow-x:auto}nav button{appearance:none;white-space:nowrap;background:transparent;border:0;border-bottom:3px solid transparent;padding:12px 20px;color:#627487;font:inherit;cursor:pointer}nav button[aria-selected="true"]{border-color:#08766c;color:#08766c;font-weight:700}.tab-panel{background:white;border:1px solid #dce3e9;border-top:0;border-radius:0 0 10px 10px;padding:22px}.tab-panel[hidden]{display:none}h2{margin:0 0 5px;font-size:20px}h3{font-size:16px;margin:24px 0 10px}.hint{margin:0 0 20px;max-width:960px}.scroll{overflow:auto;border:1px solid #e0e6ed;border-radius:7px;max-height:700px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;vertical-align:top;padding:13px 16px;border-bottom:1px solid #e5eaf0}thead th{background:#edf2f6;color:#53677b;font-size:12px;position:sticky;top:0;z-index:1;white-space:nowrap}tbody tr:last-child>th,tbody tr:last-child>td{border-bottom:0}tbody tr:nth-child(even){background:#fafbfd}tbody>tr>th{white-space:nowrap;font-size:13px;font-weight:600}tbody tr:hover{background:#f2f8f7}.value,.rate{font-variant-numeric:tabular-nums;color:#1e3446;font-size:17px;font-weight:650}.production-amount{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.production-amount>span{font-size:12px}.badge{display:inline-block;font-size:11px;background:#edf1f5;color:#53677b;padding:3px 8px;border-radius:4px;white-space:nowrap}.percent{font-size:12px;color:#667686;margin-left:10px}.record+.record{margin-top:12px;padding-top:10px;border-top:1px solid #e1e8ed}small{display:block}.empty{color:#8b96a2;font-size:12px;margin:0}.missing{font-size:12px;color:#a66318}.applied{opacity:.7}details{margin:14px 0;border:1px solid #dde5ec;border-radius:6px;background:white}summary{cursor:pointer;font-size:13px;font-weight:550;padding:10px 13px;color:#526c7d}.detail-body{padding:4px 13px 14px}.record details{margin:8px 0 0;border-style:dashed;background:#fbfcfd}.record details .detail-body{padding-top:3px}.record summary{padding:6px 10px;font-size:12px}textarea{display:block;width:100%;min-width:240px;border:1px solid #c7d3dd;border-radius:5px;background:#f5f8fa;padding:10px;resize:vertical;font:13px/1.6 ui-monospace,monospace;word-break:break-all}.copy{margin-top:8px;background:#08766c;color:white;border:0;border-radius:5px;padding:8px 14px;cursor:pointer;font-size:12px}.copy:disabled{background:#a2adb7;cursor:not-allowed}#production-schedule table{min-width:680px}#production-schedule td{width:39%}#order-schedule table{min-width:790px}#discount-schedule table{min-width:780px}#discount-schedule .scroll{max-height:none}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 ui-monospace,monospace;margin:0;max-height:450px;overflow:auto}.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}footer{margin-top:22px;color:#84909d;font-size:12px}footer a{color:#527383;text-decoration:none;margin-right:12px}#copy-status{position:fixed;right:20px;bottom:18px;background:#203143;color:white;padding:9px 15px;border-radius:6px;font-size:13px}#copy-status:empty{display:none}@media(max-width:680px){main{padding:16px 10px}h1{font-size:26px}.period{font-size:15px}.period span{display:block;margin:0}nav button{padding:10px 13px;font-size:13px}.tab-panel{padding:16px 10px}th,td{padding:11px 12px}}@media print{nav,button,#copy-status{display:none!important}.tab-panel[hidden]{display:block}.tab-panel{border:0;padding:12px 0}.scroll,pre{max-height:none;overflow:visible}thead th{position:static}}'''
    css+='''nav{position:sticky;top:0;z-index:10;background:#f3f5f8}.tab-panel{scroll-margin-top:58px}.source-link{display:block;color:#08766c;font:12px/1.8 ui-monospace,monospace;overflow-wrap:anywhere}.source-code{background:#f5f8fa;border:1px solid #e0e6ed;padding:12px 0;max-height:550px;white-space:pre;overflow:auto;font-size:12px}.code-line{display:block;min-height:18px}.line-number{display:inline-block;width:55px;margin-right:16px;padding-right:10px;text-align:right;color:#8b99a7;user-select:none;border-right:1px solid #dce4eb}h4{font-size:13px;margin:15px 0 5px}code{overflow-wrap:anywhere}'''
    script='''const tabs=[...document.querySelectorAll('[role="tab"]')];function activate(id,focus=false){const chosen=tabs.find(t=>t.getAttribute('aria-controls')===id);if(!chosen)return;for(const tab of tabs){const on=tab===chosen;tab.setAttribute('aria-selected',String(on));tab.tabIndex=on?0:-1;document.getElementById(tab.getAttribute('aria-controls')).hidden=!on}if(focus)chosen.focus()}for(const tab of tabs){tab.addEventListener('click',()=>{const id=tab.getAttribute('aria-controls');activate(id);history.replaceState(null,'','#'+id)});tab.addEventListener('keydown',event=>{let i=tabs.indexOf(tab);if(event.key==='ArrowRight')i=(i+1)%tabs.length;else if(event.key==='ArrowLeft')i=(i-1+tabs.length)%tabs.length;else if(event.key==='Home')i=0;else if(event.key==='End')i=tabs.length-1;else return;event.preventDefault();activate(tabs[i].getAttribute('aria-controls'),true)})}function revealHash(){const target=document.getElementById(location.hash.slice(1));if(!target)return;const panel=target.closest('.tab-panel');if(panel)activate(panel.id);if(target.tagName==='DETAILS')target.open=true}revealHash();window.addEventListener('hashchange',revealHash);document.querySelectorAll('.source-link').forEach(link=>link.addEventListener('click',()=>{const target=document.querySelector(link.getAttribute('href'));if(target)target.open=true}));document.addEventListener('click',async event=>{const button=event.target.closest('button[data-copy]');if(!button||button.disabled)return;const field=document.getElementById(button.dataset.copy);let ok=false;try{if(navigator.clipboard){await navigator.clipboard.writeText(field.value);ok=true}}catch(error){}if(!ok){field.focus();field.select();field.setSelectionRange(0,field.value.length);try{ok=document.execCommand('copy')}catch(error){}}const status=document.getElementById('copy-status');status.textContent=ok?'생산 순서를 복사했습니다':'선택된 JobID 순서를 직접 복사하세요.';setTimeout(()=>status.textContent='',3500)});'''
    document='<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>IOG 게임 입력 · '+escape(today)+'</title><style>'+css+'</style></head><body><main>'+header+nav+''.join(panel(key,title,body,i==0) for i,(key,label,title,body) in enumerate(panels))+'<footer><a href="'+escape(csv_path.name,quote=True)+'">최종 입력 CSV</a><a href="scenario_daily.csv">일별 장부</a><a href="inventory_flow.csv">재고 흐름</a><a href="result.json">전체 결과</a><p>made by kgu-kmsb07 (latest.2026.11.05.)</p></footer></main><div id="copy-status" role="status" aria-live="polite"></div><script>'+script+'</script></body></html>'
    path=directory/'manual_instructions.html';path.write_text(document,encoding='utf-8')
    return path


def open_manual_report(path):
    """Request the desktop browser. Missing/headless browser never aborts IOG."""
    path=Path(path).resolve()
    try:
        if os.environ.get('WSL_DISTRO_NAME'):
            launcher=shutil.which('wslview')
            if launcher:
                subprocess.Popen([launcher,str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                return True
            explorer=shutil.which('explorer.exe')
            if not explorer and Path('/mnt/c/Windows/explorer.exe').is_file():explorer='/mnt/c/Windows/explorer.exe'
            if explorer and shutil.which('wslpath'):
                converted=subprocess.run(['wslpath','-w',str(path)],capture_output=True,text=True,check=True,timeout=3).stdout.strip()
                subprocess.Popen([explorer,converted],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                return True
        if sys.platform.startswith('linux') and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY') or os.environ.get('BROWSER')):
            return False
        return bool(webbrowser.open(path.as_uri()))
    except Exception:
        return False
