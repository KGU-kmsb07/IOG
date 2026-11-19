"""단독 실행형 manual_instructions.html 생성기: 탭 UI, JobID 원클릭 복사, SCM 5대 핵심 이론 수식 아코디언 포함."""

import ast
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
from html import escape
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import webbrowser


STAGES = {
    'demand.P1': 'P1 수요예측',
    'demand.P2': 'P2 수요예측',
    'inventory': '재고 확인 · 로트사이징 & 안전재고',
    'ordering': '자재발주 · 리드타임 역산 조달',
    'production.P1': 'P1 생산 · 로트 & 4대 작업순서',
    'production.P2': 'P2 생산 · 로트 & 4대 작업순서',
    'discount': '가격할인 · 탄력성 프로모션',
    'endgame': 'Endgame · 잔존가치 v=0 2-Way 청산',
}
KINDS = {
    'production': '생산',
    'order': '발주',
    'discount': '할인',
    'committed_production': '기확정 생산',
    'committed_order': '기확정 발주',
}
LIMITS = {
    'p2_setup': 'P2 셋업비는 현재 설정값 적용; 문서 예시와 차이 있음',
    'overtime_semantics': '잔업비는 매뉴얼의 정규시간 2배 적용',
    'shortage_cost': '품절비는 설정 BACK_COST_UNIT(250원) 적용',
    'cost_event_timing': '실제 장부 대조가 일치하면 입고일에 발주·구매비 반영',
    'm2_urgent_fixed_cost': 'M2 긴급발주 고정비의 실측 확인',
    'discount_response': '할인 수요반응은 가정',
    'terminal_settlement': '종료 시 잔여 자산 정산 규칙(v=0) 적용',
    'game_market_source_not_verified': '외부 참고 시세는 게임 실측 수요와 출처가 다름',
    'calendar_not_officially_verified': '과거 거래일 공지 시점까지 인증한 것은 아님',
    'selected_demand_training_gaps': '선택 모델의 과거 입력에 일부 공백 있음',
    'safety_ratio_meaning_unverified': '안전재고 비율의 게임상 의미 미확인',
    'status_snapshot_timing_unverified': '게임 상태의 정확한 관측 시각 미확인',
    'status_unverified:intraday_snapshot_time': '원본 게임 상태의 일중 관측 시각 미확인',
    'status_unverified:future_custom_sequences': '원본 미래 CUSTOM 순서는 미제공이며 선택한 새 생산 순서로 재계획됨',
    'status_unverified:pending_order_payment_status': '기존 미입고 발주의 비용 지급 상태 확인 필요',
    'stale_status_review_only': '저장된 재고 기준일과 입력일이 다릅니다. 재고 갱신 여부를 확인하세요.',
    'stale_game_inventory': '현재 날짜의 게임 재고 파일로 갱신해야 합니다. 시세 조회 날짜는 오늘로 유지됩니다.',
}


def ordering_result_label(candidate):
    """발주 계산 근거 및 최적성 인증 상태를 한국어로 요약한다."""
    if candidate.get('feasibility_status', candidate.get('status')) == 'unavailable':
        return '평가할 수 없는 발주안 — 필요한 입력·실행환경과 원인을 확인하세요.'
    if not candidate.get('selectable'):
        return '실행할 수 없는 발주안 — 표시된 납기·자재 사유 확인'
    certificates = candidate.get('certificates', [])
    certified = candidate.get('optimal') or (bool(certificates) and all(c.get('solver_status') == 0 for c in certificates))
    if certified and candidate.get('solver_executed'):
        basis = '재계획한 생산계획' if candidate.get('repair') else '선택한 생산계획'
        return basis + ' 기준 발주비용 최적해 확인'
    if candidate.get('solver_executed'):
        return 'Solver가 찾은 실행 가능한 발주안 — 최적성 확인 전'
    if candidate.get('repair'):
        return '생산·발주 재계획 대안 중 선택한 실행 가능안'
    return '리드타임·자재 제약을 만족한 발주안'


def number(value):
    if value is None or value == '':
        return '미제공'
    try:
        n = Decimal(str(value))
        if not n.is_finite():
            return '미제공'
        text = format(n, ',f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    except InvalidOperation:
        return str(value)


KOR_WEEKDAYS = ['월', '화', '수', '목', '금', '토', '일']


def format_datetime_kor(dt_val):
    if not dt_val:
        return '미기록'
    s = str(dt_val).strip()
    try:
        if 'T' in s:
            dt = datetime.fromisoformat(s)
            w = KOR_WEEKDAYS[dt.weekday()]
            return f"{dt.year}.{dt.month:02d}.{dt.day:02d}({w}) {dt.hour:02d}:{dt.minute:02d}"
        else:
            d = date.fromisoformat(s)
            w = KOR_WEEKDAYS[d.weekday()]
            return f"{d.year}.{d.month:02d}.{d.day:02d}({w})"
    except Exception:
        return s


def read_instructions(report, directory, suffix=''):
    ready = report.get('game_inputs_ready', report.get('live_ready', False))
    directory = Path(directory)
    manual_path = directory / f'manual_instructions{suffix}.csv'
    scenario_path = directory / f'scenario_instructions{suffix}.csv'
    if not manual_path.exists() and (directory / 'manual_instructions.csv').exists():
        manual_path = directory / 'manual_instructions.csv'
    path = manual_path if (ready or manual_path.exists() or not scenario_path.exists()) else scenario_path
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return path, list(csv.DictReader(handle))


def today_summary(report, rows):
    today = report['context']['as_of'][:10]
    lines = [f'지금 IOG 게임에 입력할 결정값 · {today}']
    if not report.get('game_inputs_ready', report.get('live_ready', False)):
        reason = report.get('state_error')
        if report.get('snapshot_review'):
            reason = '재고 기준일 ' + str(report['snapshot_review']['state_date']) + ' · 오늘 재고와의 차이를 확인해야 합니다.'
        elif not report.get('all_stages_selected'):
            reason = '아직 선택하지 않은 전략이 있습니다.'
        elif not report.get('prove', {}).get('passed'):
            reason = '생산·자재 제약 검증 결과를 확인해야 합니다.'
        lines.append('입력표 확인 사항: ' + (reason or '계산 기준과 원본 입력을 참고자료 탭에서 확인하세요.'))
    immediate = sorted(
        [r for r in rows if r['input_timing'] in ('today_decision', 'today_for_next_day')],
        key=lambda r: ({'order': 0, 'production': 1, 'discount': 2}.get(r['kind'], 3), r['date'], r['target']),
    )
    if not immediate:
        lines.append('입력할 항목 없음')
    for r in immediate:
        if r['kind'] == 'production':
            lines += [
                f"{r['date']} {r['target']} 생산: {number(r['quantity'])}개 / {r['jobs']} Job / MANUAL·CUSTOM",
                '  JobID 순서: ' + r['sequence'],
            ]
        elif r['kind'] == 'order':
            mode = {'normal': '일반', 'urgent': '긴급'}.get(r['mode'], r['mode'])
            lines.append(f"{r['target']} {mode}발주: {number(r['quantity'])}개 / 입고 {r['arrival']}")
        elif r['kind'] == 'discount':
            percent = number(Decimal(r['discount']) * 100)
            rate_fmt = f"{float(r['discount']):.2f}"
            lines.append(f"{r['date']} 적용 {r['target']} 할인: {percent}% / 0~1 입력란 값 {rate_fmt}")
    lines.append('기존 확정 생산·발주는 재입력하지 마세요. 미래 계획은 해당 날짜의 최신 상태로 재검토하세요.')
    return lines


def _build_theory_accordions(report, detail_fn, table_fn):
    """SCM 5대 핵심 이론 모형(외생변수 모멘텀, Newsvendor/리스크 풀링, 정통 MRP 5대 표, EOQ/Q·P/4대 지표, 노무비/Endgame 2-Way) 아코디언 HTML을 생성한다.
    
    각 모듈은 다음 4대 축으로 표준화하여 제공합니다:
      1. 이론 선정 이유
      2. 이론 설명 (Trend vs RSI 분기 이유, Fixed vs Recursive 분기 이유 등 상세 기술)
      3. 공식 설명 (LaTeX 수식 및 파라미터 대입)
      4. 투입된 코드 (관련 소스코드 모듈 및 핵심 함수)
    """
    theory = report.get('whitebox_theory', {})
    blocks = []

    def build_card(reason_html, concept_html, math_html, code_html):
        return (
            '<div class="theory-card">'
            '<div class="theory-section">'
            '<div class="theory-tag tag-reason">1. 이론 선정 이유</div>'
            f'<div class="theory-content">{reason_html}</div>'
            '</div>'
            '<div class="theory-section">'
            '<div class="theory-tag tag-concept">2. 이론 설명</div>'
            f'<div class="theory-content">{concept_html}</div>'
            '</div>'
            '<div class="theory-section">'
            '<div class="theory-tag tag-math">3. 공식 설명</div>'
            f'<div class="theory-content">{math_html}</div>'
            '</div>'
            '<div class="theory-section">'
            '<div class="theory-tag tag-code">4. 투입된 코드</div>'
            f'<div class="theory-content">{code_html}</div>'
            '</div>'
            '</div>'
        )

    # 1. [모듈 1] 수요예측 & 외생변수 모멘텀 감사 아코디언
    exo = theory.get('exogenous_audit', {})
    _cw = theory.get('context_window') or theory.get('lookup_months', 6) * 30
    if isinstance(_cw, dict):
        days = max((v for k, v in _cw.items() if not k.startswith('_')), default=180)
        months = days // 30
    else:
        days = int(_cw) if isinstance(_cw, int) else 180
        months = days // 30

    m1_reason = (
        f'<p>과거 판매 데이터의 단순 평균이나 직전값 유지(Naive)만으로는 환율 급변, 나스닥 기술주 변동, 반도체 업황, 비트코인 유동성/펀딩비 충격 등 거시 경제 외생변수의 충격을 즉각 반영할 수 없습니다. '
        f'따라서 사용자 지정 조회 기간(<strong>{months}개월 = {days}일</strong>) 동안의 시계열 패턴 모형과 실시간 거시경제 외생변수 모멘텀($M(t)$)을 결합하여 과소/과대예측을 방지하고 예측 정확도를 극대화하는 화이트박스 하이브리드 예측 체계를 구축했습니다.</p>'
    )
    m1_concept = (
        '<p><strong>[핵심 구조: 왜 RSI, Trend, Recursive, Fixed 등으로 분기되어 있는가?]</strong></p>'
        '<p>수요예측 4대 모형 내부에서 <em>"예측 로직의 성격"</em>과 <em>"시장 국면(급변동 추세장 vs 박스권 횡보장)"</em>에 따라 실무적으로 필수적인 분기가 존재하기 때문입니다:</p>'
        '<ul>'
        '<li><strong>기술지표(Technical)의 핵심 분기: Trend vs RSI</strong>'
        '<ul>'
        '<li><strong>Trend (추세 추종형)</strong>: 최근 단기 이평선(5일선)과 중기 이평선(20일선)의 골든/데드크로스를 추적합니다. 상승세면 "계속 오른다"고 보고 추세를 연장하므로, 강한 모멘텀 장세 및 급등 추세장에 최적화되어 있습니다.</li>'
        '<li><strong>RSI (평균 회귀형)</strong>: 최근 14일간 가격/수요 상대강도(Relative Strength)를 측정하여, 과매수(RSI &gt; 70) 시 "곧 가격이 내려와 평균으로 회귀할 것"으로 판단하고 예측치를 낮춥니다. 상하단이 갇힌 박스권 횡보장에 최적화되어 있습니다.</li>'
        '</ul></li>'
        '<li><strong>3일 가중이동평균(WMA3)의 핵심 분기: Fixed vs Recursive</strong>'
        '<ul>'
        '<li><strong>Fixed (고정형)</strong>: 1일 뒤, 3일 뒤, 10일 뒤를 예측할 때도 가장 최근 과거 3일 실측치 가중치( (3y_t + 2y_{t-1} + y_{t-2}) / 6 )를 평평하게 끝까지 투영합니다. 불확실한 원거리 미래 구간에서 예측 오차가 눈덩이처럼 누적 증폭되는 것을 방지하는 보수적 접근입니다.</li>'
        '<li><strong>Recursive (재귀형)</strong>: 1일 뒤 예측치가 나오면 이를 다음 날(t+2)의 \'가상 실측치\'로 삼아 연속으로 굴려가며 예측합니다. 수요 곡선이 계단식이 아니라 시계열 본래의 부드러운 곡선으로 이어지는 동적 특성을 갖습니다.</li>'
        '</ul></li>'
        '<li><strong>글로벌 파운데이션 모형 (Chronos2 · TimesFM)</strong>: 아마존과 구글이 수천억 토큰의 글로벌 시계열로 사전학습한 제로샷(Zero-shot) 트랜스포머/T5 신경망에 실시간 거시경제 외생변수 모멘텀을 결합하여 고차원 비선형 변동을 예측합니다.</li>'
        '</ul>'
    )
    m1_math = (
        '<pre class="formula-box">'
        '• WMA(3) 산출식  : ŷ_{t+1} = (3 y_t + 2 y_{t-1} + y_{t-2}) / 6\n'
        '• RSI 산출식     : RS = EMA(Gain, 14) / EMA(Loss, 14),  RSI = 100 - (100 / (1 + RS))\n'
        '• 합성 모멘텀    : M(t) = ∑_{i=1}^K w_i · x_i(t)\n'
        '• 외생 보정식    : D̂(t+h) = D_{base}(t+h) × [1 + α · tanh(M(t) / 100)]'
        '</pre>'
    )
    for p in ('P1', 'P2'):
        p_info = exo.get(p, {})
        if not p_info:
            continue
        m1_math += f'<h4>{escape(p_info.get("title", p))}</h4>'
        m1_math += f'<pre class="formula-box">모멘텀 산출식: {escape(p_info.get("momentum_formula", ""))}\n수요 반영식  : {escape(p_info.get("adjustment_formula", ""))}</pre>'
        v_rows = []
        for v in p_info.get('variables', []):
            v_rows.append(
                '<tr>'
                f'<th>{escape(str(v.get("label")))}</th>'
                f'<td><code>{escape(str(v.get("series")))}</code></td>'
                f'<td><code>{escape(str(v.get("formula")))}</code></td>'
                f'<td>{escape(number(v.get("value")))}</td>'
                f'<td>{escape(str(v.get("latest_date")))}</td>'
                '</tr>'
            )
        m1_math += table_fn(['외생변수', '원천 시리즈', '변환 수식', '최신 변환값', '기준일'], v_rows)

    m1_code = (
        '<pre class="source-code"><code># [Demand Core] LightGBM CUDA / WMA3 / Tech Engine\n'
        '# 1. LightGBM (GPU CUDA 가속 & Multi-Core Fallback)\n'
        'model = lgb.train({\n'
        '    "objective": "regression", "device": "cuda", "num_threads": -1,\n'
        '    "num_leaves": 7, "learning_rate": 0.05, "min_data_in_leaf": 10\n'
        '}, lgb.Dataset(np.asarray(X), label=np.asarray(y)), num_boost_round=40)\n\n'
        '# 2. WMA3 (3일 가중이동평균: Fixed vs Recursive)\n'
        '# Fixed: y_hat = (3*y_t + 2*y_{t-1} + y_{t-2}) / 6 (원거리 수평 투영)\n'
        '# Recursive: path.append((3*path[-1] + 2*path[-2] + path[-3]) / 6)\n\n'
        '# 3. Technical (Trend 추세추종 vs RSI 평균회귀)\n'
        '# Trend: sma5 > sma20 -> 모멘텀 상승 추세 연장\n'
        '# RSI: RS = EMA(Gain, 14)/EMA(Loss, 14), RSI > 70 -> 과매수 평균회귀 하향</code></pre>'
    )
    blocks.append(detail_fn('수요예측 조회기간(months×30) & P1·P2 외생변수 모멘텀 수식 펼치기', build_card(m1_reason, m1_concept, m1_math, m1_code), 'theory-module-1'))

    # 2. [모듈 2] Newsvendor & Risk Pooling 아코디언
    nv = theory.get('newsvendor_pooling', {})
    if nv:
        m2_reason = (
            '<p>일일 수요의 불확실성 하에서 완제품 결품 시 발생하는 단위당 결품손실비용(Cu=250원)과 팔리지 않고 남았을 때 발생하는 단위당 재고유지비용(Co=30원) 간의 경제적 상충을 최적화하기 위해 '
            'Newsvendor 임계비(Critical Fractile)와 공용자재(M2) 리스크 풀링 이론을 선정했습니다.</p>'
        )
        m2_concept = (
            '<p><strong>[Newsvendor 최적화와 M2 공용 자재 리스크 풀링(Risk Pooling)의 원리]</strong></p>'
            '<ul>'
            '<li><strong>뉴스벤더 임계비 (Critical Fractile)</strong>: 과잉비용 $C_o$와 부족비용 $C_u$의 비율인 $CR = \\frac{C_u}{C_o + C_u} \\approx 89.28\\%$를 통해 목표 서비스수준을 수리적으로 도출합니다. 이에 대응하는 표준정규분포 $Z$값($Z=1.24$)을 곱해 최적 안전재고를 산출합니다.</li>'
            '<li><strong>M2 제품통합(Product Pooling) 리스크 풀링 효과</strong>: 공용 부품인 M2는 P1과 P2에 각각 2개씩 투입($2 \\cdot P1 + 2 \\cdot P2$)됩니다. 두 제품을 독립적으로 분리하여 안전재고를 쌓으면 $2\\sigma_{P1} + 2\\sigma_{P2}$만큼 필요하지만, 통합 관리(Risk Pooling)하면 두 수요의 상관계수($\\rho$)가 1 미만일 때 변동성이 상쇄되어 총 안전재고 소요량이 대폭 절감됩니다.</li>'
            '</ul>'
        )
        m2_math = (
            '<pre class="formula-box">'
            f'과잉비용 Co = {nv.get("co", 30):.0f}원, 부족비용 Cu = {nv.get("cu", 250):.0f}원\n'
            f'{escape(nv.get("cr_formula", "CR = Cu / (Co + Cu) = 250 / 280 ≈ 89.28%  ⇒  Z = 1.24"))}\n'
            f'{escape(nv.get("q_star_formula", "Q* = μ + Z·σ"))}'
            '</pre>'
        )
        p_rows = []
        for p, item in nv.get('products', {}).items():
            p_rows.append(
                '<tr>'
                f'<th>{escape(p)}</th>'
                f'<td>{escape(number(item.get("mu")))}개</td>'
                f'<td>{escape(number(item.get("sigma")))}개</td>'
                f'<td>{escape(str(item.get("z_value")))}</td>'
                f'<td>{escape(number(item.get("safety_stock")))}개</td>'
                f'<td><strong>{escape(number(item.get("q_star")))}개</strong></td>'
                f'<td><code>{escape(str(item.get("formula")))}</code></td>'
                '</tr>'
            )
        m2_math += table_fn(['제품', '일평균 수요(μ)', '표준편차(σ)', 'Z값(89.28%)', '안전재고(z·σ)', '목표재고(Q*)', '대입 수식'], p_rows)
        pool = nv.get('pooling', {})
        if pool:
            m2_math += (
                '<h4>M2 공용 자재(2·P1 + 2·P2) 제품통합(Product Pooling) 리스크 풀링 효과</h4>'
                f'<pre class="formula-box">{escape(pool.get("pooling_formula", ""))}</pre>'
            )
            pool_rows = [
                f'<tr><th>공용 자재 BOM</th><td>{escape(str(pool.get("bom_expression")))}</td></tr>',
                f'<tr><th>수요 상관계수 (ρ)</th><td>{escape(str(pool.get("rho")))}</td></tr>',
                f'<tr><th>개별 분리 관리 시 표준편차 (2σ_P1 + 2σ_P2)</th><td>{escape(number(pool.get("sigma_separate")))}개 (안전재고 {escape(number(pool.get("ss_separate")))}개)</td></tr>',
                f'<tr><th>제품통합(Pooling) 결합 표준편차 (σ_pool)</th><td><strong>{escape(number(pool.get("sigma_pooled")))}개</strong> (안전재고 {escape(number(pool.get("ss_pooled")))}개)</td></tr>',
                f'<tr><th>리스크 풀링 변동성 절감 효과</th><td><strong>변동성 {escape(str(pool.get("volatility_reduction_pct")))}% 절감 / 안전재고 {escape(number(pool.get("saved_safety_stock")))}개 절감</strong></td></tr>',
            ]
            m2_math += table_fn(['리스크 풀링 항목', '산출 결과'], pool_rows)

        m2_code = (
            '<pre class="source-code"><code># [Safety Stock Core] Newsvendor Critical Ratio & Risk Pooling\n'
            '# 1. Newsvendor 임계비율 CR 및 정규분포 분위수 Z 동적 산출\n'
            'cr = cu / (co + cu)  # cu=250원, co=30원 -> CR = 250/280 ≈ 89.28%\n'
            'z = NormalDist().inv_cdf(cr)  # Z ≈ 1.24\n'
            'safety_stock = math.ceil(z * sigma * math.sqrt(lead_time))\n'
            'q_star = math.ceil(mu + z * sigma)\n\n'
            '# 2. M2 공용 자재 (BOM: 2*P1 + 2*P2) Product Risk Pooling\n'
            'sigma_m2_separate = 2 * sigma_p1 + 2 * sigma_p2\n'
            'var_m2_pooled = (2*sigma_p1)**2 + (2*sigma_p2)**2 + 2*rho*(2*sigma_p1)*(2*sigma_p2)\n'
            'sigma_m2_pooled = math.sqrt(max(0.0, var_m2_pooled))\n'
            'saved_qty = math.ceil(z * (sigma_m2_separate - sigma_m2_pooled) * math.sqrt(lead_m2))</code></pre>'
        )
        blocks.append(detail_fn('안전재고(Newsvendor) & M2 리스크 풀링 수식 펼치기', build_card(m2_reason, m2_concept, m2_math, m2_code), 'theory-module-2'))

    # 3. MRP 5대 대차대조표(GR·SR·OH·PR·PO) 아코디언
    mrp_tables = theory.get('mrp_balance_tables', {})
    if mrp_tables:
        m3_reason = (
            '<p>완제품 생산계획(MPS)이 수립되었을 때 부품 자재(M1, M2, M3)의 리드타임(M1 3일, M2 8일/2일, M3 5일)과 현재 재고를 정밀하게 고려하지 않으면 공장이 멈추는 치명적인 결품이 발생합니다. '
            '이를 방지하고 일자별 정확한 자재 수급 대차를 검증하기 위해 정통 MRP 5대 대차대조표를 전개합니다.</p>'
        )
        m3_concept = (
            '<p><strong>[MRP 5대 요소의 인과적 전개 원리]</strong></p>'
            '<ul>'
            '<li><strong>GR (총소요량, Gross Requirements)</strong>: 당일 생산에 필요한 총 자재 수량 (BOM: M1=1·P1, M2=2·P1+2·P2, M3=1·P2).</li>'
            '<li><strong>SR (예정입고량, Scheduled Receipts)</strong>: 과거에 이미 발주되어 리드타임을 거쳐 당일 입고되는 확정 자재.</li>'
            '<li><strong>OH (예상보유재고, On Hand)</strong>: 전일 재고 + 금일 입고(SR+PR) - 금일 소요(GR). 음수 발생 시 즉시 생산 중단 및 결품 손실 경고.</li>'
            '<li><strong>PR (계획입고량, Planned Receipts)</strong>: OH가 음수가 되거나 안전재고 기준 밑으로 떨어지지 않도록 당일 도착해야 하는 입고량.</li>'
            '<li><strong>PO (계획주문량, Planned Orders)</strong>: PR 수량을 리드타임($L$)만큼 역산(Lead Time Offsetting)하여 실제로 협력업체에 발주를 넣어야 하는 날짜와 수량.</li>'
            '</ul>'
        )
        m3_math = (
            '<pre class="formula-box">'
            '• 보유재고 점화식 : OH_t = OH_{t-1} + SR_t + PR_t - GR_t\n'
            '• 리드타임 역산식 : PO_{t - L} = PR_t  (M1: L=3일, M2 일반: L=8일, M2 긴급: L=2일, M3: L=5일)'
            '</pre>'
        )
        for m in ('M1', 'M2', 'M3'):
            t = mrp_tables.get(m)
            if not t:
                continue
            warn_days = t.get('stockout_days', [])
            warn_badge = (
                f' <span class="badge" style="background:#ffe3e3;color:#b02a37">결품 경고 {len(warn_days)}일 ({", ".join(warn_days[:4])})</span>'
                if warn_days else ' <span class="badge">결품 없음</span>'
            )
            m3_math += f'<h4>{m} 일별 MRP 5대 대차대조표 · {escape(t.get("bom_formula", ""))} · 리드타임: {escape(t.get("lead_time_desc", ""))}{warn_badge}</h4>'
            rows_html = []
            for r in t.get('rows', []):
                oh_text = f'{number(r["OH"])}개'
                if r.get('stockout_warning'):
                    oh_text += f' <small style="color:#b02a37;font-weight:700">[PR 전 {number(r["OH_before_PR"])}개 결품경고]</small>'
                modes = ','.join({'normal': '일반', 'urgent': '긴급'}.get(x, x) for x in r.get('po_modes', []))
                po_text = f'{number(r["PO"])}개' + (f' ({modes})' if modes and r['PO'] else '')
                rows_html.append(
                    '<tr>'
                    f'<th>{escape(r["date"])}</th>'
                    f'<td>{escape(number(r["GR"]))}</td>'
                    f'<td>{escape(number(r["SR"]))}</td>'
                    f'<td>{oh_text}</td>'
                    f'<td>{escape(number(r["PR"]))}</td>'
                    f'<td><strong>{escape(po_text)}</strong></td>'
                    '</tr>'
                )
            m3_math += detail_fn(
                f'{m} 일별 MRP 표 펼치기 (기초재고 {number(t.get("opening_inventory"))}개 / 총 GR {number(t["totals"]["GR"])}개 / 총 PO {number(t["totals"]["PO"])}개)',
                table_fn(['날짜', 'GR(총소요량)', 'SR(예정입고)', 'OH(예상보유재고)', 'PR(계획입고)', 'PO(계획주문·역산)'], rows_html),
                f'mrp-table-{m}',
            )

        m3_code = (
            '<pre class="source-code"><code># [MRP Core] 5대 대차대조표 전개 점화식 (GR, SR, OH, PR, PO)\n'
            'for day in dates:\n'
            '    gross_req = sum(bom[p][m] * production[p][day] for p in PRODUCTS)\n'
            '    scheduled_rcpt = sum(order["qty"] for order in committed if order["arrival"] == day)\n'
            '    running_oh_raw = running_oh_raw + scheduled_rcpt - gross_req  # PR 전 순수재고\n'
            '    planned_rcpt = pr_schedule[day]\n'
            '    running_oh = running_oh + scheduled_rcpt + planned_rcpt - gross_req  # 확정 보유재고\n'
            '    planned_order_date = day - timedelta(days=lead_time)  # 리드타임 역산</code></pre>'
        )
        blocks.append(detail_fn('MRP 5대 대차대조표(GR·SR·OH·PR·PO) 펼치기', build_card(m3_reason, m3_concept, m3_math, m3_code), 'theory-module-3'))

    # 4. 재고비용, EOQ·POQ & 4대 재고지표 아코디언
    qp = theory.get('qp_model', {})
    kpis = theory.get('inventory_kpis', {})
    if qp or kpis:
        m4_reason = (
            '<p>자재 1회 주문 시 발생하는 고정 주문비용(M1 100만원, M2 300만원, M3 200만원)과 매일 발생하는 일일 재고유지비용 간의 경제적 균형점을 찾아 '
            '총 관리비용을 최소화하는 최적 로트사이징(Lot Sizing) 규칙 및 재고 건전성 평가 지표를 선정했습니다.</p>'
        )
        m4_concept = (
            '<p><strong>[로트사이징 4대 발주규칙 비교와 4대 핵심 재고 성과지표]</strong></p>'
            '<ul>'
            '<li><strong>로트사이징 4대 발주규칙</strong>'
            '<ul>'
            '<li><strong>EOQ (경제적 주문량)</strong>: 1회 발주량을 고정하여 주문비용과 재고유지비용의 합을 최소화하는 고전적 최적화 ($Q = \\sqrt{2DS/H}$).</li>'
            '<li><strong>L4L (Lot-for-Lot, 순소요량 발주)</strong>: 그날 필요한 순소요량만 정확히 발주. 재고유지비는 0에 수렴하나 주문 횟수가 많아져 주문비용이 증가할 수 있음.</li>'
            '<li><strong>POQ (Periodic Order Quantity, 주기발주량)</strong>: EOQ를 일평균 수요로 나눈 정수 주기($T$) 동안의 총소요량을 한 묶음으로 정기 발주.</li>'
            '<li><strong>Wagner-Whitin (동적 계획법 최적해)</strong>: 기간별로 불규칙하게 변동하는 수요에 대해 벨만 점화식(Bellman Equation)을 풀어 전체 기간의 총비용(주문비+유지비)을 완벽히 전역 최적화.</li>'
            '</ul></li>'
            '<li><strong>4대 핵심 재고 성과지표 (Inventory KPIs)</strong>'
            '<ul>'
            '<li><strong>CSL (Cycle Service Level, 서비스 수준)</strong>: 전체 발주 사이클 중 결품이 발생하지 않은 사이클의 비율.</li>'
            '<li><strong>주문충족률 (Order Fill Rate)</strong>: 결품 없이 온전히 납품 완료된 일자/주문 비율.</li>'
            '<li><strong>수량충족률 (Unit Fill Rate)</strong>: 총 수요 수량 대비 실제 결품 없이 공급된 수량의 비율.</li>'
            '<li><strong>재고회전율 (Inventory Turnover)</strong>: 매출원가(COGS)를 평균 재고 자산 가치로 나눈 비율로, 재고 자산의 효율적 회전 상태를 측정.</li>'
            '</ul></li>'
            '</ul>'
        )
        m4_math = (
            '<pre class="formula-box">'
            '• EOQ 공식       : EOQ = √[(2 · D · S) / H]\n'
            '• POQ 주기 공식   : T_poq = round(EOQ / d̄)\n'
            '• Wagner-Whitin   : C(t) = min_{1 ≤ j ≤ t} [ C(j-1) + S + ∑_{k=j}^t H · (k - j) · D_k ]\n'
            '• 사이클 서비스수준: CSL = 1 - (결품 사이클 수 / 총 발주 사이클 수)\n'
            '• 수량충족률      : Unit Fill Rate = ∑ min(D_t, 공급량_t) / ∑ D_t\n'
            '• 재고회전율      : Inventory Turnover = 매출원가(COGS) / 평균 재고액'
            '</pre>'
        )
        if qp:
            qp_rows = []
            for m, info in qp.items():
                unit_str = f'{number(info.get("unit_cost_normal"))}원' + (
                    f' / 긴급 {number(info.get("unit_cost_urgent"))}원' if info.get('unit_cost_urgent') else ''
                )
                qp_rows.append(
                    '<tr>'
                    f'<th>{escape(m)}</th>'
                    f'<td>{escape(number(info.get("order_cost")))}원</td>'
                    f'<td>{escape(unit_str)}</td>'
                    f'<td><strong>{escape(number(info.get("eoq")))}개</strong><small>{escape(info.get("eoq_formula", ""))}</small></td>'
                    f'<td>{escape(info.get("q_system_desc", ""))}</td>'
                    f'<td>{escape(info.get("p_system_desc", ""))}</td>'
                    '</tr>'
                )
            m4_math += table_fn(['자재', '주문비(S)', '단가(C)', 'EOQ(경제적 주문량)', 'Q-모형(연속검토 정량발주)', 'P-모형(주기검토 정기발주 · POQ)'], qp_rows)
        if kpis:
            m4_math += '<h4>4대 핵심 재고 성과지표 (서비스수준 · 주문충족률 · 수량충족률 · 재고회전율)</h4>'
            formulas = kpis.get('formulas', {})
            kpi_rows = [
                f'<tr><th>서비스수준 (Cycle Service Level)</th><td><strong>{kpis.get("cycle_service_level_pct", 0):.2f}%</strong></td><td><code>{escape(formulas.get("service_level", ""))}</code></td></tr>',
                f'<tr><th>주문충족률 (Order Fill Rate)</th><td><strong>{kpis.get("order_fill_rate_pct", 0):.2f}%</strong></td><td><code>{escape(formulas.get("order_fill_rate", ""))}</code></td></tr>',
                f'<tr><th>수량충족률 (Unit Fill Rate)</th><td><strong>{kpis.get("unit_fill_rate_pct", 0):.2f}%</strong></td><td><code>{escape(formulas.get("unit_fill_rate", ""))}</code></td></tr>',
                f'<tr><th>재고회전율 (Inventory Turnover)</th><td><strong>{kpis.get("inventory_turnover", 0):.2f}회</strong></td><td><code>{escape(formulas.get("inventory_turnover", ""))}</code></td></tr>',
            ]
            m4_math += table_fn(['지표명', '산출값', '산출 공식 및 대입 내역'], kpi_rows)

        m4_code = (
            '<pre class="source-code"><code># [Lot Sizing & KPIs Core] EOQ, POQ, Wagner-Whitin & 성과지표\n'
            '# 1. EOQ & POQ 발주량\n'
            'eoq = math.sqrt((2 * annual_d * order_cost) / holding_cost)\n'
            't_poq = max(1, round(eoq / mean_daily))\n\n'
            '# 2. Wagner-Whitin 동적 프로그래밍 점화식\n'
            'for t in range(1, T + 1):\n'
            '    dp[t] = min(dp[j - 1] + S + sum(H * (k - j) * D[k] for k in range(j, t + 1)) for j in range(1, t + 1))\n\n'
            '# 3. 4대 핵심 재고 성과지표\n'
            'cycle_service_level = 1.0 - (stockout_cycles / total_cycles)\n'
            'unit_fill_rate = sum(min(d, supply) for d, supply in pairs) / sum_demand\n'
            'inventory_turnover = cogs / mean_inventory_value</code></pre>'
        )
        blocks.append(detail_fn('재고비용 · EOQ(경제적 주문량)/POQ(주기발주량)/Q·P 모형 & 4대 재고지표 펼치기', build_card(m4_reason, m4_concept, m4_math, m4_code), 'theory-module-4'))

    # 5. [모듈 5] Makespan 70시간 노무비 수식 & Endgame 2-Way 청산 매트릭스 아코디언
    labor = theory.get('labor_breakdown', {})
    twoway = theory.get('two_way_liquidation', {})
    if labor or twoway:
        m5_reason = (
            '<p>공장 생산 라인의 정규 시간(주당 70시간 = 7,000 Time Units) 초과 시 부과되는 1.5배의 잔업 노무비 할증을 억제하고, '
            '게임 종료 시점에 남은 모든 미판매 완제품 및 미사용 원자재의 잔존가치가 0원($v=0$)으로 전액 폐기 손실 처리되는 위험을 선제적으로 방어하기 위해 생산 스케줄링 및 Endgame 2-Way 청산 전략을 선정했습니다.</p>'
        )
        m5_concept = (
            '<p><strong>[Makespan 70시간 초과 노무비 산출과 Endgame 2-Way 청산 전략]</strong></p>'
            '<ul>'
            '<li><strong>4대 작업순서 최적화 (NEH, SA, SPT, Local Search)</strong>: 다단계 Flow Shop 공정에서 작업 순서(Job Sequence)를 최적화하여 총 소요시간(Makespan, $C_{\\max}$)을 70시간 이내로 단축, 잔업 노무비 할증을 억제합니다.</li>'
            '<li><strong>잔존가치 0원($v=0$) 규정과 Endgame 2-Way 청산 매트릭스</strong>:'
            '<ul>'
            '<li><strong>Option A (이익 극대화 유지형)</strong>: 게임 종료 시점까지 적극적 생산과 판매를 지속하여 총 매출 마진을 극대화합니다.</li>'
            '<li><strong>Option B (기말 재고 Zero 소진형)</strong>: 리드타임을 감안해 불필요한 신규 발주를 차단하고, 남아있는 원자재를 전량 완제품으로 조립·판매하여 기말 잔여재고 폐기 손실을 0원으로 완벽 방어합니다.</li>'
            '</ul></li>'
            '</ul>'
        )
        m5_math = (
            '<pre class="formula-box">'
            '• Makespan 시간 환산: H = Makespan (Time Units) // 100 (소수점 버림)\n'
            '• 정규/잔업 노무비   : Labor Cost = (H ≤ 70 ? H × 100,000 : 70 × 100,000 + (H - 70) × 200,000)\n'
            '• 총 순이익 산출식   : Profit = 매출액 - (원자재비 + 발주비 + 노무비 + 재고유지비 + 결품손실비)'
            '</pre>'
        )
        if labor:
            m5_math += (
                '<h4>Makespan 70시간(= 게임 7,000 Time Units) 정규/잔업 노무비 수식 대입 내역</h4>'
                f'<pre class="formula-box">{escape(labor.get("formula", ""))}</pre>'
            )
            l_rows = []
            for r in labor.get('rows', []):
                l_rows.append(
                    '<tr>'
                    f'<th>{escape(r["date"])}</th>'
                    f'<td>{escape(r["product"])} ({r["jobs"]} Jobs)</td>'
                    f'<td>{escape(number(r["makespan_units"]))} ({r["hours_H"]}시간)</td>'
                    f'<td>정규 {r["regular_hours"]}h / 잔업 {r["overtime_hours"]}h</td>'
                    f'<td><strong>{escape(number(r["labor_cost"]))}원</strong></td>'
                    f'<td><code>{escape(r["substitution"])}</code></td>'
                    '</tr>'
                )
            m5_math += table_fn(['생산일', '제품(Jobs)', 'Makespan(시간 H)', '정규/잔업 시간', '노무비', '수식 대입 내역'], l_rows)

        if twoway and twoway.get('option_a') and twoway.get('option_b'):
            oa = twoway['option_a']
            ob = twoway['option_b']
            m5_math += (
                '<h4>잔존가치 v=0 기준 Endgame 2-Way 청산 옵션 대조 매트릭스 (Option A vs Option B)</h4>'
                f'<p class="hint">{escape(twoway.get("salvage_rule", ""))}</p>'
            )
            m_rows = [
                f'<tr><th>구분</th><td><strong>{escape(oa["title"])}</strong></td><td><strong>{escape(ob["title"])}</strong></td></tr>',
                f'<tr><th>대응 전략 ID</th><td><code>{escape(oa["strategy_id"])}</code></td><td><code>{escape(ob["strategy_id"])}</code></td></tr>',
                f'<tr><th>핵심 논리</th><td>{escape(oa["description"])}</td><td>{escape(ob["description"])}</td></tr>',
                f'<tr><th>예상 매출액</th><td>{escape(number(oa["revenue"]))}원</td><td>{escape(number(ob["revenue"]))}원</td></tr>',
                f'<tr><th>예상 총비용</th><td>{escape(number(oa["total_cost"]))}원</td><td>{escape(number(ob["total_cost"]))}원</td></tr>',
                f'<tr><th>예상 순이익</th><td><strong>{escape(number(oa["profit"]))}원</strong></td><td><strong>{escape(number(ob["profit"]))}원</strong></td></tr>',
                f'<tr><th>결품손실비 / 재고유지비</th><td>결품 {escape(number(oa["shortage_cost"]))}원 / 유지 {escape(number(oa["holding_cost"]))}원</td><td>결품 {escape(number(ob["shortage_cost"]))}원 / 유지 {escape(number(ob["holding_cost"]))}원</td></tr>',
                f'<tr><th>신규 발주 / 생산 Job 합계</th><td>발주 {oa["orders_count"]}건 / 생산 {oa["production_jobs"]} Jobs</td><td>발주 {ob["orders_count"]}건 / 생산 {ob["production_jobs"]} Jobs</td></tr>',
                f'<tr><th>기말 잔여 완제품 (P1, P2)</th><td>{escape(json.dumps(oa["ending_fg"], ensure_ascii=False))}</td><td>{escape(json.dumps(ob["ending_fg"], ensure_ascii=False))}</td></tr>',
                f'<tr><th>기말 잔여 원자재 (M1, M2, M3)</th><td>{escape(json.dumps(oa["ending_materials"], ensure_ascii=False))}</td><td>{escape(json.dumps(ob["ending_materials"], ensure_ascii=False))}</td></tr>',
            ]
            m5_math += table_fn(['비교 항목', 'Option A (이익 극대화)', 'Option B (기말 전 재고 0 소진)'], m_rows)

        m5_code = (
            '<pre class="source-code"><code># [Endgame & Scheduling Core] Makespan 노무비 & Endgame 재고소진\n'
            '# 1. Makespan 70시간 초과 정규/잔업 노무비 산출\n'
            'h = makespan // 100  # Time Units -> 시간 환산\n'
            'regular_hours, overtime_hours = min(h, 70), max(0, h - 70)\n'
            'labor_cost = regular_hours * 100_000 + overtime_hours * 200_000\n\n'
            '# 2. Endgame 재고 소진 (잔존가치 v=0원 폐기 손실 방어)\n'
            '# Option A: 한계이익(P - Cv > 0) 기준 이익 극대화 조달·생산\n'
            '# Option B: 신규 발주 전면 차단(No New Orders) 및 잔여자재 전량 소진\n'
            '# Endgame 청산 할인: endgame_date - 1일 20:00 이전 입력 -> 당일 기말 완제품 0(오링) 달성 (결품 0 보장)</code></pre>'
        )
        blocks.append(detail_fn('Makespan 70시간 노무비 수식 & Endgame 재고 소진 비교표 펼치기', build_card(m5_reason, m5_concept, m5_math, m5_code), 'theory-module-5'))

    return ''.join(blocks)


def generate_manual_report(report, directory, labeler=None, suffix='', turnaround_data=None):
    """저장된 실행 결과를 기반으로 탭 스타일의 단독 실행형 manual_instructions.html을 생성한다."""
    directory = Path(directory)
    csv_path, rows = read_instructions(report, directory, suffix=suffix)
    context = report['context']
    final = report['final']
    sim = final['simulation']
    state = report.get('state') or {}
    rules = report.get('rules', {})
    ready = bool(report.get('game_inputs_ready', report.get('live_ready', False)))
    today = context['as_of'][:10]
    start = date.fromisoformat(today)
    through = start + timedelta(days=(6 - start.weekday()) % 7 + 7)
    if context.get('endgame_date'):
        through = min(through, date.fromisoformat(context['endgame_date']))
    days = [str(start + timedelta(days=i)) for i in range(max(0, (through - start).days + 1))]
    labeler = labeler or str
    indexed = list(enumerate(rows))
    shown = set()
    sequence_id = 0

    def table(headers, body):
        if not body:
            return '<p class="empty">입력할 항목 없음</p>'
        return (
            '<div class="scroll"><table><thead><tr>'
            + ''.join('<th>' + escape(h) + '</th>' for h in headers)
            + '</tr></thead><tbody>'
            + ''.join(body)
            + '</tbody></table></div>'
        )

    def detail(title, body, identifier=''):
        return (
            '<details'
            + (' id="' + escape(identifier, quote=True) + '"' if identifier else '')
            + '><summary>'
            + escape(title)
            + '</summary><div class="detail-body">'
            + body
            + '</div></details>'
        )

    def plain(value):
        return '<strong class="value" data-value="' + escape(str(value), quote=True) + '">' + escape(number(value)) + '</strong>'

    def marked(index, row, body):
        shown.add(index)
        return (
            '<div class="record" data-csv-row="'
            + str(index)
            + '" data-date="'
            + escape(row['date'], quote=True)
            + '" data-target="'
            + escape(row['target'], quote=True)
            + '" data-kind="'
            + escape(row['kind'], quote=True)
            + '" data-mode="'
            + escape(row.get('mode', ''), quote=True)
            + '"><span class="sr-only">'
            + escape(row['date'] + ' ' + row['target'])
            + '</span>'
            + body
            + '</div>'
        )

    def sequence(value, copyable):
        nonlocal sequence_id
        if not value:
            return '<span class="missing">JobID 순서 미제공 — 임의 입력 금지</span>'
        sequence_id += 1
        key = 'sequence-' + str(sequence_id)
        field = '<textarea id="' + key + '" aria-label="JobID 순서" readonly spellcheck="false" rows="4">' + escape(value) + '</textarea>'
        button = ('<button type="button" class="copy" data-copy="' + key + '">JobID 순서 복사</button>') if copyable else ''
        return detail('JobID 순서 펼치기', field + button)

    def production_value(index, row):
        return marked(
            index,
            row,
            '<div class="production-amount">'
            + plain(row['quantity'])
            + '<span>개</span><span class="badge">'
            + escape(number(row['jobs']))
            + ' Jobs</span></div>'
            + sequence(row['sequence'], True),
        )

    def order_value(index, row):
        arr = format_datetime_kor(row['arrival']) if row.get('arrival') else '미제공'
        return marked(index, row, plain(row['quantity']) + '<small>입고 ' + escape(arr) + '</small>')

    def rate_value(index, row):
        if row['discount'] == '':
            return marked(index, row, '<span class="missing">미제공 — 임의 입력 금지</span>')
        try:
            d_val = float(row['discount'])
            pct_text = f"{d_val * 100:.2f}%"
        except (ValueError, TypeError, InvalidOperation):
            pct_text = f"{number(Decimal(row['discount']) * 100)}%"
        return marked(
            index,
            row,
            '<strong class="rate" data-value="'
            + escape(str(row['discount']), quote=True)
            + '">'
            + escape(pct_text)
            + '</strong>',
        )

    def panel(identifier, title, body, active=False):
        return (
            '<section id="'
            + identifier
            + '" class="tab-panel" role="tabpanel" aria-labelledby="tab-'
            + identifier
            + '"'
            + ('' if active else ' hidden')
            + '><h2>'
            + escape(title)
            + '</h2>'
            + body
            + '</section>'
        )

    def pairs(values):
        return table(
            ['항목', '저장된 값'],
            ['<tr><th>' + escape(str(k)) + '</th><td>' + escape(str(v) if v is not None else '미제공') + '</td></tr>' for k, v in values],
        )

    production = []
    for day in days:
        cells = []
        for p in ('P1', 'P2'):
            items = [production_value(i, r) for i, r in indexed if r['kind'] == 'production' and r['date'] == day and r['target'] == p]
            cells.append('<td>' + (''.join(items) or '<span class="empty">신규 생산 없음</span>') + '</td>')
        production.append('<tr data-production-date="' + day + '"><th>' + escape(format_datetime_kor(day)) + '</th>' + ''.join(cells) + '</tr>')
    later_production = [(i, r) for i, r in indexed if r['kind'] == 'production' and r['date'] not in days]
    later_days = sorted(list(set(r['date'] for _, r in later_production)))
    later_body = []
    for day in later_days:
        cells = []
        for p in ('P1', 'P2'):
            items = [production_value(i, r) for i, r in later_production if r['date'] == day and r['target'] == p]
            cells.append('<td>' + (''.join(items) or '<span class="empty">신규 생산 없음</span>') + '</td>')
        later_body.append('<tr data-production-date="' + day + '"><th>' + escape(format_datetime_kor(day)) + '</th>' + ''.join(cells) + '</tr>')
    selected = report.get('decisions', {}).get('selected', {})
    prod_models = '<p class="hint">선택 모델 · ' + ' / '.join(
        p + ': ' + escape(labeler(selected['production.' + p]) if 'production.' + p in selected else '미선택') for p in ('P1', 'P2')
    ) + '</p>'
    production_html = (
        prod_models
        + table(['생산일', 'P1', 'P2'], production)
    )
    if later_body:
        production_html += detail('이후 게임 종료일까지의 생산 계획', table(['생산일', 'P1', 'P2'], later_body))
    req_prod = (
        report.get('production_supply_alignment', {}).get('requested_production')
        or report.get('preliminary_production', {}).get('production')
        or []
    )
    if req_prod and not any(r['kind'] == 'production' for _, r in indexed):
        req_rows = []
        for item in req_prod:
            seq_str = ' '.join(str(x) for x in item.get('job_sequence', []))
            if not seq_str:
                continue
            req_rows.append(
                '<tr>'
                f'<td>{escape(format_datetime_kor(str(item.get("date", ""))))}</td>'
                f'<td>{escape(str(item.get("product", "")))}</td>'
                f'<td><strong>{escape(number(item.get("quantity", 0)))}개</strong> ({escape(number(item.get("jobs", 0)))} Jobs){sequence(seq_str, True)}</td>'
                '</tr>'
            )
        if req_rows:
            production_html += detail(
                '원안 생산 스케줄 · JobID 순서 복사 (수급 조정 전 기준)',
                table(['생산일', '제품', '원안 생산량 · JobID 복사'], req_rows),
                'requested-production-sequences',
            )
    replaced = state.get('replaced_future_production', [])
    if any(
        r['date'] in days and not any(x['kind'] == 'production' and x['date'] == r['date'] and x['target'] == r['product'] for x in rows)
        for r in replaced
    ):
        production_html += '<p class="warning">기존 변경 가능 예정 생산 중 최종 CSV에 새 생산이 없는 날짜가 있습니다. 기존 예정 계획의 조정 여부를 확인하세요. 누락 행을 취소 지시로 해석하지 마세요.</p>'

    order_body = []
    channels = (('M1', 'normal'), ('M2', 'normal'), ('M2', 'urgent'), ('M3', 'normal'))
    for day in days:
        cells = []
        for material, mode in channels:
            values = [
                order_value(i, r)
                for i, r in indexed
                if r['kind'] == 'order' and r['date'] == day and r['target'] == material and r['mode'] == mode
            ]
            cells.append('<td>' + (''.join(values) or '<span class="empty">신규 발주 없음</span>') + '</td>')
        order_body.append('<tr data-order-date="' + day + '"><th>' + escape(format_datetime_kor(day)) + '</th>' + ''.join(cells) + '</tr>')
    order_html = (
        '<p class="hint">각 날짜에 발주할 수량입니다. 단위: 개 · 입고일은 수량 아래 표시(리드타임 M1 3일, M2 일반 8일/긴급 2일, M3 5일 역산) · 기존 확정 발주는 다시 입력하지 마세요.</p>'
        + table(['발주일 · 입력일', 'M1 일반(3일)', 'M2 일반(8일)', 'M2 긴급(2일)', 'M3 일반(5일)'], order_body)
    )

    searched = {s['date'] for s in report.get('discount_search', {}).get('daily_searches', []) if s.get('data_ready')}
    discount_body, later_discount_body = [], []
    later_discount_days = sorted({r['date'] for r in rows if r['kind'] == 'discount' and r['date'] > str(through)})
    for day in days + later_discount_days:
        cells = []
        for p in ('P1', 'P2'):
            values = [rate_value(i, r) for i, r in indexed if r['kind'] == 'discount' and r['date'] == day and r['target'] == p]
            cells.append('<td>' + (''.join(values) or '<span class="missing">미제공 — 임의 입력 금지</span>') + '</td>')
        status = '이미 적용 중 · 소급 변경 금지' if day == today else '잠정 계획' if day in searched else '기존 계획값'
        basis = 'CSV 계획값, 실측 확정 아님' if day == today else '사전 탐색·전체 손익 검증 후 선택한 계획' if day in searched else '해당 날짜 할인 탐색 미실행'
        input_day = '이미 적용 중' if day == today else str(date.fromisoformat(day) - timedelta(days=1))
        body = discount_body if day in days else later_discount_body
        marker = 'data-discount-date' if day in days else 'data-discount-forecast-date'
        body.append(
            '<tr '
            + marker
            + '="'
            + day
            + '"'
            + (' class="applied"' if day == today else '')
            + ' title="'
            + escape(basis, quote=True)
            + '"><th>'
            + escape(format_datetime_kor(input_day))
            + '</th><td>'
            + escape(format_datetime_kor(day))
            + '</td>'
            + ''.join(cells)
            + '</tr>'
        )
    discount_html = (
        '<p class="hint">게임에는 다음 날 적용할 값만 입력합니다. 입력일을 보고 P1/P2 숫자를 옮기세요. 0.05 = 5% 매일 재검토하는 것이 좋습니다.</p>'
        + table(['게임 입력일', '할인 적용일', 'P1 입력값', 'P2 입력값'], discount_body)
    )
    if later_discount_body:
        discount_html += detail('다음 주 일요일 이후 예측 종료일까지의 할인 계획', table(['게임 입력일', '할인 적용일', 'P1 입력값', 'P2 입력값'], later_discount_body))
    discount_html += '<p class="hint">예상 손익은 위 할인 일정 전체와 생산·발주·재고 비용을 반영한 최종 계획 기준입니다.</p>'

    inventory = state.get('inventory', {})
    input_html = '<p class="hint">이 실행에서 읽어들인 값입니다. 현재 파일을 새로 읽거나 값을 재계산하지 않습니다.</p>'
    input_html += '<h3>실행 설정</h3>' + pairs([
        ('예측·계획 기준시각', format_datetime_kor(context.get('as_of'))),
        ('게임 기준일', format_datetime_kor(context.get('game_date'))),
        ('주간 시작일', format_datetime_kor(context.get('plan_start'))),
        ('주간 종료일', format_datetime_kor(context.get('plan_end'))),
        ('게임 종료일', format_datetime_kor(context.get('endgame_date'))),
        ('원본 상태 관측일', format_datetime_kor(state.get('snapshot_date'))),
        ('운영 모드', report.get('operating_mode')),
    ])
    input_html += '<h3>원본 재고 · 개</h3>' + pairs([(p, number(inventory.get(p))) for p in ('P1', 'P2', 'M1', 'M2', 'M3')])

    def stored_rows(title, items):
        if not items:
            return detail(title, '<p class="empty">저장된 항목 없음</p>')
        keys = list(dict.fromkeys(k for r in items for k in r))
        return detail(
            title,
            table(
                keys,
                [
                    '<tr>'
                    + ''.join(
                        '<td>' + escape(json.dumps(r.get(k), ensure_ascii=False) if isinstance(r.get(k), (list, dict)) else str(r.get(k, ''))) + '</td>'
                        for k in keys
                    )
                    + '</tr>'
                    for r in items
                ],
            ),
        )

    input_html += stored_rows('원본 발주 내역', state.get('orders', []))
    input_html += stored_rows('원본 생산 내역 · 변경 가능한 예정 계획 포함', state.get('production', []) + replaced)
    rule_names = {
        'bom': '제품별 BOM',
        'lead': '입고 리드타임(일)',
        'price': '판매단가',
        'unit_cost': '자재 단가',
        'order_cost': '발주비용',
        'items_per_job': 'Job당 생산 수량',
        'max_jobs': 'Job 상한',
        'setup': '셋업비',
        'fg_holding': '완제품 보유비',
        'material_holding': '원자재 보유비',
        'max_stock': '재고 상한',
        'regular_capacity': '정규 생산능력',
        'labor_per_100': '노무비 설정',
        'overtime_multiplier': '잔업 배율',
    }
    rule_rows = ['<tr><th>' + escape(rule_names.get(k, k)) + '</th><td><pre>' + escape(json.dumps(v, ensure_ascii=False, indent=2)) + '</pre></td></tr>' for k, v in rules.items()]
    input_html += detail('IOG Settings', table(['설정', '값'], rule_rows))

    strategies = []
    for stage in STAGES:
        if stage not in report.get('decisions', {}).get('selected', {}):
            continue
        value = report['decisions']['selected'][stage]
        strategies.append('<tr><th>' + escape(STAGES.get(stage, stage)) + '</th><td>' + escape(labeler(value)) + '</td></tr>')
    strategy_html = '<h3>사용자가 선택한 전략</h3><p class="hint">재고·발주·생산·할인표는 후속 재계산을 반영한 최종 결과입니다.</p>' + table(['단계', '선택한 전략'], strategies)
    selected_order = report.get('decisions', {}).get('selected', {}).get('ordering')
    order_candidate = next((c for c in report.get('comparisons', {}).get('ordering', []) if c['id'] == selected_order), None)
    if order_candidate:
        strategy_html += '<p class="hint">발주 계산 결과: ' + escape(ordering_result_label(order_candidate)) + '. 발주 최적화는 선택한 생산계획에 필요한 자재를 조달하는 비용을 비교합니다.</p>'
    safety_stock_html = ''
    selected_inventory = report.get('decisions', {}).get('selected', {}).get('inventory')
    inventory_candidate = next((c for c in report.get('comparisons', {}).get('inventory', []) if c['id'] == selected_inventory), None)
    if inventory_candidate:
        goal_rows = []
        final_endgame = report.get('decisions', {}).get('selected', {}).get('endgame')
        last_candidate = next((c for c in report.get('comparisons', {}).get('endgame', []) if c['id'] == final_endgame), {})
        assessment = last_candidate.get('safety_assessment', inventory_candidate.get('safety_assessment', {}))
        for material, goal in assessment.get('materials', {}).items():
            goal_rows.append(
                '<tr>'
                + ''.join(
                    '<td>' + escape(str(value)) + '</td>'
                    for value in (
                        material,
                        number(goal['target']),
                        goal['shortfall_days'],
                        number(goal['max_shortfall']),
                        goal['sustained_recovery_date'] or '기간 내 미회복',
                        number(goal['closing_shortfall']),
                    )
                )
                + '</tr>'
            )
        if goal_rows:
            safety_stock_html = detail(
                '안전재고 목표와 최종 계획',
                '<p class="hint">목표 미달은 운영 위험으로 표시합니다. 실제 자재 부족으로 실행할 수 없는 생산과 구분하며, 미달에 임의 비용을 추가하지 않습니다.</p>'
                + table(['자재', '목표 · 개', '미달 일수', '최대 부족 · 개', '지속 회복일', '종료 부족 · 개'], goal_rows),
                'safety-stock-goals',
            )
    history = report.get('decisions', {}).get('history', [])
    strategy_html += stored_rows('선택·변경 이력', history)

    # 이론 + 이론 적용 결과
    theory_accordions_html = _build_theory_accordions(report, detail, table)

    project = Path(__file__).resolve().parents[1]
    captured = datetime.now(timezone(timedelta(hours=9))).isoformat()
    sources = {}

    def source_path(stage, identifier):
        if stage.startswith('demand.'):
            base = identifier.split('+', 1)[0]
            module = (
                'wma3' if base in ('naive', 'sma3', 'wma3.fixed', 'wma3.recursive')
                else 'technical' if base in ('technical.trend', 'technical.rsi')
                else base if base in ('lightgbm', 'chronos2', 'timesfm')
                else None
            )
            if module is None:
                return []
            paths = ['model/demand/' + module + '.py', 'prove/benchmark.py', 'model/demand/exogenous.py']
            return paths
        if stage.startswith('production.'):
            seq = identifier.split(':')[-1]
            module = {
                'fcfs': 'dispatching',
                'lpt': 'dispatching',
                'spt': 'spt',
                'spt.machine1': 'spt',
                'spt.total': 'spt',
                'neh': 'neh',
                'local_search': 'local_search',
                'metaheuristic': 'metaheuristics',
                'annealing': 'metaheuristics',
                'ga': 'metaheuristics',
                'ils': 'metaheuristics',
            }.get(seq)
            paths = ['model/production/lot_sizing.py', 'model/production/makespan.py']
            if module:
                paths.append('model/production/' + module + '.py')
            if seq in ('local_search', 'metaheuristic', 'annealing', 'ga', 'ils'):
                paths.append('model/production/neh.py')
            return paths
        if stage == 'inventory':
            return [
                'model/inventory/mrp.py',
                'model/inventory/' + ('dynamic_lot' if identifier.startswith('ww.') else 'eoq_rop' if identifier.startswith(('eoq.', 'poq.', 'rop.')) else 'mrp') + '.py',
                'model/inventory/safety_stock.py',
            ]
        if stage == 'ordering':
            return ['model/ordering/' + ('ordering_optimization' if identifier == 'milp' else 'normal_emergency') + '.py'] + (
                ['model/production/lot_sizing.py'] if identifier == 'supply_replan' else []
            )
        if stage == 'discount':
            return ['model/discount/discount_optimization.py', 'model/discount/demend_response.py']
        return []

    def capture(path):
        if path in sources:
            return sources[path]
        file = project / path
        try:
            data = file.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            text = data.decode('utf-8')
        except (OSError, UnicodeError) as exc:
            sources[path] = {'id': '', 'body': '<p class="missing">소스 읽기 불가: ' + escape(str(exc)) + '</p>', 'text': '', 'digest': '', 'evidence': '읽기 실패'}
            return sources[path]
        key = 'code-' + str(len(sources) + 1)
        recorded = report.get('source_code_hashes', {}).get(path)
        evidence = '실행 기록 해시와 일치' if recorded == digest else '실행 기록 해시와 불일치' if recorded else '실행 당시 코드 해시 미기록 · 동일성 미검증'
        sources[path] = {'id': key, 'text': text, 'digest': digest, 'evidence': evidence}
        return sources[path]

    captured_kor = format_datetime_kor(captured)
    code_html = (
        '<p class="hint">선택한 단계별 알고리즘 설정 및 핵심 함수입니다. 생성 시각 '
        + escape(captured_kor)
        + '.</p>'
    )
    code_html += '<h3>단계별 선택 알고리즘 및 설정</h3>'
    for stage in STAGES:
        if stage not in report.get('decisions', {}).get('selected', {}):
            continue
        identifier = report['decisions']['selected'][stage]
        candidates = report.get('comparisons', {}).get(stage, [])
        chosen = next((c for c in candidates if c['id'] == identifier), {})
        settings = {
            k: chosen[k]
            for k in (
                'context_window', 'training_count', 'training_start', 'training_end', 'feature_groups',
                'anchor', 'horizon_including_bridge', 'input_hash', 'backend', 'context_selection',
                'rates', 'planning_start', 'planning_end', 'elasticity_assumption', 'response_model',
                'replanned', 'optimality_status', 'global_optimal', 'buffer', 'assumptions',
                'comparison_ordering_policy', 'solver_executed', 'optimal', 'method', 'scope',
                'metrics', 'baseline_profit', 'cost_delta', 'loss_risk', 'worst_tested_delta',
                'weights', 'coefficients', 'checkpoint', 'checkpoint_path', 'model_id',
                'model_id_or_path', 'weight_sha256',
            )
            if k in chosen
        }
        paths = list(dict.fromkeys(source_path(stage, identifier)))
        links = []
        for path in paths:
            item = capture(path)
            ev = ' <small class="muted">(' + escape(item['evidence']) + ' · SHA-256: <code>' + item['digest'] + '</code>)</small>' if item.get('digest') else ''
            links.append('<div class="source-link"><code>' + escape(path) + '</code>' + ev + '</div>')
        block = '<p><strong>' + escape(labeler(identifier)) + '</strong></p>' + ''.join(links)
        if settings:
            block += '<h4>실행 결과에 저장된 설정</h4><pre>' + escape(json.dumps(settings, ensure_ascii=False, indent=2)) + '</pre>'
        if stage.startswith('demand.') and paths:
            text = sources.get(paths[0], {}).get('text', '')
            try:
                function = next((node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == 'predict'), None)
                if function:
                    excerpt = '\n'.join(str(i + 1).rjust(4) + '  ' + line for i, line in enumerate(text.splitlines()) if function.lineno <= i + 1 <= function.end_lineno)
                    block += detail('현행 예측 함수 · 공식·가중치 적용 부분 확인', '<pre>' + escape(excerpt) + '</pre>')
            except SyntaxError:
                pass
        if stage.startswith('demand.') and identifier.split('+')[0] in ('chronos2', 'timesfm'):
            block += '<p class="muted">가중치 로딩 API와 기본 모델 ID는 아래 소스에서 확인할 수 있습니다. 실제 체크포인트 경로·가중치 해시·학습 가중치/회귀계수 값이 보고서에 없으면 해당 항목은 미기록입니다. 현재 코드를 읽어 그 값을 추정하지 않습니다.</p>'
        code_html += detail(STAGES.get(stage, stage) + ' · ' + identifier, block)
    if report.get('adopted_demand_settings'):
        code_html += detail('기록된 모델·외생변수 설정과 데이터 해시', '<pre>' + escape(json.dumps(report['adopted_demand_settings'], ensure_ascii=False, indent=2)) + '</pre>')
    if report.get('environment'):
        code_html += detail('실행 당시 기록된 Python·라이브러리 환경', '<pre>' + escape(json.dumps(report['environment'], ensure_ascii=False, indent=2)) + '</pre>')

    metrics = final.get('metrics', {})
    financial = [
        ('잔여 기간 예상 매출', metrics.get('revenue')),
        ('잔여 기간 예상 총비용', metrics.get('total_cost')),
        ('잔여 기간 예상 순이익', metrics.get('profit')),
        ('기준 계획 대비 예상 손익 변화', report.get('profit_comparison', {}).get('total_delta')),
        ('현재까지 관측 장부 순이익', report.get('observed_totals', {}).get('profit')),
        ('게임 종료 누적 예상 순이익', report.get('expected_round_profit')),
    ]
    reference = detail('손익 · 원', table(['항목', '금액'], ['<tr><th>' + escape(k) + '</th><td>' + escape(number(v)) + '</td></tr>' for k, v in financial]), 'profit')
    closing_today = next((r['closing'] for r in sim.get('daily', []) if r['date'] == today), {})
    closing_end = sim.get('closing_inventory', final.get('remaining_inventory', {}))
    reference += detail(
        '예상 재고 · 개',
        table(
            ['제품·자재', '원본 재고', '기준일 예상 마감', '종료 예상 잔여'],
            ['<tr><th>' + p + '</th>' + ''.join('<td>' + escape(number(d.get(p))) + '</td>' for d in (inventory, closing_today, closing_end)) + '</tr>' for p in ('P1', 'P2', 'M1', 'M2', 'M3')],
        ),
    )
    if safety_stock_html:
        reference += safety_stock_html
    forecasts = {}
    other, committed = [], []
    for i, r in sorted(indexed, key=lambda x: (x[1]['date'], x[1]['kind'], x[1]['target'])):
        if i in shown:
            continue
        if r['kind'] == 'demand_forecast':
            forecasts[(r['date'], r['target'])] = (i, r)
            continue
        if r['kind'] in ('committed_production', 'committed_order'):
            arr = format_datetime_kor(r.get('arrival')) if r.get('arrival') else '미제공'
            value = (
                escape(number(r['quantity'])) + '개 · ' + escape(number(r['jobs'])) + ' Jobs' + sequence(r['sequence'], False)
                if r['kind'] == 'committed_production'
                else escape(number(r['quantity'])) + '개 · ' + escape(r['mode']) + ' · 입고 ' + escape(arr)
            )
            committed.append('<tr><td>' + escape(format_datetime_kor(r['date'])) + '</td><td>' + escape(r['target']) + '</td><td>' + marked(i, r, value) + '</td></tr>')
            continue
        value = order_value(i, r) if r['kind'] == 'order' else rate_value(i, r) if r['kind'] == 'discount' else marked(i, r, escape(str(r)))
        other.append('<tr><td>' + escape(format_datetime_kor(r['date'])) + '</td><td>' + escape(KINDS.get(r['kind'], r['kind'])) + '</td><td>' + escape(r['target']) + '</td><td>' + value + '</td></tr>')
    first = min((d for d, p in forecasts), default=today)
    last = context.get('endgame_date') or max((d for d, p in forecasts), default=today)
    forecast_days = [str(date.fromisoformat(first) + timedelta(days=i)) for i in range(max(0, (date.fromisoformat(last) - date.fromisoformat(first)).days + 1))]
    metadata = report.get('calendar', {})
    closed = {d for d in forecast_days if date.fromisoformat(d).weekday() >= 5}
    closed.update(metadata.get('additional_holidays', []))
    if metadata.get('source', '').endswith('/XKRX') and forecast_days:
        try:
            from settings.time import MarketCalendar

            calendar = MarketCalendar(date.fromisoformat(first), date.fromisoformat(last))
            if calendar.source == metadata['source']:
                closed.update(d for d in forecast_days if not calendar.is_session(d))
        except (ImportError, ValueError):
            pass
    forecast_rows = []
    totals = {'P1': Decimal(0), 'P2': Decimal(0)}
    missing = {'P1': 0, 'P2': 0}
    counts = {'P1': 0, 'P2': 0}
    for day in forecast_days:
        cells = []
        for product in ('P1', 'P2'):
            entry = forecasts.get((day, product))
            quantity = entry[1]['quantity'] if entry else ''
            try:
                value = Decimal(quantity)
                if not value.is_finite():
                    raise InvalidOperation
            except InvalidOperation:
                value = None
            note = ' · 비거래일' if product == 'P1' and day in closed else ''
            if value is None:
                missing[product] += 1
                cell = '<span class="missing">미제공' + note + '</span>'
            else:
                totals[product] += value
                counts[product] += 1
                cell = plain(quantity) + ('<small>비거래일' + (' · 저장값 확인 필요' if value else '') + '</small>' if note else '')
            if entry:
                cell = marked(entry[0], entry[1], cell)
            cells.append('<td>' + cell + '</td>')
        forecast_rows.append('<tr data-forecast-date="' + day + '"><th>' + escape(format_datetime_kor(day)) + '</th>' + ''.join(cells) + '</tr>')
    total_cells = []
    for product in ('P1', 'P2'):
        total = escape(number(totals[product])) if counts[product] else '미제공'
        if missing[product]:
            total += '<small>미제공 ' + str(missing[product]) + '일 제외 · 부분 합계</small>'
        total_cells.append('<td>' + total + '</td>')
    if forecast_rows:
        forecast_rows.append('<tr class="forecast-total"><th>합계(개)</th>' + ''.join(total_cells) + '</tr>')
    selected = report.get('decisions', {}).get('selected', {})
    models = '<p class="hint">선택 모델 · ' + ' / '.join(
        p + ': ' + escape(labeler(selected['demand.' + p]) if 'demand.' + p in selected else '미선택') for p in ('P1', 'P2')
    ) + '</p>'
    forecast_html = models + '<div id="demand-forecast"><h3>수요예측 · 예상 수량</h3>' + table(['날짜', 'P1 예측 수요(개)', 'P2 예측 수요(개)'], forecast_rows) + '</div>'
    reference += detail('종료일까지 발주 할인 예상(긴급용)', table(['날짜', '구분', '제품·자재', '계획값'], other), 'future-plan')
    if committed:
        input_html += detail('기확정 기록 · 재입력 금지', table(['날짜', '제품·자재', '기록'], committed), 'committed-records')
    order_html = '<h3>현재 재고 · 개</h3>' + pairs([(p, number(inventory.get(p))) for p in ('P1', 'P2', 'M1', 'M2', 'M3')]) + (safety_stock_html or '') + order_html

    theory_html = (
        '<h3>이론 + 이론 적용 결과</h3><p class="hint">SCM 핵심 이론 모형(외생변수 모멘텀, Newsvendor/리스크 풀링, 정통 MRP 5대 표, EOQ/Q·P/4대 지표, Makespan 노무비/Endgame 2-Way)과 화이트박스 수식 감사 내역입니다.</p>'
        + (theory_accordions_html or '<p class="empty">이론 감사 내역 없음</p>')
        + '<div id="calculation-code">' + code_html + '</div>'
    )

    panels = [
        ('reference', '수요예측', '수요예측', forecast_html),
        ('order-schedule', '재고·발주', '재고·발주', order_html),
        ('production-schedule', '생산', '생산', production_html),
        ('discount-schedule', '할인', '할인', discount_html),
        ('strategies', '사용자 선택', '사용자 선택', strategy_html + reference),
        ('theory', '이론-코드', '이론-코드', theory_html),
        ('user-inputs', '원본 입력값', '원본 입력값', input_html),
    ]
    nav_items = []
    for i, (key, label, title, body) in enumerate(panels):
        if i == 4:
            nav_items.append('<span class="tab-divider" role="separator" aria-orientation="vertical"></span>')
        nav_items.append(
            '<button type="button" role="tab" id="tab-'
            + key
            + '" aria-controls="'
            + key
            + '" aria-selected="'
            + ('true' if i == 0 else 'false')
            + '" tabindex="'
            + ('0' if i == 0 else '-1')
            + '">'
            + label
            + '</button>'
        )
    nav = '<nav role="tablist" aria-label="게임 입력 보고서">' + ''.join(nav_items) + '</nav>'
    warning = ''
    if not ready:
        warning = '입력표 확인 사항: ' + str(report.get('state_error') or '계산 기준·원본 재고·제약 검증 결과를 확인하세요.')
    if report.get('snapshot_review'):
        review = report['snapshot_review']
        warning += ' 저장된 재고 기준일: ' + escape(format_datetime_kor(review['state_date'])) + ' / 실행 ' + escape(format_datetime_kor(review['requested_as_of'])) + ' · 이후 갱신된 재고·실적은 이 저장 파일에 포함되지 않습니다.'
    as_of_kor = format_datetime_kor(context.get('as_of', ''))
    snapshot_kor = format_datetime_kor(state.get('snapshot_date', ''))
    plan_tag = ' (턴어라운드)' if (suffix in ('_(턴어라운드)', '_turnaround') or turnaround_data) else ' (일반)' if suffix == '_(일반)' else ''
    turnaround_card_html = ''
    if turnaround_data:
        from result.turnaround import render_turnaround_card_html
        turnaround_card_html = render_turnaround_card_html(turnaround_data)
    elif suffix != '_(일반)':
        from result.turnaround import compute_bep_analysis, render_turnaround_card_html
        base_bep = report.get('bep_analysis')
        if not base_bep and final.get('simulation'):
            base_bep = compute_bep_analysis(sim, state, report.get('observed_totals'), final.get('orders', []))
        if base_bep:
            default_t_data = {
                'config': {'intensity_label': 'SCM 통합 손익 BEP 로드맵 및 흑자 회복 분석'},
                'final': final,
                'bep_analysis': base_bep,
            }
            turnaround_card_html = render_turnaround_card_html(default_t_data)

    header = (
        '<header><span class="eyebrow">IOG 4.0</span><h1>입력값 + 참고자료'
        + escape(plan_tag)
        + '</h1><p class="period">'
        + escape(format_datetime_kor(today))
        + ' ~ '
        + escape(format_datetime_kor(through))
        + '<span>(게임 종료: '
        + escape(format_datetime_kor(str(context.get('endgame_date', '미제공'))))
        + ')</span></p><p class="muted">계산 기준시각: '
        + escape(as_of_kor)
        + ' · 최종 사용자 입력 업데이트 일: '
        + escape(snapshot_kor)
        + '</p><p class="muted">저장된 최종 계획 · 수량: 개 · 할인 입력: 0~1 · 과거 확정 기록은 재입력하지 마세요.</p>'
        + ('<p class="warning">' + escape(warning) + '</p>' if warning else '')
        + '</header>'
    )
    css = '''*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#203143;font:15px/1.65 system-ui,sans-serif}main{max-width:1220px;width:100%;margin:0 auto;padding:24px 20px 24px}header{margin-bottom:20px}.eyebrow{font-size:13px;letter-spacing:.12em;color:#08766c;font-weight:700}h1{margin:3px 0 5px;font-size:30px;letter-spacing:-1px}.period{font-size:18px;font-weight:650;margin:0}.period span{font-size:13px;color:#667686;margin-left:18px;font-weight:400}.muted,.hint,small{color:#667686;font-size:13px}.muted{margin:6px 0}.warning{padding:12px 16px;background:#fff1d9;border-left:4px solid #d5a040;border-radius:5px;font-size:13px}nav{display:flex;gap:5px;border-bottom:1px solid #d5dde6;margin:20px 0 0;overflow-x:auto;position:sticky;top:0;z-index:10;background:#f3f5f8}.tab-divider{width:1px;height:20px;background:#cbd5e1;margin:auto 6px;align-self:center;flex-shrink:0}nav button{appearance:none;white-space:nowrap;background:transparent;border:0;border-bottom:3px solid transparent;padding:12px 20px;color:#627487;font:inherit;cursor:pointer}nav button[aria-selected="true"]{border-color:#08766c;color:#08766c;font-weight:700}.tab-panel{background:white;border:1px solid #dce3e9;border-top:0;border-radius:0 0 10px 10px;padding:22px;scroll-margin-top:58px}.tab-panel[hidden]{display:none}.tab-panel>*:last-child{margin-bottom:0}h2{margin:0 0 5px;font-size:20px}h3{font-size:16px;margin:24px 0 10px}h4{font-size:13px;margin:15px 0 5px}.hint{margin:0 0 20px;max-width:960px}.scroll{position:relative;overflow:auto;border:1px solid #e0e6ed;border-radius:7px;max-height:700px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;vertical-align:top;padding:13px 16px;border-bottom:1px solid #e5eaf0}thead th{background:#edf2f6;color:#53677b;font-size:12px;position:sticky;top:0;z-index:1;white-space:nowrap}tbody tr:last-child>th,tbody tr:last-child>td{border-bottom:0}tbody tr:nth-child(even){background:#fafbfd}tbody>tr>th{white-space:nowrap;font-size:13px;font-weight:600}tbody tr:hover{background:#f2f8f7}.value,.rate{font-variant-numeric:tabular-nums;color:#1e3446;font-size:17px;font-weight:650}.production-amount{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.production-amount>span{font-size:12px}.badge{display:inline-block;font-size:11px;background:#edf1f5;color:#53677b;padding:3px 8px;border-radius:4px;white-space:nowrap}.percent{font-size:12px;color:#667686;margin-left:10px}.record{position:relative}.record+.record{margin-top:12px;padding-top:10px;border-top:1px solid #e1e8ed}small{display:block}.empty{color:#8b96a2;font-size:12px;margin:0}.missing{font-size:12px;color:#a66318}.applied{opacity:.7}details{margin:14px 0;border:1px solid #dde5ec;border-radius:6px;background:white}summary{cursor:pointer;font-size:13px;font-weight:600;padding:10px 13px;color:#203143}summary:hover{background:#f7fafc}.detail-body{padding:4px 13px 14px}.record details{margin:8px 0 0;border-style:dashed;background:#fbfcfd}.record details .detail-body{padding-top:3px}.record summary{padding:6px 10px;font-size:12px}textarea{display:block;width:100%;min-width:240px;border:1px solid #c7d3dd;border-radius:5px;background:#f5f8fa;padding:10px;resize:vertical;font:13px/1.6 ui-monospace,monospace;word-break:break-all}.copy{margin-top:8px;background:#08766c;color:white;border:0;border-radius:5px;padding:8px 14px;cursor:pointer;font-size:12px}.copy:disabled{background:#a2adb7;cursor:not-allowed}#production-schedule table{min-width:680px}#production-schedule td{width:39%}#order-schedule table{min-width:790px}#discount-schedule table{min-width:780px}#discount-schedule .scroll{max-height:none}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 ui-monospace,monospace;margin:0;max-height:450px;overflow:auto}.formula-box{background:#f0f7f6;border-left:4px solid #08766c;padding:10px 14px;margin:8px 0 14px;border-radius:4px;color:#143d38;font-weight:600}.theory-card{background:#ffffff;border:1px solid #dce4eb;border-radius:8px;padding:18px 20px;margin-bottom:18px;box-shadow:0 1px 3px rgba(0,0,0,0.04)}.theory-section{margin-bottom:16px}.theory-section:last-child{margin-bottom:0}.theory-tag{display:inline-block;font-size:12px;font-weight:700;padding:3px 10px;border-radius:4px;margin-bottom:8px}.tag-reason{background:#e8f4f8;color:#0b6678;border-left:3px solid #0b6678}.tag-concept{background:#f0f8ed;color:#2e7d32;border-left:3px solid #2e7d32}.tag-math{background:#fdf6e7;color:#b26a00;border-left:3px solid #b26a00}.tag-code{background:#f3f0f9;color:#5e35b1;border-left:3px solid #5e35b1}.theory-content{font-size:13.5px;line-height:1.65;color:#2c3e50}.theory-content p{margin:4px 0 8px}.theory-content ul{margin:4px 0 8px;padding-left:20px}.theory-content li{margin-bottom:4px}.source-link{display:block;color:#08766c;font:12px/1.8 ui-monospace,monospace;overflow-wrap:anywhere}.source-code{background:#f5f8fa;border:1px solid #e0e6ed;padding:12px 0;max-height:550px;white-space:pre;overflow:auto;font-size:12px}.code-line{display:block;min-height:18px}.line-number{display:inline-block;width:55px;margin-right:16px;padding-right:10px;text-align:right;color:#8b99a7;user-select:none;border-right:1px solid #dce4eb}code{overflow-wrap:anywhere}.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}footer{margin-top:20px;padding-top:12px;border-top:1px solid #d5dde6;color:#84909d;font-size:12px;text-align:center}footer p{margin:4px 0}#copy-status{position:fixed;right:20px;bottom:18px;background:#203143;color:white;padding:9px 15px;border-radius:6px;font-size:13px}#copy-status:empty{display:none}@media(max-width:680px){main{padding:16px 10px}h1{font-size:26px}.period{font-size:15px}.period span{display:block;margin:0}nav button{padding:10px 13px;font-size:13px}.tab-panel{padding:16px 10px}th,td{padding:11px 12px}}@media print{nav,button,#copy-status{display:none!important}.tab-panel[hidden]{display:block}.tab-panel{border:0;padding:12px 0}.scroll,pre{max-height:none;overflow:visible}thead th{position:static}}'''
    script = '''const tabs=[...document.querySelectorAll('[role="tab"]')];function activate(id,focus=false){const chosen=tabs.find(t=>t.getAttribute('aria-controls')===id);if(!chosen)return;for(const tab of tabs){const on=tab===chosen;tab.setAttribute('aria-selected',String(on));tab.tabIndex=on?0:-1;document.getElementById(tab.getAttribute('aria-controls')).hidden=!on}if(focus)chosen.focus()}for(const tab of tabs){tab.addEventListener('click',()=>{const id=tab.getAttribute('aria-controls');activate(id);history.replaceState(null,'','#'+id);window.scrollTo({top:0,behavior:'instant'})});tab.addEventListener('keydown',event=>{let i=tabs.indexOf(tab);if(event.key==='ArrowRight')i=(i+1)%tabs.length;else if(event.key==='ArrowLeft')i=(i-1+tabs.length)%tabs.length;else if(event.key==='Home')i=0;else if(event.key==='End')i=tabs.length-1;else return;event.preventDefault();activate(tabs[i].getAttribute('aria-controls'),true);window.scrollTo({top:0,behavior:'instant'})})}function revealHash(){const target=document.getElementById(location.hash.slice(1));if(!target)return;const panel=target.closest('.tab-panel');if(panel)activate(panel.id);if(target.tagName==='DETAILS')target.open=true}revealHash();window.addEventListener('hashchange',revealHash);document.querySelectorAll('.source-link').forEach(link=>link.addEventListener('click',()=>{const target=document.querySelector(link.getAttribute('href'));if(target)target.open=true}));document.addEventListener('click',async event=>{const button=event.target.closest('button[data-copy]');if(!button||button.disabled)return;const field=document.getElementById(button.dataset.copy);let ok=false;try{if(navigator.clipboard){await navigator.clipboard.writeText(field.value);ok=true}}catch(error){}if(!ok){field.focus();field.select();field.setSelectionRange(0,field.value.length);try{ok=document.execCommand('copy')}catch(error){}}const status=document.getElementById('copy-status');status.textContent=ok?'생산 순서를 복사했습니다':'선택된 JobID 순서를 직접 복사하세요.';setTimeout(()=>status.textContent='',3500)});'''
    document = (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>IOG 4.0 게임 입력 · '
        + escape(today)
        + escape(plan_tag)
        + '</title><link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/katex.min.css"><script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/katex.min.js"></script><script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.8/dist/contrib/auto-render.min.js" onload="renderMathInElement(document.body,{delimiters:[{left:\'$$\',right:\'$$\',display:true},{left:\'\\\\(\',right:\'\\\\)\',display:false},{left:\'$\',right:\'$\',display:false}]});"></script><style>'
        + css
        + '</style></head><body><main>'
        + header
        + (turnaround_card_html or '')
        + nav
        + ''.join(panel(key, title, body, i == 0) for i, (key, label, title, body) in enumerate(panels))
        + '<footer><p>made by kgu-kmsb07 (IOG 4.0 Turnaround Edition)</p></footer></main><div id="copy-status" role="status" aria-live="polite"></div><script>'
        + script
        + '</script></body></html>'
    )
    path = directory / f'manual_instructions{suffix}.html'
    path.write_text(document, encoding='utf-8')
    return path


def open_manual_report(path):
    """생성된 HTML 리포트를 데스크톱 브라우저에서 연다."""
    path = Path(path).resolve()
    try:
        if os.environ.get('WSL_DISTRO_NAME'):
            launcher = shutil.which('wslview')
            if launcher:
                subprocess.Popen([launcher, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            explorer = shutil.which('explorer.exe')
            if not explorer and Path('/mnt/c/Windows/explorer.exe').is_file():
                explorer = '/mnt/c/Windows/explorer.exe'
            if explorer and shutil.which('wslpath'):
                converted = subprocess.run(['wslpath', '-w', str(path)], capture_output=True, text=True, check=True, timeout=3).stdout.strip()
                subprocess.Popen([explorer, converted], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
        if sys.platform.startswith('linux') and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY') or os.environ.get('BROWSER')):
            return False
        return bool(webbrowser.open(path.as_uri()))
    except Exception:
        return False
