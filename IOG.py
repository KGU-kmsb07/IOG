"""IOG 4.2 화이트박스 파이프라인
"""

import argparse
from copy import deepcopy
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter
from uuid import uuid4

from Lib_installer import configure_runtime, inspect as inspect_environment
configure_runtime()

from model.demand.exogenous import audit_exogenous_summary, fetch_sources, verify_network_connection
from model.discount import discount_optimization
from model.endgame import endgame_optimization
from model.inventory import eoq_rop, mrp, safety_stock
from model.ordering import normal_emergency
from model.production import lot_sizing
from model.production.makespan import load_tables
from prove import benchmark, prove_robustness, prove_simulator
from prove.market_fetcher import load_auto_market
from prove.prove_validator import audit_market_csv, fetch_coinbase, load_market, load_state, read_holidays, reference_observations
from result.profit import MATERIALS, PRODUCTS, load_rules
from result.simulation import decision_signature, production_changes, simulate
from settings.time import KST, MarketCalendar, build_context, date_range, parse_as_of, parse_date


PROJECT_ROOT = Path(__file__).resolve().parent

STAGES = ('demand.P1', 'demand.P2', 'inventory', 'ordering', 'production.P1', 'production.P2', 'discount', 'endgame')
DEPENDENTS = {
    'demand.P1': STAGES[2:],
    'demand.P2': STAGES[2:],
    'inventory': STAGES[3:],
    'ordering': STAGES[4:],
    'production.P1': ('production.P2', 'discount', 'endgame'),
    'production.P2': ('discount', 'endgame'),
    'discount': ('endgame',),
    'endgame': (),
}


def print_box(title: str, lines: list[str], width: int = 70) -> None:
    """터미널에 폰트/인코딩에 구애받지 않고 절대 깨지지 않는 깔끔한 블록을 출력한다."""
    sep = '=' * 70
    print(f'\n{sep}')
    print(f'▶ {title}')
    print('-' * 70)
    for line in lines:
        print(f'  {line}')
    print(f'{sep}', flush=True)


def ensure_network_alive(enforce: bool = True) -> None:
    """단계 전환마다 네트워크 상태를 점검하며, 끊김 감지 시 즉시 안내 후 종료한다."""
    if not enforce:
        return
    try:
        verify_network_connection(timeout=3.0)
    except Exception:
        print('\n<<네트워크 미연결로 인한 fallback. 다시 시도하세요>>', flush=True)
        sys.exit(1)


def _prompt_numeric_choice(interactive: bool, prompt_text: str, valid_numbers: tuple[int, ...] = (1, 2), default: int = 1) -> int:
    """모든 사용자 입력을 1부터 시작하는 숫자(1, 2...)로 통일하여 입력받는다 (Enter = 기본 추천값)."""
    if not interactive:
        return default
    valid_strs = {str(n): n for n in valid_numbers}
    while True:
        try:
            raw = input(prompt_text).strip()
        except (EOFError, KeyboardInterrupt):
            return default
        if not raw:
            return default
        if raw in valid_strs:
            return valid_strs[raw]
        print(f'  [입력 오류] 선택 가능한 번호({", ".join(map(str, valid_numbers))})를 입력하거나 Enter={default}번 (추천)을 누르세요.')


def prompt_lookup_months(interactive: bool, default_months: int = 12) -> tuple[int, int]:
    """사용자로부터 수요예측 조회 기간(개월 수, 정수)을 입력받아 일수(months * 30)로 변환한다."""
    if not interactive:
        return default_months, default_months * 30
    while True:
        try:
            raw = input(f'\n▶ [수요예측] 조회 기간(개월 수, 1 이상 정수 입력 / Enter={default_months}개월 (추천)): ').strip()
        except EOFError:
            return default_months, default_months * 30
        if not raw:
            return default_months, default_months * 30
        if raw.isdigit() and int(raw) >= 1:
            months = int(raw)
            return months, months * 30
        print('  [입력 오류] 1 이상의 정수(개월 수)를 입력하세요. (예: 3, 6, 12)')


def demand_profile_paths():
    stable = PROJECT_ROOT / 'settings/demand_profile.json'
    plan_path = stable if stable.exists() else PROJECT_ROOT / 'outputs/beta_holdout_audit/frozen_plan.json'
    try:
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        plan = {}
    return plan_path, plan, PROJECT_ROOT / plan.get('recovery_report_path', 'outputs/beta_features/final/result.json')


def refresh_exogenous_cache(as_of):
    """Refresh public data with existing fetcher; retain usable cached sources on failure."""
    path = PROJECT_ROOT / 'outputs/beta_features/exogenous.json'
    try:
        cached = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        cached = {'sources': {}}
    now = datetime.now(KST)
    cutoff = parse_as_of(as_of)
    if cutoff.date() != now.date():
        return dict(
            status='historical_cache',
            reason='오늘과 다른 기준일: 캐시 가용 시각 필터 적용',
            retrieved_at=cached.get('retrieved_at'),
        )
    print('외생변수 자동 갱신: 공식 API 조회 중 (실패 시 기존 유효 자료 보존)', flush=True)
    from model.demand.exogenous import fetch_sources
    with tempfile.TemporaryDirectory(prefix='iog_external_') as folder:
        try:
            new = fetch_sources(Path(folder) / 'data.json', start=cached.get('start', '2020-01-01'), end=str(cutoff.date()))
        except Exception as exc:
            new = {'sources': {}, 'end': str(cutoff.date()), 'refresh_error': str(exc)}
    failures = {'refresh': new['refresh_error']} if new.get('refresh_error') else {}
    for name, source in new.get('sources', {}).items():
        if source.get('status') != 'downloaded' or not source.get('observations'):
            failures[name] = source.get('error', 'no observations')
            if cached.get('sources', {}).get(name, {}).get('observations'):
                new['sources'][name] = dict(cached['sources'][name], refresh_error=failures[name])
    if not new.get('sources'):
        new.update(sources=cached.get('sources', {}))
    new.update(
        last_refresh_attempt_at=now.isoformat(),
        refresh_failures=failures,
        retrieved_at=now.isoformat() if any(s.get('status') == 'downloaded' and not s.get('refresh_error') for s in new['sources'].values()) else cached.get('retrieved_at'),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.refresh.json')
    temporary.write_text(json.dumps(new, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)
    print('외생변수 수집 시각: ' + str(new['retrieved_at']) + ' / 실패·기존 캐시 사용: ' + str(failures), flush=True)
    return dict(
        status='refreshed' if not failures and not new.get('refresh_error') else 'partial_or_failed',
        retrieved_at=new['retrieved_at'],
        failures=failures,
        error=new.get('refresh_error'),
    )


def adopted_demand_settings(as_of):
    """Load frozen beta choices and their existing scores, without reselecting variables."""
    plan_path, plan, report_path = demand_profile_paths()
    data_path = PROJECT_ROOT / 'outputs/beta_features/exogenous.json'
    missing = []
    saved = None
    models = {}
    scores = {}
    try:
        raw = report_path.read_bytes()
        expected = plan.get('recovery_report_sha256', plan.get('existing_selection_report_sha256'))
        if hashlib.sha256(raw).hexdigest() != expected:
            missing.append('선정 보고서 해시 불일치: 순위 점수만 사용 중단; 모델 실행·채택 변수 유지')
        else:
            saved = json.loads(raw)
    except FileNotFoundError:
        missing.append('과거 성적 파일 없음: 실제 추론은 계속하며 점수를 만들지 않습니다')
    selection_available = bool(plan) and parse_as_of(plan['created_at']) <= parse_as_of(as_of)
    score_available = not plan.get('recovery_generated_at') or parse_as_of(plan['recovery_generated_at']) <= parse_as_of(as_of)
    for p in PRODUCTS:
        retained = [entry['retained_model'] for entry in plan['selections'][p].values()] if selection_available else []
        models[p] = list(dict.fromkeys([*benchmark.DEMAND_IDS, *retained]))
        if saved and selection_available and score_available and parse_as_of(saved['as_of']) <= parse_as_of(as_of):
            score = deepcopy(saved['results'][p])
            score['models'] = {m: v for m, v in score['models'].items() if m in models[p]}
            score['records'] = [r for r in score['records'] if r['model'] in models[p]]
            eligible = [m for m, v in score['models'].items() if v['eligible_for_ranking'] and v['validation']['MAE'] is not None]
            score['recommended'] = min(eligible, key=lambda m: (score['models'][m]['validation']['MAE'], m)) if eligible else None
            score.update(
                status='regenerated_fixed_profile_scores' if plan.get('recovery_report_path') else 'reused_frozen_selection_scores',
                score_source=str(report_path),
                score_as_of=saved['as_of'],
                evaluation_role='historical model-selection scores; not a fresh backtest',
            )
            scores[p] = score
        elif selection_available or not plan:
            scores[p] = dict(
                status='unavailable',
                models={},
                records=[],
                recommended=None,
                reason='검증 성적 미확보; 모델 추론/사용자 선택은 가능',
            )
    if not selection_available:
        missing.append('채택 설정 없음 또는 as-of 당시 미확정: ' + plan.get('created_at', 'not provided'))
    try:
        data = json.loads(data_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        data = {'sources': {}}
        missing.append('외생변수 캐시 읽기 실패: ' + str(exc) + ' / 해당 변수 없는 모델은 계속 실행')
    metadata = dict(
        automatic=True,
        applied=selection_available,
        selection_known_at=plan.get('created_at'),
        selection_source=str(plan_path),
        score_source=str(report_path),
        data_source=str(data_path),
        models=models,
        retained={p: {family: entry['retained_model'] for family, entry in plan['selections'][p].items()} if selection_available else {} for p in PRODUCTS},
        data_sha256=hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
        missing=missing,
        publication_vintages_verified=False,
    )
    return {'adopted_models': models, 'exogenous_data': data}, scores, metadata


def compare_operational_demand(observations, product, as_of, start, end, calendar, **options):
    models = options.get('adopted_models', {}).get(product)
    if models is None:
        return benchmark.compare_demand(observations, product, as_of, start, end, calendar, **options)
    return [benchmark.predict_candidate(m, observations, product, as_of, start, end, calendar, **options) for m in models]


def editable_planning_state(state):
    result = deepcopy(state)
    editable = [
        r for r in result.get('production', [])
        if r.get('editable') is True and r.get('status') == 'Planned' and r['date'] >= result['date']
    ]
    result['replaced_future_production'] = editable
    result['production'] = [r for r in result.get('production', []) if r not in editable]
    return result


def state_planning_context(context, state, *, next_week=True):
    day = parse_date(state.get('system_date') or state['date'])
    if day == context.as_of.date():
        return context, None
    review = {
        'requested_as_of': context.as_of.isoformat(),
        'state_date': str(day),
        'forecast_as_of': context.as_of.isoformat(),
        'basis': 'stale_inventory; current_decision_clock_preserved',
    }
    return context, review


def strategy_label(identifier):
    """표준 한·영 병기 라벨러 (불필요한 영문 중복 제거 및 정식 규칙명 적용)."""
    descriptions = {
        'naive': '직전 값 유지·비교 기준',
        'sma3': '3일 단순이동평균',
        'wma3.fixed': '3일 가중이동평균·고정',
        'wma3.recursive': '3일 가중이동평균 · 재귀형',
        'technical.trend': '기술지표 · 추세추종형',
        'technical.rsi': '기술지표 · 평균회귀형',
        'technical.macd': '기술지표 · 모멘텀형',
        'technical.bollinger': '기술지표 · 변동성밴드형',
        'lightgbm': '경사 부스팅 시계열 회귀',
        'chronos2': 'Amazon 사전학습 파운데이션 예측',
        'timesfm': 'Google 사전학습 파운데이션 예측',
        'daily': '매일 생산',
        'cycle3': '3일 주기 묶음 생산',
        'weekly': '주간 묶음 생산',
        'dynamic': '묶음 생산',
        'spt': 'SPT(최단처리규칙)',
        'spt.total': 'SPT(최단처리규칙)',
        'spt.machine1': '첫 공정 SPT(최단처리규칙)',
        'neh': 'NEH(NEH 휴리스틱)',
        'local_search': 'LS(지역탐색)',
        'metaheuristic': 'SA(모의담금질)',
        'annealing': 'SA(모의담금질)',
        'ga': 'GA(유전알고리즘)',
        'ils': 'ILS(반복지역탐색)',
        'fcfs': 'FCFS(선착순규칙)',
        'lpt': 'LPT(최장처리규칙)',
        'edd': 'EDD(최소납기규칙)',
        'eoq.none': '경제적 주문량 · 안전재고 미적용',
        'eoq.newsvendor': '경제적 주문량 + 뉴스벤더 안전재고',
        'lfl.none': '순소요량 발주 · 안전재고 미적용',
        'lfl.newsvendor': '순소요량 발주 + 뉴스벤더 안전재고',
        'poq.none': '주기발주량 · 안전재고 미적용',
        'poq.newsvendor': '주기발주량 + 뉴스벤더 안전재고',
        'ww.none': '와그너-휘틴 동적계획법 · 안전재고 미적용',
        'ww.newsvendor': '와그너-휘틴 동적계획법 + 뉴스벤더 안전재고',
        'lfl': '순소요량 발주',
        'eoq': '경제적 주문량',
        'poq': '주기발주량',
        'ww': '와그너-휘틴 동적계획법',
        'none': '안전재고 미적용',
        'ratio': '비율 안전재고',
        'newsvendor': '뉴스벤더 안전재고',
        'normal': '정규분포 안전재고',
        'normal_service_level': '정규분포 서비스수준 안전재고',
        'normal_only': '긴급주문 비허용',
        'mixed': '한 번에 주문 · 리드타임 역산 일괄 조달',
        'urgent_m2': 'M2 긴급발주 우선',
        'milp': '혼합 정수 선형 계획법',
        'milp.procurement': '혼합 정수 선형 계획법 발주 최적화',
        'supply_replan': '한 번에 주문 · 자재 수급 연동 일괄 조달',
        'staggered': '분할 주문 · 도착일 분산 분할 조달',
        'keep': 'Endgame 비활성화 (기존 생산·발주 유지)',
        'endgame_profit_max': 'Endgame 활성화 (종료 8일 전 잔여자재 소진 · 신규발주 차단)',
        'no_new_orders': 'Endgame 활성화 (신규 발주 중단 · 잔여자재 소진)',
        'sell_inventory': 'Endgame 활성화 (추가 생산 중단 · 완제품만 판매)',
        'terminal_replan': 'Endgame 비활성화 (종료일 기준 전체 재계획)',
        'fx': '환율(USD/KRW)',
        'calendar': '요일·월 달력 특징',
        'funding': '펀딩비(Funding Rate)',
        'volume': '거래량(BTC Volume)',
        'nasdaq': '나스닥 지수(NASDAQ)',
        'semiconductor': '반도체 지수(SOX)',
        'vix': '변동성 지수(VIX)',
        'drop_dispersion': '분산 특징 제외',
    }
    base, _, variants = identifier.partition('+')
    if base == 'none':
        description = '할인 미적용 (0.00)'
    elif base in descriptions:
        description = descriptions[base]
    elif ':' in base:
        description = ' : '.join(descriptions.get(part, part) for part in base.split(':'))
    elif base.split('.')[0] in ('lfl', 'eoq', 'poq', 'rop', 'ww'):
        description = ' / '.join(descriptions.get(part, part) for part in base.split('.'))
    elif base.startswith('schedule.endgame_zero_clearance.'):
        description = '최적 할인 적용 · Endgame 기말 재고 0(오링) 소진' + (' (생산재조정)' if base.endswith('.replan') else ' (기본 계획 유지)')
    elif base.startswith('schedule.'):
        description = '최적 할인 적용 · 스케줄 자동 최적화' + (' (생산재조정)' if base.endswith('.replan') else ' (기본 계획 유지)')
    elif base.startswith('ordering.'):
        description = '선택 발주 방식 재계산 · ' + descriptions.get(base.split('.', 1)[1], base)
    elif base.startswith('continuous.'):
        description = '할인율 탐색 · ' + ('생산·발주 재조정' if base.endswith('.replan') else '기본 생산·발주 유지')
    elif base.startswith('policy.'):
        description = 'P1·P2 생산정책 조합 탐색'
    else:
        description = descriptions.get(base)
    if variants:
        description = (description or base) + ' + ' + ', '.join(descriptions.get(v, v) for v in variants.split(','))
    return f'{description} ({identifier})' if description else identifier


class Decisions:
    """사용자 단계별 전략 선택 및 의존성 재계산 관리자."""

    def __init__(self, previous=None, interactive=False):
        previous = previous or {}
        self.selected = deepcopy(previous.get('selected', {}))
        self.history = deepcopy(previous.get('history', []))
        self.interactive = interactive
        self.preview = {}
        for stage in ('demand.P1', 'demand.P2'):
            if self.selected.get(stage) == 'naive':
                invalidated = {k: self.selected.pop(k) for k in (stage, *DEPENDENTS[stage]) if k in self.selected}
                self.history.append({'event': 'baseline_selection_removed', 'stage': stage, 'invalidated': invalidated})

    def change(self, stage, identifier, actor='user_cli'):
        if stage.startswith('demand.') and identifier == 'naive':
            raise ValueError('Naive(직전 값 유지)는 평가 기준 전용이며 실전 선택할 수 없습니다.')
        if stage not in STAGES:
            raise ValueError(f'알 수 없는 단계: {stage}')
        previous = self.selected.get(stage)
        if previous == identifier:
            return
        invalidated = {k: self.selected.pop(k) for k in DEPENDENTS[stage] if k in self.selected}
        self.selected[stage] = identifier
        self.history.append({
            'at': datetime.now(KST).isoformat(),
            'stage': stage,
            'previous': previous,
            'selected': identifier,
            'invalidated': invalidated,
            'actor': actor,
        })

    def choose(self, stage, candidates, recommended=None):
        automatic = {
            c['id']: c
            for c in candidates
            if c.get('selectable')
            and not (
                stage.startswith('demand.')
                and (
                    c['id'] == 'naive'
                    or c.get('backtest', {}).get('eligible_for_ranking') is False
                    or ('backtest' in c and not isinstance(c.get('metrics', {}).get('MAE'), (int, float)))
                )
            )
        }
        if recommended not in automatic:
            recommended = None
        metric_key = (
            'MAE' if stage.startswith('demand.')
            else ('profit' if any(c.get('comparison_simulation') for c in candidates) else 'production_fg_shortage_cost')
            if stage.startswith('production.')
            else 'profit'
        )
        maximize = metric_key == 'profit'

        def tie_key(c):
            m = c.get('metrics', {})
            if stage.startswith('demand.'):
                v1, v2 = m.get('RMSE'), m.get('WAPE')
                return (
                    v1 if isinstance(v1, (int, float)) and math.isfinite(v1) else math.inf,
                    v2 if isinstance(v2, (int, float)) and math.isfinite(v2) else math.inf,
                )
            if stage in ('inventory', 'ordering'):
                return (int(m.get('new_order_loss_days', 0)), float(m.get('max_daily_order_pay', 0.0)))
            if stage.startswith('production.'):
                ms = m.get('makespan_sum')
                return (ms if isinstance(ms, (int, float)) and math.isfinite(ms) else math.inf,)
            if stage in ('discount', 'endgame'):
                rem = c.get('remaining_inventory')
                return (sum(rem.values()) if isinstance(rem, dict) else 0,)
            return ()

        def order_key(c):
            value = c.get('metrics', {}).get(metric_key)
            scored = isinstance(value, (int, float)) and math.isfinite(value)
            if stage.startswith('demand.') and c['id'] == 'naive':
                group = 4
            elif not c.get('selectable'):
                group = 3
            elif not scored or c.get('comparison_feasible') is False or c.get('backtest', {}).get('eligible_for_ranking') is False:
                group = 2
            elif stage in ('discount', 'endgame') and c.get('recommendable') is False:
                group = 1
            else:
                group = 0
            primary = (-value if maximize else value) if scored else math.inf
            return (group, primary, tie_key(c), c['id'])

        candidates = sorted(candidates, key=order_key)
        grouped = stage.startswith('production.') and any(':' in c['id'] for c in candidates)
        display = candidates
        if grouped:
            groups = {}
            for candidate in candidates:
                if ':' in candidate['id']:
                    groups.setdefault(candidate['id'].split(':')[1], candidate)
            display = sorted(groups.values(), key=order_key)
            print('로트 정책 4개는 내부 비교합니다. 순서 알고리즘 번호를 선택하면 같은 알고리즘의 로트를 검토할 수 있습니다.')

        top_eligible = [c for c in display if order_key(c)[0] == 0 and c['id'] in automatic]
        if top_eligible:
            if recommended in [c['id'] for c in top_eligible]:
                rec_cand = next(c for c in top_eligible if c['id'] == recommended)
                if display[0] is not rec_cand:
                    display.remove(rec_cand)
                    display.insert(0, rec_cand)
            else:
                recommended = top_eligible[0]['id']

        if stage.startswith('demand.'):
            criteria_desc = '검증 MAE 낮은 순 → RMSE 낮은 순 → WAPE 낮은 순'
        elif stage in ('inventory', 'ordering'):
            criteria_desc = '예상 순이익(profit) 높은 순 → 입고일 적자 일수 적은 순 → 1일 최대 결제액 낮은 순'
        elif stage.startswith('production.'):
            criteria_desc = (
                '예상 순이익(profit) 높은 순 → 총 작업시간(Makespan) 짧은 순'
                if maximize else '생산·결품비용(production_fg_shortage_cost) 낮은 순 → 총 작업시간(Makespan) 짧은 순'
            )
        elif stage == 'discount':
            criteria_desc = '예상 순이익(profit) 높은 순 (무반응 손실 위험 후보 후순위)'
        elif stage == 'endgame':
            criteria_desc = '예상 순이익(profit) 높은 순 → 기말 잔여재고 적은 순'
        else:
            criteria_desc = f"{metric_key} {'높은 순' if maximize else '낮은 순'}"

        print(f'\n[{stage}]')
        print(
            f"후보 {len(candidates)}개 / 선택 가능 {sum(bool(c.get('selectable') and c['id'] != 'naive') for c in candidates)}개 / "
            f"비교 기준: {criteria_desc}"
        )
        numbered = {str(i): c['id'] for i, c in enumerate(display, 1)}
        for i, c in enumerate(display, 1):
            metric = c.get('metrics', {})
            key = metric_key
            value = f'{key}={metric[key]:,.3f}' if isinstance(metric.get(key), (int, float)) else c.get('reason', '')
            limited_reason = (
                '기준 계획 검증 미통과' if c.get('comparison_feasible') is False
                else '과거 검증 표본 부족' if c.get('backtest', {}).get('eligible_for_ranking') is False
                else '순위 점수 없음'
            )
            rank_label = f'{i}등' if order_key(c)[0] == 0 else {1: '손실 위험·비추천', 2: limited_reason, 3: '선택 불가', 4: '비교 기준·선택 제외'}[order_key(c)[0]]
            base_label = strategy_label(c['id'])
            label = f'{base_label} (추천)' if c['id'] == recommended else base_label
            state_label = {
                'available': '실행 가능',
                'feasible': '실행 가능',
                'repaired': '재계획 완료',
                'scenario_only': '실행 가능',
                'unavailable': '평가 불가',
                'infeasible': '실행 불가',
                'failed': '실행 실패',
                'timeout': '시간 제한',
                'insufficient_data': '입력 부족',
            }
            status = '평가 기준 전용' if stage.startswith('demand.') and c['id'] == 'naive' else state_label.get(c.get('feasibility_status', c['status']), c['status'])
            print(f'  {i:>2}. [{rank_label}] {label:<46} {status:<14} {value}')
            if c.get('production') is not None:
                rows = c['production']
                cmax_total = sum(r.get('makespan', 0) for r in rows)
                duration = f'{cmax_total:,.0f} Units ({cmax_total // 100:,}시간)' if all('makespan' in r for r in rows) else '미평가'
                print(f"      생산 {sum(r['jobs'] for r in rows):,} Jobs / {len(rows)}건 / Makespan 합계 {duration}")
            display_orders = c.get('orders')
            if display_orders is None and isinstance(c.get('comparison_order_plan'), dict):
                display_orders = c['comparison_order_plan'].get('orders')
            if display_orders is not None:
                pay_info = ''
                if 'max_daily_order_pay' in metric and display_orders:
                    loss_d = metric.get('new_order_loss_days', 0)
                    cash_tag = '일일 흑자 유지' if loss_d == 0 else f'입고일 적자 {loss_d}일'
                    pay_info = f" / 1일 최대 결제액 {metric['max_daily_order_pay']:,.0f}원 ({cash_tag})"
                print(f"      신규 발주 {len(display_orders)}건 / 총 {sum(o['quantity'] for o in display_orders):,}개{pay_info}")
            if 'profit' in metric:
                print(f"      예상 매출 {metric.get('revenue', 0):,.0f}원 / 비용 {metric.get('total_cost', 0):,.0f}원 / 순이익 {metric['profit']:,.0f}원")
            if c.get('identical_plan_as'):
                print('      실제 생산·발주·할인 결정 동일: ' + strategy_label(c['identical_plan_as']))
            if stage == 'ordering':
                from result.manual_report import ordering_result_label
                print('      발주 계산: ' + ordering_result_label(c))
            if stage.startswith('demand.'):
                extra = [
                    f'{k}={metric[k]:,.3f}'
                    for k in ('RMSE', 'WAPE', 'Bias', 'direction_accuracy')
                    if isinstance(metric.get(k), (int, float))
                ]
                if extra:
                    print('      ' + ' / '.join(extra) + ' (WAPE·direction_accuracy: %)')
            if not c.get('selectable') and c.get('reason') and value != c['reason']:
                print('      선택 제한 사유: ' + str(c['reason']))

        valid = {c['id']: c for c in candidates if c.get('selectable') and not (stage.startswith('demand.') and c['id'] == 'naive')}
        identifier = self.selected.get(stage)
        if identifier is not None and identifier not in valid:
            raise ValueError(f'{stage}={identifier}: 선택 불가; 비교표의 사유 확인')
        if self.interactive and identifier is None and valid:
            while True:
                rec_number = next((n for n, name in numbered.items() if name == recommended), '1')
                rec_hint = f' / Enter={rec_number}번 (추천)' if recommended in valid else ''
                try:
                    if stage == 'discount':
                        answer = input(f'▶ {stage} 전략 선택 (번호 1~{len(numbered)} / 예(할인 적용)·아니요(미적용){rec_hint}): ').strip()
                    else:
                        answer = input(f'▶ {stage} 전략 선택 (번호 1~{len(numbered)} 입력{rec_hint}): ').strip()
                except EOFError:
                    print('입력 종료: 추천은 비교 미리보기로만 유지하며 사용자 선택으로 확정하지 않습니다.')
                    break
                if not answer:
                    chosen_id = recommended if recommended in automatic else next((c['id'] for c in candidates if c['id'] in automatic), None)
                    if chosen_id:
                        self.change(stage, chosen_id, 'user_interactive_default')
                        identifier = chosen_id
                    elif stage.startswith('demand.'):
                        print('실전 추천 가능한 모델이 없습니다. Naive로 자동 대체하지 않습니다.')
                    break
                if stage == 'discount':
                    if answer.lower() in ('y', 'yes', '예', '네', 'true'):
                        pos_id = next((c['id'] for c in candidates if c['id'] != 'none' and c['id'] in valid), None)
                        if pos_id:
                            answer = pos_id
                    elif answer.lower() in ('n', 'no', '아니오', '아니요', 'false'):
                        if 'none' in valid:
                            answer = 'none'
                selected_number = answer in numbered
                answer = numbered.get(answer, answer)
                if grouped and selected_number and answer in valid:
                    sequencer = answer.split(':')[1]
                    lots = [c for c in candidates if c['id'].endswith(':' + sequencer)]
                    for n, row in enumerate(lots, 1):
                        print(f"      {n}. {strategy_label(row['id'])} / " +
                              (f"예상 순이익 {row['metrics'].get('profit', 0):,.0f}원" if row.get('selectable') else '실행 불가: ' + str(row.get('reason'))))
                    try:
                        lot = input('로트 정책 번호 또는 ID (Enter: 해당 알고리즘의 추천 로트): ').strip()
                    except EOFError:
                        break
                    if lot:
                        answer = next((row['id'] for n, row in enumerate(lots, 1) if str(n) == lot), lot)
                        if not answer.endswith(':' + sequencer):
                            print('선택한 순서 알고리즘 안의 로트를 선택하세요.')
                            continue
                if answer in valid:
                    self.change(stage, answer, 'user_interactive')
                    identifier = answer
                    break
                print(f'선택 가능한 번호(1부터 시작)를 입력하십시오. 가용 번호: {[n for n, name in numbered.items() if name in valid]}')
        preview = identifier or (recommended if recommended in automatic else next((c['id'] for c in candidates if c['id'] in automatic), None))
        self.preview[stage] = {
            'id': preview,
            'selection': 'user' if identifier else 'comparison_preview',
            'parents': {k: self.selected.get(k, self.preview.get(k, {}).get('id')) for k in STAGES[:STAGES.index(stage)]},
        }
        return valid.get(preview)

    def to_dict(self):
        return {
            'selected': {k: self.selected[k] for k in STAGES if k in self.selected},
            'history': self.history,
            'preview': self.preview,
        }


def _cashflow_order_metrics(sim, orders):
    """신규 발주 입고일의 최대 결제액과 입고일 당일 적자 발생 일수를 집계한다."""
    if not sim or not sim.get('ledger'):
        return {'max_daily_order_pay': 0.0, 'new_order_loss_days': 0}
    new_arrivals = {o['arrival'] for o in (orders or []) if o.get('quantity', 0) > 0}
    if not new_arrivals:
        return {'max_daily_order_pay': 0.0, 'new_order_loss_days': 0}
    ledger_by_date = {row['date']: row for row in sim['ledger']}
    pays = [
        float(ledger_by_date[d].get('purchase', 0.0) + ledger_by_date[d].get('ordering', 0.0))
        for d in new_arrivals if d in ledger_by_date
    ]
    loss_days = sum(
        1 for d in new_arrivals
        if d in ledger_by_date and ledger_by_date[d].get('profit', 0.0) < 0
    )
    return {
        'max_daily_order_pay': max(pays, default=0.0),
        'new_order_loss_days': loss_days,
    }


def inventory_candidates(production, state, dates, rules, ratio, *, demand=None, calendar=None, tables=None, errors=None,
                         repair=False, cache=None, procurement_method='mixed', use_safety_stock=None):
    """선행 설정된 안전재고 활성화 여부(뉴스벤더 vs 미적용)를 바탕으로 4대 로트사이징 규칙(L4L, EOQ, POQ, WW)을 평가한다."""
    base = mrp.requirements(production, state, dates, rules)
    candidates = []
    _, _, cr_val, z_val = safety_stock._newsvendor_params(rules)
    normal_ready = errors is not None and all(len(errors.get(m, [])) >= 20 for m in MATERIALS)
    pooling_info = safety_stock.compute_newsvendor_and_pooling(demand, rules) if demand is not None else None
    pooled_std_map = (
        {
            'M1': rules['bom']['P1']['M1'] * pooling_info['products']['P1']['sigma'],
            'M2': pooling_info['pooling']['sigma_pooled'],
            'M3': rules['bom']['P2']['M3'] * pooling_info['products']['P2']['sigma'],
        }
        if pooling_info is not None else {}
    )

    if use_safety_stock is True:
        core_combos = (
            ('lfl', 'newsvendor'),
            ('eoq', 'newsvendor'),
            ('poq', 'newsvendor'),
            ('ww', 'newsvendor'),
        )
    elif use_safety_stock is False:
        core_combos = (('lfl', 'none'), ('eoq', 'none'), ('poq', 'none'), ('rop', 'none'), ('ww', 'none'))
    else:
        safeties = ('none', 'ratio', 'normal') if normal_ready else ('none', 'ratio')
        core_combos = tuple((m, s) for m in ('lfl', 'eoq', 'rop', 'ww') for s in safeties)

    for method, safety in core_combos:
        started = perf_counter()
        buffer = {
            m: safety_stock.compute(
                sum(base['gross'][m].values()) / max(1, len(dates)),
                method=safety,
                ratio=ratio,
                errors=(errors or {}).get(m),
                lead=rules['lead'][m]['normal'],
                service=rules.get('safety_service_level', 0.95),
                std_daily=(
                    pooled_std_map.get(m)
                    if (safety == 'newsvendor' and (not errors or len((errors or {}).get(m, [])) < 2))
                    else None
                ),
                rules=rules,
                material=m,
            )
            for m in MATERIALS
        }
        release_flag = bool(use_safety_stock)
        req = mrp.requirements(production, state, dates, rules, buffer, release_at_end=release_flag)
        receipts = mrp.receipt_lots(req, state, rules, method)
        candidate = {
            'id': f'{method}.{safety}',
            'status': 'scenario_only' if safety != 'none' else 'available',
            'selectable': True,
            'requirements': req,
            'receipts': receipts,
            'buffer': buffer,
            'metrics': {'requested_quantity': sum(r['quantity'] for rows in receipts.values() for r in rows)},
            'assumptions': [],
        }
        if safety == 'ratio':
            candidate['assumptions'] = ['ratio=mean daily gross requirement times user setting; meaning not game-confirmed']
        elif safety == 'normal':
            candidate['assumptions'] = [f"service level {rules.get('safety_service_level', .95):.1%}; normal approximation of historical BOM-scaled errors, not the user's inventory ratio"]
        elif safety == 'newsvendor':
            candidate['assumptions'] = [f'Newsvendor CR = {cr_val * 100:.2f}% (Z={z_val:.2f}) 동적 안전재고 반영']
        if demand is not None:
            effective_proc = procurement_method
            order_preview = normal_emergency.execute(
                effective_proc,
                receipts,
                state,
                rules,
                str(dates[-1]),
                allow_urgent=procurement_method != 'normal_only',
            )
            sim = simulate(state, demand, production, order_preview['orders'], rules, calendar, tables=tables)
            candidate['comparison_order_plan'] = order_preview
            candidate['comparison_simulation'] = sim
            candidate['comparison_status'] = 'feasible' if order_preview['status'] == 'feasible' and sim['status'] == 'feasible' else 'infeasible'
            candidate['comparison_ordering_policy'] = effective_proc + '; inventory comparison preview'
            candidate['comparison_issues'] = order_preview['issues'] + sim['issues']
            candidate['comparison_feasible'] = order_preview['status'] == 'feasible' and sim['status'] == 'feasible'
            if candidate['comparison_feasible']:
                candidate['metrics'].update(sim['totals'])
                candidate['metrics'].update(_cashflow_order_metrics(sim, order_preview['orders']))
                candidate['inventory_kpis'] = eoq_rop.compute_inventory_kpis(sim, rules)
            else:
                candidate['reason'] = '요청 생산량의 수급 조정 필요: ' + str(candidate['comparison_issues'])
            if repair and not candidate['comparison_feasible']:
                recovered = lot_sizing.repair_plan(
                    production,
                    state,
                    demand,
                    rules,
                    calendar,
                    tables,
                    buffer=buffer,
                    method=method,
                    cache=cache,
                    procurement_method=effective_proc,
                    allow_urgent=procurement_method != 'normal_only',
                    release_at_end=release_flag,
                )
                candidate['repair'] = recovered
                candidate['original_failure'] = {'issues': candidate['comparison_issues'], 'diagnostic_profit': sim['totals']['profit']}
                if recovered['status'] == 'feasible':
                    candidate.update(
                        status='repaired',
                        selectable=True,
                        production=recovered['production'],
                        requirements=recovered['requirements'],
                        receipts=recovered['receipts'],
                        comparison_simulation=recovered['simulation'],
                        comparison_order_plan=recovered['solver'],
                        comparison_status='repaired',
                        comparison_feasible=True,
                        comparison_issues=[],
                        reason=None,
                    )
                    candidate['metrics'].update(recovered['simulation']['totals'])
                    candidate['metrics'].update(_cashflow_order_metrics(recovered['simulation'], recovered['orders']))
                    candidate['metrics']['requested_quantity'] = sum(r['quantity'] for rs in recovered['receipts'].values() for r in rs)
                    candidate['inventory_kpis'] = eoq_rop.compute_inventory_kpis(recovered['simulation'], rules)
                else:
                    candidate.update(status=recovered['status'], selectable=False)
            candidate['feasibility_status'] = (
                'repaired' if candidate['status'] == 'repaired'
                else 'feasible' if candidate['comparison_feasible']
                else 'unavailable' if candidate['status'] == 'unavailable'
                else 'infeasible'
            )
            candidate['selectable'] = candidate['comparison_feasible']
            candidate['safety_assessment'] = safety_stock.assess(candidate['comparison_simulation']['daily'], buffer)
        candidate['runtime_seconds'] = perf_counter() - started
        candidates.append(candidate)
    if use_safety_stock is None and not normal_ready:
        candidates.append({'id': 'normal_service_level', 'status': 'unavailable', 'selectable': False,
                           'reason': '선택 수요모델의 공통 검증 잔차 20건 필요; 0.05 설정은 서비스레벨이 아님'})
    return candidates


def ordering_candidates(inventory, production, state, demand, rules, calendar, tables, cache, *, fixed_production=False, allow_urgent=True):
    end = max(demand['P1'])
    release_flag = bool(inventory.get('requirements', {}).get('release_at_end'))
    results = []
    if fixed_production:
        methods = ('normal_only', 'mixed', 'milp')
    else:
        methods = ('staggered', 'normal_only', 'mixed', 'milp', 'supply_replan')
    for identifier in methods:
        if identifier == 'milp':
            candidate = normal_emergency.execute('milp', inventory['receipts'], state, rules, end, allow_urgent=allow_urgent)
        elif identifier == 'staggered':
            candidate = normal_emergency.execute('staggered', inventory['receipts'], state, rules, end, allow_urgent=allow_urgent)
        elif identifier == 'supply_replan':
            shifted = lot_sizing.supply_replan(
                production, state, rules, calendar, tables, end, cache=cache, buffer=inventory['buffer'], demand=demand,
                allow_urgent=allow_urgent,
            )
            req = mrp.requirements(
                shifted['production'], state, list(map(parse_date, sorted(demand['P1']))),
                rules, inventory['buffer'], release_at_end=release_flag,
            )
            receipts = mrp.receipt_lots(req, state, rules, inventory.get('id', 'lfl.none').split('.')[0])
            candidate = normal_emergency.execute(identifier, receipts, state, rules, end, allow_urgent=allow_urgent)
            candidate['production'] = shifted['production']
        elif identifier == 'urgent_m2':
            candidate = normal_emergency.plan(inventory['receipts'], state, rules, allow_urgent=True, force_m2_urgent=True)
        else:
            candidate = normal_emergency.plan(inventory['receipts'], state, rules, allow_urgent=identifier == 'mixed')
        candidate['id'] = identifier
        candidate.setdefault('production', production)
        if candidate['status'] != 'unavailable':
            sim = simulate(state, demand, candidate['production'], candidate['orders'], rules, calendar, tables=tables)
            candidate['simulation'], candidate['metrics'] = sim, dict(sim['totals'])
            candidate['metrics'].update(_cashflow_order_metrics(sim, candidate['orders']))
            candidate['execution_issues'] = sim['issues']
            if any(o['arrival'] > end for o in candidate['orders']):
                candidate.setdefault('issues', []).append({'code': 'new_arrival_after_horizon'})
                candidate['status'] = 'infeasible'
            if candidate['status'] != 'feasible' or sim['status'] != 'feasible':
                candidate['status'] = 'infeasible'
            else:
                candidate['status'] = 'available'
        candidate['selectable'] = candidate['status'] == 'available'
        candidate['reason'] = str(candidate.get('issues', []) + candidate.get('execution_issues', [])) if not candidate['selectable'] else None
        missing = [{'date': r['date'], 'product': r['product']} for r in state.get('production', []) if 'sequence' not in r]
        if not fixed_production and not missing and candidate['status'] != 'unavailable' and (not candidate['selectable'] or identifier == 'supply_replan'):
            recovered = lot_sizing.repair_plan(
                production,
                state,
                demand,
                rules,
                calendar,
                tables,
                buffer=inventory['buffer'],
                method=inventory['id'].split('.')[0] if 'id' in inventory else 'lfl',
                allow_urgent=allow_urgent and identifier != 'normal_only',
                cache=cache,
                procurement_method=identifier,
                release_at_end=release_flag,
            )
            candidate['repair'] = recovered
            candidate['original_failure'] = {
                'issues': candidate.get('issues', []) + candidate.get('execution_issues', []),
                'profit': candidate.get('metrics', {}).get('profit'),
            }
            if recovered['status'] == 'feasible' and (not candidate['selectable'] or recovered['simulation']['totals']['profit'] >= candidate['metrics']['profit']):
                was_feasible = candidate['selectable']
                candidate.update(
                    status='feasible' if was_feasible else 'repaired',
                    selectable=True,
                    production=recovered['production'],
                    orders=recovered['orders'],
                    simulation=recovered['simulation'],
                    metrics=dict(recovered['simulation']['totals'], **_cashflow_order_metrics(recovered['simulation'], recovered['orders'])),
                    issues=[],
                    execution_issues=[],
                    reason=None,
                    optimal=False,
                    global_optimal=False,
                    optimality_scope=recovered['search_scope'],
                )
                candidate.update(
                    solver=recovered['solver'].get('solver', 'backward_lead_time'),
                    solver_executed=recovered['solver'].get('solver_executed', False),
                    certificates=recovered['solver'].get('certificates', []),
                )
        candidate['feasibility_status'] = (
            'repaired' if candidate['status'] == 'repaired'
            else 'feasible' if candidate['selectable']
            else 'unavailable' if candidate['status'] == 'unavailable'
            else 'infeasible'
        )
        if candidate.get('simulation'):
            candidate['safety_assessment'] = safety_stock.assess(candidate['simulation']['daily'], inventory['buffer'])
        if missing:
            candidate.update(
                status='insufficient_data',
                selectable=False,
                input_gaps=missing,
                feasibility_status='unavailable',
                reason='기확정 CUSTOM 생산 순서 미제공으로 발주·생산 통합 실행 가능성 검증 불가: ' + str(missing),
            )
        results.append(candidate)
    return mark_identical_plans(results)


def print_plan_changes(changes, state=None):
    print('생산 조정 내역 — 실제 재고·확정 입고·납기를 반영하고 순서 알고리즘은 유지합니다.')
    if state:
        print('  시작 원자재: ' + ', '.join(f"{m} {state['inventory'][m]:,}개" for m in MATERIALS))
        print('  확정 입고: ' + (', '.join(f"{o['arrival']} {o['material']} {o['quantity']:,}개" for o in state.get('orders', [])) or '없음'))
    for row in changes:
        print(f"  {row['date']} {row['product']}: {row['requested_jobs']} → {row['adjusted_jobs']} Jobs / {strategy_label(row.get('sequencer') or '미기록')}")
        print('    원래 JobID: ' + ','.join(map(str, row['original_sequence'])))
        print('    조정 JobID: ' + (','.join(map(str, row['adjusted_sequence'])) or '생산 없음'))


def mark_identical_plans(candidates):
    seen = {}
    for candidate in candidates:
        if not candidate.get('selectable') or 'production' not in candidate or 'orders' not in candidate:
            continue
        key = decision_signature(candidate['production'], candidate['orders'], candidate.get('discounts'))
        if key in seen:
            candidate['identical_plan_as'] = seen[key]
        else:
            seen[key] = candidate['id']
    return candidates


def best_id(candidates, metric, maximize=False):
    valid = [
        c for c in candidates
        if c.get('selectable')
        and c.get('metrics', {}).get(metric) is not None
        and c.get('backtest', {}).get('eligible_for_ranking') is not False
    ]
    if not valid:
        return None
    return min(valid, key=lambda c: ((-1 if maximize else 1) * c['metrics'][metric], c['id']))['id']


def best_cashflow_id(candidates):
    """예상 순이익을 최우선으로 하고, 동률 시 입고일 적자 일수와 1일 최대 결제액이 작은 후보 ID를 반환한다."""
    valid = [
        c for c in candidates
        if c.get('selectable')
        and c.get('metrics', {}).get('profit') is not None
        and c.get('backtest', {}).get('eligible_for_ranking') is not False
    ]
    if not valid:
        return None
    return min(
        valid,
        key=lambda c: (
            -c['metrics']['profit'],
            int(c['metrics'].get('new_order_loss_days', 0)),
            float(c['metrics'].get('max_daily_order_pay', 0.0)),
            c['id'],
        ),
    )['id']


def replan_discount(changed, state, rules, calendar, tables, ratio, production_ids, inventory_id, ordering_id, cache=None, errors=None, use_safety_stock=None, fg_buffers=None):
    new_prod = []
    for product in PRODUCTS:
        policy, seq = production_ids[product].split(':')
        buffer_val = (fg_buffers or {}).get(product, 0)
        plan, _ = lot_sizing.make_plan(changed[product], state, product, rules, calendar, tables, policy, seq, cache=cache, buffer=buffer_val)
        new_prod.extend(plan)
    new_dates = list(map(parse_date, sorted(changed['P1'])))
    if use_safety_stock is None:
        if '.newsvendor' in inventory_id:
            use_safety_stock = True
        elif inventory_id.endswith('.none'):
            use_safety_stock = False
        else:
            use_safety_stock = None
    inv = next(c for c in inventory_candidates(new_prod, state, new_dates, rules, ratio, errors=errors, use_safety_stock=use_safety_stock) if c['id'] == inventory_id)
    planned = normal_emergency.execute(ordering_id, inv['receipts'], state, rules, max(changed['P1']))
    sim = simulate(state, changed, new_prod, planned['orders'], rules, calendar, tables=tables)
    if planned['status'] != 'feasible' or sim['status'] != 'feasible':
        recovered = lot_sizing.repair_plan(
            new_prod,
            state,
            changed,
            rules,
            calendar,
            tables,
            buffer=inv['buffer'],
            method=inventory_id.split('.')[0],
            allow_urgent=ordering_id != 'normal_only',
            cache=cache,
            procurement_method=ordering_id,
        )
        if recovered['status'] != 'feasible':
            raise ValueError('허용된 재계획 후에도 납기·재고 제약 미충족: ' + str(recovered['issues']))
        return {'production': recovered['production'], 'orders': recovered['orders'], 'repair': recovered}
    return {'production': new_prod, 'orders': planned['orders']}


def print_mrp_balance_summary(mrp_tables: dict) -> None:
    """표준 양식에 따라 M1, M2, M3 일별 5대 대차대조표(GR, SR, OH, PR, PO)를 터미널에 전개한다."""
    for m in MATERIALS:
        t = mrp_tables.get(m)
        if not t:
            continue
        rows = t['rows']
        preview_rows = rows[:10]
        dates_header = ' | '.join(f'{r["date"][5:]:>7}' for r in preview_rows)
        gr_line = ' | '.join(f'{r["GR"]:>7,}' for r in preview_rows)
        sr_line = ' | '.join(f'{r["SR"]:>7,}' for r in preview_rows)
        oh_line = ' | '.join(
            f'{"!" + str(r["OH_before_PR"]) if r["stockout_warning"] else str(r["OH"]):>7}'
            for r in preview_rows
        )
        pr_line = ' | '.join(f'{r["PR"]:>7,}' for r in preview_rows)
        po_line = ' | '.join(f'{r["PO"]:>7,}' for r in preview_rows)
        warn_days = t.get('stockout_days', [])
        warn_msg = (
            f'⚠ [결품 경고] PR 보충 전 OH 음수 발생일({len(warn_days)}일): {", ".join(warn_days[:5])}'
            if warn_days else '✓ 기초재고 및 예정입고만으로 결품 위험 없음'
        )
        lines = [
            f'BOM 소요 공식: {t["bom_formula"]}  |  기초재고(OH_0): {t["opening_inventory"]:,}개  |  리드타임: {t["lead_time_desc"]}',
            warn_msg,
            f'구분(일별) | {dates_header}' + (' ...' if len(rows) > 10 else ''),
            f'GR(총소요) | {gr_line}',
            f'SR(예정입) | {sr_line}',
            f'OH(보유량) | {oh_line}   (!표시는 PR 보충 전 음수 결품경고)',
            f'PR(계획입) | {pr_line}',
            f'PO(계획발) | {po_line}',
            f'기간 합계  : 총 GR={t["totals"]["GR"]:,}개 / 총 SR={t["totals"]["SR"]:,}개 / 총 PR={t["totals"]["PR"]:,}개 / 총 PO={t["totals"]["PO"]:,}개 / 기말 OH={t["totals"]["ending_OH"]:,}개',
        ]
        print_box(f'[MRP 5대 대차대조표] {m} 자재 일별 소요·발주 전개', lines)


def pipeline(observations, state, rules, context, calendar, tables, ratio, decisions, *, backtests=None, model_options=None, cache=None, actual_ledger=None):
    model_options, cache = model_options or {}, {} if cache is None else cache
    last = context.endgame_date - timedelta(days=0 if rules['end_inclusive'] else 1)
    start = parse_date(state['date']) if state else context.as_of.date() + timedelta(days=1)
    if last < start:
        raise ValueError('계획 가능한 종료 전 날짜가 없습니다')
    comparisons, chosen = {}, {}
    calculation_log = {}

    lookup_months = model_options.get('lookup_months')
    if lookup_months is None:
        lookup_months, lookup_days = prompt_lookup_months(decisions.interactive, default_months=12)
    else:
        lookup_days = int(lookup_months) * 30
    use_ss_flag = None
    allow_urgent_flag = True
    enforce_net = bool(model_options.get('enforce_network', False))
    calc_model_options = {k: v for k, v in model_options.items() if k != 'enforce_network'}
    calc_model_options['context_window'] = min(1024, max(30, lookup_days))
    exo_audit = audit_exogenous_summary(calc_model_options.get('exogenous_data', {'sources': {}}), context.as_of)

    def computed(stage, inputs, calculate):
        ensure_network_alive(enforce_net)
        key = ('stage', stage, hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest())
        started = perf_counter()
        cached = key in cache
        if not cached:
            label = {
                'material_requirements': '내부 계산 · 가생산 자재 소요',
                'inventory.coordinated': '생산 선택 후 재고 재계산',
                'ordering.coordinated': '생산 선택 후 발주 재계산',
            }.get(stage, stage)
            print(f'\n[{label}] 전략 비교 계산 중...', flush=True)
            cache[key] = calculate()
        result = deepcopy(cache[key])
        calculation_log[stage] = {'reused': cached, 'elapsed_seconds': perf_counter() - started}
        return result

    for product in PRODUCTS:
        stage = 'demand.' + product
        print('\n' + '=' * 70)
        print(f'▶ [수요예측] {product}')
        print(f'  조회 기간: {lookup_months}개월 ({lookup_days}일) | Naive 모델은 비교 기준선으로 제공됩니다.')
        print('=' * 70)

        candidates = computed(
            stage,
            [observations[product], context.as_of, start, last, calc_model_options],
            lambda p=product: compare_operational_demand(observations[p], p, context.as_of, start, last, calendar, **calc_model_options),
        )
        tests = (backtests or {}).get(product, {})
        for c in candidates:
            scores = tests.get('models', {}).get(c['id'], {})
            c['backtest'] = scores
            c['metrics'] = scores.get('validation', {})
            if c['id'] == 'naive':
                c.update(selectable=False, baseline_only=True, reason='단순 참고선: 실전 선택 제외')
        comparisons[stage] = candidates
        operational = [c for c in candidates if c['id'] != 'naive']
        recommendation = best_id(operational, 'MAE')
        baseline = next((c for c in candidates if c['id'] == 'naive'), {})
        recommended_candidate = next((c for c in operational if c['id'] == recommendation), {})
        baseline_mae = baseline.get('metrics', {}).get('MAE')
        recommended_mae = recommended_candidate.get('metrics', {}).get('MAE')
        if isinstance(baseline_mae, (int, float)) and isinstance(recommended_mae, (int, float)) and recommended_mae > baseline_mae:
            print(f'[{stage}] 참고: 실전 추천 모델의 검증 MAE {recommended_mae:,.3f}는 Naive 기준 {baseline_mae:,.3f}보다 큽니다.')
        chosen[stage] = decisions.choose(stage, candidates, recommendation)

    report = {
        'comparisons': comparisons,
        'decisions': decisions.to_dict(),
        'final': None,
        'status': 'comparison_only',
        'recalculation': calculation_log,
        'whitebox_theory': {
            'lookup_months': lookup_months,
            'lookup_days': lookup_days,
            'exogenous_audit': exo_audit,
        },
    }
    if state is None or any(chosen['demand.' + p] is None for p in PRODUCTS):
        reason = '유효한 게임 STATUS 없음; 앞서 출력한 상태 날짜/입력 오류를 확인하세요.' if state is None else '선택 가능한 P1/P2 수요 경로가 없음'
        for stage in STAGES[2:]:
            comparisons[stage] = [{'id': stage, 'status': 'insufficient_data', 'selectable': False, 'reason': reason}]
            print(f'[{stage}] 선택 보류: {reason}')
        return report

    demand = {p: chosen['demand.' + p]['forecast'] for p in PRODUCTS}
    if tables is None:
        for stage in STAGES[2:]:
            comparisons[stage] = [{'id': stage, 'status': 'unavailable', 'selectable': False, 'reason': '자재 소요·생산 검토에 필요한 처리시간표 없음'}]
        return report

    dates = date_range(start, last)
    preliminary_ids = {p: decisions.selected.get('production.' + p, 'daily:neh') for p in PRODUCTS}

    residuals = {
        p: {
            (r['origin'], r['target']): r['actual'] - r['prediction']
            for r in (backtests or {}).get(p, {}).get('records', [])
            if r['model'] == chosen['demand.' + p]['id'] and r['split'] == 'validation'
        }
        for p in PRODUCTS
    }
    common = sorted(set(residuals['P1']) & set(residuals['P2']))
    material_errors = {m: [sum(rules['bom'][p][m] * residuals[p][k] for p in PRODUCTS) for k in common] for m in MATERIALS}
    nv_pooling = safety_stock.compute_newsvendor_and_pooling(
        demand,
        rules,
        residuals=residuals,
        backtests=backtests,
        chosen_models={p: chosen['demand.' + p]['id'] for p in PRODUCTS},
        observations=observations,
    )
    report['whitebox_theory']['newsvendor_pooling'] = nv_pooling
    fg_buffers = {
        p: nv_pooling.get('products', {}).get(p, {}).get('safety_stock', 0)
        for p in PRODUCTS
    }

    def preliminary_plan():
        plan = []
        for p in PRODUCTS:
            policy, seq = preliminary_ids[p].split(':')
            buffer_val = fg_buffers.get(p, 0)
            plan.extend(lot_sizing.make_plan(demand[p], state, p, rules, calendar, tables, policy, seq, cache=cache, buffer=buffer_val)[0])
        return plan

    production = computed('material_requirements', [demand, state, rules, preliminary_ids, fg_buffers], preliminary_plan)
    prelim_production = production
    report['preliminary_production'] = {
        'basis': '자재 소요 검토용 가계획; 사용자 최종 생산 선택 아님',
        'policy_ids': preliminary_ids,
        'production': production,
        'fg_buffers': fg_buffers,
    }

    base_req_preview = mrp.requirements(production, state, dates, rules)
    qp_summary = eoq_rop.qp_model_summary(base_req_preview['gross'], rules)
    report['whitebox_theory']['qp_model'] = qp_summary

    print('\n' + '=' * 70)
    print('▶ [원자재 수급·로트사이징 (M1, M2, M3)]')
    print('  P1·P2 수요를 BOM으로 전개하여 M1, M2, M3 원자재 로트사이징 전략을 비교합니다.')
    print('=' * 70)

    if use_ss_flag is None:
        if 'inventory' in decisions.selected:
            sel_inv = decisions.selected['inventory']
            use_ss_flag = False if sel_inv.endswith('.none') else (True if '.newsvendor' in sel_inv else None)
        elif decisions.interactive:
            days_left = (last - start).days + 1
            max_normal_lead = max(int(rules['lead'][m]['normal']) for m in MATERIALS)
            default_ss = 1 if days_left > max_normal_lead else 2
            rec_ss1 = ' (추천)' if default_ss == 1 else ''
            rec_ss2 = ' (추천)' if default_ss == 2 else ''
            mb = nv_pooling.get('material_buffers', {})
            pool_info = nv_pooling.get('pooling', {})
            print(
                f"  • Newsvendor 임계비율 CR = {nv_pooling['critical_ratio_pct']:.1f}% "
                f"(품절비 {nv_pooling['cu']:.0f}원 / 보관비 {nv_pooling['co']:.0f}원, Z* = {nv_pooling['z_score']:.3f})"
            )
            print(
                f"  • 원자재 목표 안전재고(리스크 풀링 반영): "
                f"M1 {mb.get('M1', 0):,}개(3일) / "
                f"M2 {mb.get('M2', 0):,}개(8일, 풀링으로 {pool_info.get('saved_safety_stock', 0):,}개 절감) / "
                f"M3 {mb.get('M3', 0):,}개(5일)"
            )
            print(f'▶ [재고 설정] 안전재고 정책 선택 (잔여 {days_left}일)')
            print(f'   1. 뉴스벤더 안전재고 적용{rec_ss1}')
            print(f'   2. 안전재고 미적용{rec_ss2}')
            ss_choice = _prompt_numeric_choice(
                decisions.interactive,
                f'선택 (1~2 / Enter={default_ss}번 (추천)): ',
                (1, 2),
                default=default_ss,
            )
            use_ss_flag = (ss_choice == 1)

    candidates = computed(
        'inventory',
        [production, state, dates, rules, ratio, demand, material_errors, use_ss_flag, allow_urgent_flag],
        lambda: inventory_candidates(
            production, state, dates, rules, ratio, demand=demand, calendar=calendar, tables=tables, errors=material_errors, repair=True, cache=cache,
            procurement_method='mixed' if allow_urgent_flag else 'normal_only',
            use_safety_stock=use_ss_flag,
        ),
    )
    comparisons['inventory'] = candidates
    chosen['inventory'] = decisions.choose('inventory', candidates, best_cashflow_id(candidates))
    if chosen['inventory'] is None:
        return report
    production = chosen['inventory'].get('production', production)
    if chosen['inventory']['id'].endswith('.newsvendor'):
        nv_pooling['material_buffers'] = dict(chosen['inventory']['buffer'])

    inv_kpis = chosen['inventory'].get('inventory_kpis') or eoq_rop.compute_inventory_kpis(
        chosen['inventory'].get('comparison_simulation', {}), rules
    )
    report['whitebox_theory']['inventory_kpis'] = inv_kpis
    print(f'선택된 전략: {strategy_label(chosen["inventory"]["id"])} | CSL: {inv_kpis.get("cycle_service_level_pct", 0):.1f}% | 재고회전율: {inv_kpis.get("inventory_turnover", 0):.1f}회')

    # [모듈 3] 정통 MRP 5대 대차대조표 전개 & 조달 전략 선택 (긴급발주 항상 허용)
    candidates = computed(
        'ordering',
        [chosen['inventory'], production, state, demand, rules, True],
        lambda: ordering_candidates(chosen['inventory'], production, state, demand, rules, calendar, tables, cache, allow_urgent=True),
    )
    comparisons['ordering'] = candidates
    preview_mrp_tables = mrp.build_mrp_balance_tables(
        chosen['inventory']['requirements'],
        chosen['inventory']['receipts'],
        chosen['inventory'].get('comparison_order_plan', {}).get('orders', []),
        state,
        rules,
    )
    print_mrp_balance_summary(preview_mrp_tables)
    print('\n' + '=' * 70)
    print('▶ [조달 의사결정: 발주 방식 이지선다 (한 번에 주문 vs 분할 주문)]')
    print('  안전재고(Inventory) 소요량을 완벽히 충족하기 위한 발주 일정·운송 방식을 선택합니다.')
    print('=' * 70)
    one_time_cands = [c for c in candidates if c['id'] in ('supply_replan', 'mixed', 'milp') and c.get('selectable')]
    split_cands = [c for c in candidates if c['id'] == 'staggered' and c.get('selectable')]
    best_one_time = (
        max(one_time_cands, key=lambda c: (c.get('metrics', {}).get('profit', -math.inf), -c.get('metrics', {}).get('new_order_loss_days', 999)))
        if one_time_cands else None
    )
    best_split = split_cands[0] if split_cands else None

    if best_one_time and best_split:
        ordering_choices = [best_one_time, best_split]
    else:
        ordering_choices = [c for c in candidates if c['id'] != 'normal_only']
        if not ordering_choices:
            ordering_choices = candidates
        if decisions.interactive:
            has_selectable_order = any(c.get('selectable') for c in ordering_choices)
            deduped_orders = [
                c for c in ordering_choices
                if not c.get('identical_plan_as') and (not has_selectable_order or c.get('status') != 'unavailable')
            ]
            if deduped_orders:
                ordering_choices = deduped_orders
    rec_order = best_cashflow_id(ordering_choices)
    chosen['ordering'] = decisions.choose('ordering', ordering_choices, rec_order)
    if chosen['ordering'] is None:
        report['status'] = 'insufficient_data' if any(c.get('input_gaps') for c in candidates) else 'infeasible'
        return report

    inventory_id, ordering_id = chosen['inventory']['id'], chosen['ordering']['id']
    print(
        '\n▶ [생산 스케줄링 안내: 4대 순서 최적화 알고리즘]\n'
        '  • [매일 생산 vs 묶음 생산] 로트사이징과 [SPT, NEH, Local Search, SA] 4대 작업순서를 결합하여 Makespan 70시간 초과 노무비를 최소화합니다.'
    )
    for p in PRODUCTS:
        stage = 'production.' + p
        companion = chosen.get('production.P1', {}).get('production', []) if p == 'P2' else []
        candidates = computed(
            stage,
            [demand, state, rules, companion, inventory_id, chosen['inventory']['buffer'], ordering_id, fg_buffers.get(p, 0)],
            lambda prod=p, comp=companion: lot_sizing.compare(
                demand[prod],
                state,
                prod,
                rules,
                calendar,
                tables,
                cache,
                demand_all=demand,
                companion_production=comp,
                inventory_method=inventory_id.split('.')[0],
                buffer=chosen['inventory']['buffer'],
                procurement_method=ordering_id,
                release_at_end=bool(chosen['inventory'].get('requirements', {}).get('release_at_end')),
                fg_buffer=fg_buffers.get(prod, 0),
            ),
        )
        comparisons[stage] = candidates
        chosen[stage] = decisions.choose(stage, candidates, best_id(candidates, 'profit', True))
        if chosen[stage] is None:
            return report

    requested_production = [
        r for p in PRODUCTS for r in chosen['production.' + p].get('requested_production', chosen['production.' + p]['production'])
    ]
    production = chosen['production.P2']['joint_production']

    print('\n선택한 생산계획으로 재고·발주 수량을 확정 계산합니다. 앞서 선택한 정책은 유지합니다.')
    coordinated = computed(
        'inventory.coordinated',
        [production, state, dates, rules, ratio, demand, material_errors, ordering_id, use_ss_flag],
        lambda: inventory_candidates(
            production,
            state,
            dates,
            rules,
            ratio,
            demand=demand,
            calendar=calendar,
            tables=tables,
            errors=material_errors,
            repair=True,
            cache=cache,
            procurement_method=ordering_id,
            use_safety_stock=use_ss_flag,
        ),
    )
    inventory = next((c for c in coordinated if c['id'] == inventory_id), coordinated[0])
    if not inventory['selectable']:
        report.update(status=inventory['status'], coordination_failure=inventory)
        print('선택한 재고·발주 정책으로 최종 생산계획 실행 불가: ' + str(inventory.get('reason')))
        return report
    production = inventory.get('production', production)
    final_orders = computed(
        'ordering.coordinated',
        [inventory, production, state, demand, rules, allow_urgent_flag],
        lambda: ordering_candidates(inventory, production, state, demand, rules, calendar, tables, cache, allow_urgent=allow_urgent_flag),
    )
    order = next((c for c in final_orders if c['id'] == ordering_id), final_orders[0])
    if not order['selectable']:
        report.update(status=order['status'], coordination_failure=order)
        print('선택한 발주 방식으로 최종 생산계획 실행 불가: ' + str(order.get('reason')))
        return report

    # 확정된 생산·발주 기준 정통 MRP 5대 대차대조표 및 4대 재고지표 갱신
    report['whitebox_theory']['mrp_balance_tables'] = mrp.build_mrp_balance_tables(
        inventory['requirements'], inventory['receipts'], order['orders'], state, rules
    )
    report['whitebox_theory']['inventory_kpis'] = eoq_rop.compute_inventory_kpis(order['simulation'], rules)
    report['whitebox_theory']['qp_model'] = eoq_rop.qp_model_summary(
        inventory['requirements']['gross'], rules, inventory['buffer']
    )

    report['procurement_coordination'] = {
        'preliminary_inventory': chosen['inventory'],
        'preliminary_ordering': chosen['ordering'],
        'policy_ids_preserved': True,
        'final_inventory': inventory,
        'final_ordering': order,
    }
    comparisons['inventory'], comparisons['ordering'] = coordinated, final_orders
    chosen['inventory'], chosen['ordering'] = inventory, order
    changes = production_changes(requested_production, order['production'])
    if changes:
        report['production_supply_alignment'] = {
            'status': 'feasible',
            'production': order['production'],
            'requested_production': requested_production,
            'changes': changes,
            'adjusted': True,
        }
        print_plan_changes(changes, state)
    print(f"최종 수급: {strategy_label(inventory_id)} / {strategy_label(ordering_id)} / 예상 순이익 {order['metrics']['profit']:,.0f}원")
    base = chosen['ordering']
    report['base_plan'] = {'production': base['production'], 'orders': base['orders'], 'simulation': base['simulation']}

    def replan(changed):
        return replan_discount(
            changed,
            state,
            rules,
            calendar,
            tables,
            ratio,
            {p: chosen['production.' + p]['id'] for p in PRODUCTS},
            chosen['inventory']['id'],
            chosen['ordering']['id'],
            cache,
            material_errors,
            use_safety_stock=use_ss_flag,
            fg_buffers=fg_buffers,
        )

    policy_ids = [chosen['production.' + p]['id'] for p in PRODUCTS] + [chosen['inventory']['id'], chosen['ordering']['id']]
    discount_result = computed(
        'discount',
        [state, demand, base['production'], base['orders'], rules, policy_ids, context.as_of, material_errors],
        lambda: discount_optimization.optimize_schedule(
            state,
            demand,
            base['production'],
            base['orders'],
            rules,
            calendar,
            tables,
            replan=replan,
            as_of=context.as_of,
            endgame=last,
            max_seconds=5,
            maxiter=1,
            popsize=3,
        ),
    )
    candidates = discount_result['candidates']
    mark_identical_plans(candidates)
    report['discount_search'] = {k: v for k, v in discount_result.items() if k != 'candidates'}
    if discount_result.get('recommendation_guard'):
        print('할인 추천 보호조건: ' + discount_result['recommendation_guard']['explanation'])
    comparisons['discount'] = candidates
    none_cand = next((c for c in candidates if c['id'] == 'none'), None)
    positive_cands = [
        c for c in candidates
        if c['id'] != 'none' and c.get('selectable') and not c.get('identical_plan_as')
    ]
    best_discount_cand = (
        max(positive_cands, key=lambda c: (c.get('metrics', {}).get('profit', -math.inf), -c.get('worst_tested_delta', math.inf)))
        if positive_cands else None
    )
    if best_discount_cand:
        p_disc = best_discount_cand.get('metrics', {}).get('profit', -math.inf)
        p_none = (none_cand or {}).get('metrics', {}).get('profit', -math.inf)
        if p_disc > p_none:
            rec_disc = best_discount_cand['id']
        else:
            rec_disc = 'none'
        discount_choices = [best_discount_cand, none_cand] if none_cand else [best_discount_cand]
    else:
        rec_disc = 'none'
        discount_choices = [none_cand] if none_cand else candidates

    print('\n' + '=' * 70)
    print('▶ [할인 전략 선택 (이지선다: 최적 할인 적용 vs 할인 미적용)]')
    print('=' * 70)
    chosen['discount'] = decisions.choose('discount', discount_choices if decisions.interactive else candidates, rec_disc)
    if chosen['discount'] is None:
        return report
    disc = chosen['discount']
    print(f"\n할인 사전 계획: {discount_result.get('planning_start', state['date'])} ~ {discount_result.get('planning_end', discount_result['application_date'])}")
    print('적용일 / 입력일(전날) / P1 입력값 / P2 입력값 · 미래 계획은 매일 재검토')
    for day in sorted(set().union(*(path.keys() for path in disc['discounts'].values()))):
        if day < context.as_of.date().isoformat():
            continue
        input_day = '이미 적용 중' if day == context.as_of.date().isoformat() else str(parse_date(day) - timedelta(days=1))
        p1_val = disc['discounts']['P1'].get(day)
        p2_val = disc['discounts']['P2'].get(day)
        p1_str = f"{float(p1_val):.2f}" if isinstance(p1_val, (int, float)) else str(p1_val or '0.00')
        p2_str = f"{float(p2_val):.2f}" if isinstance(p2_val, (int, float)) else str(p2_val or '0.00')
        print(f"  {day} / {input_day} / {p1_str} / {p2_str}")
    print(f"할인 전체 일정 반영 예상 순이익: {disc['metrics']['profit']:,.0f}원 (생산·발주·재고 등 전체 비용 포함)")

    # Endgame 2-Way 청산 & Makespan 70시간 노무비
    candidates = computed(
        'endgame',
        [state, disc['id'], disc['demand'], disc['production'], disc['orders'], disc['discounts'], policy_ids],
        lambda: endgame_optimization.compare(
            state,
            disc['demand'],
            disc['production'],
            disc['orders'],
            rules,
            calendar,
            tables,
            context.endgame_date,
            discounts=disc['discounts'],
            replan=replan,
            cache=cache,
            search=True,
            max_seconds=10,
            buffer=chosen['inventory']['buffer'],
            production_ids={p: chosen['production.' + p]['id'] for p in PRODUCTS},
            procurement_method=chosen['ordering']['id'],
            inventory_method=chosen['inventory']['id'].split('.')[0],
        ),
    )
    mark_identical_plans(candidates)
    comparisons['endgame'] = candidates

    labor_preview = endgame_optimization.makespan_labor_breakdown(disc['production'], rules)
    twoway_matrix = endgame_optimization.build_two_way_liquidation_matrix(candidates)
    report['whitebox_theory']['labor_breakdown'] = labor_preview
    report['whitebox_theory']['two_way_liquidation'] = twoway_matrix

    # 잔여일수 계산 (종료일 - 현재 관측일)
    raw_today = state['date']
    today_dt = raw_today if isinstance(raw_today, date) else parse_date(str(raw_today)[:10])
    raw_endgame = getattr(context, 'endgame_date', None)
    endgame_dt = raw_endgame if isinstance(raw_endgame, date) else parse_date(str(raw_endgame)[:10]) if raw_endgame else None
    days_to_end = (endgame_dt - today_dt).days if endgame_dt else 999
    is_last_8_days = days_to_end <= 8

    # 직관적인 2지선다로 구성: 1. Endgame 비활성화 vs 2. Endgame 활성화
    cand_by_id = {c['id']: c for c in candidates}
    endgame_choices = []
    if 'keep' in cand_by_id:
        endgame_choices.append(cand_by_id['keep'])
    if 'endgame_profit_max' in cand_by_id:
        endgame_choices.append(cand_by_id['endgame_profit_max'])
    elif 'no_new_orders' in cand_by_id:
        endgame_choices.append(cand_by_id['no_new_orders'])
    if not endgame_choices:
        endgame_choices = candidates

    best_eg = best_id(endgame_choices, 'profit', True)
    keep_cand = cand_by_id.get('keep')
    eg_max_cand = cand_by_id.get('endgame_profit_max')
    if (
        is_last_8_days
        and eg_max_cand
        and eg_max_cand.get('selectable')
        and (not keep_cand or not keep_cand.get('selectable') or eg_max_cand['metrics']['profit'] >= keep_cand['metrics']['profit'])
    ):
        eg_max_cand['recommendable'] = True
        recommended_endgame = 'endgame_profit_max'
    else:
        recommended_endgame = 'keep' if keep_cand else None

    print('\n' + '=' * 70)
    print('▶ [Endgame 청산 전략 선택]')
    if is_last_8_days:
        print(f'  ⚠ [종료 8일 전 경고] 게임 종료일까지 {days_to_end}일 남았습니다 (M2 리드타임 8일 이하).')
        print('    신규 일반발주 시 기말 잔존가치 v=0원 전액 폐기 손실이 발생합니다.')
    else:
        print(f'  [정상 운영 구간] 게임 종료일까지 {days_to_end}일 남아 정상 생산·발주 유지가 유리합니다.')
    print('=' * 70)

    chosen['endgame'] = decisions.choose('endgame', endgame_choices, recommended_endgame)
    if chosen['endgame'] is None:
        return report
    final = chosen['endgame']
    report['final'] = final
    report['whitebox_theory']['labor_breakdown'] = final.get(
        'labor_breakdown', endgame_optimization.makespan_labor_breakdown(final['production'], rules)
    )
    report['profit_comparison'] = {
        'baseline': base['metrics']['profit'],
        'after_discount': disc['metrics']['profit'],
        'final': final['metrics']['profit'],
        'discount_delta': disc['metrics']['profit'] - base['metrics']['profit'],
        'endgame_delta': final['metrics']['profit'] - disc['metrics']['profit'],
        'total_delta': final['metrics']['profit'] - base['metrics']['profit'],
        'basis': 'forecast scenario, not realized profit',
    }
    report['prove'] = prove_simulator.verify(final['simulation'], actual_ledger)

    def crisis_replan(changed):
        return replan_discount(
            changed,
            state,
            rules,
            calendar,
            tables,
            ratio,
            final.get('policy_ids', {p: chosen['production.' + p]['id'] for p in PRODUCTS}),
            chosen['inventory']['id'],
            chosen['ordering']['id'],
            cache,
            material_errors,
            use_safety_stock=use_ss_flag,
            fg_buffers=fg_buffers,
        )

    report['robustness'] = prove_robustness.assess(
        state,
        final['demand'],
        final['production'],
        final['orders'],
        rules,
        calendar,
        tables,
        discounts=final['discounts'],
        terminal=True,
        replan=crisis_replan,
        baseline_simulation=final['simulation'],
    )
    report['decisions'] = decisions.to_dict()
    report['all_stages_selected'] = all(k in decisions.selected for k in STAGES)
    report['status'] = 'selected_scenario' if report['all_stages_selected'] else 'comparison_only'
    return report


def demo_inputs(context, calendar):
    start = context.as_of.date() + timedelta(days=1)
    state = {
        'date': str(start),
        'inventory': {'P1': 5000, 'P2': 7000, 'M1': 60000, 'M2': 300000, 'M3': 90000},
        'orders': [],
        'production': [],
        'balance': 0,
        'source': 'synthetic_demo',
    }
    observations = {p: [] for p in PRODUCTS}
    for i, day in enumerate(date_range(context.as_of.date() - timedelta(days=500), context.as_of.date() - timedelta(days=1))):
        for p, level in [('P1', 5000), ('P2', 7000)]:
            if p == 'P1' and not calendar.is_session(day):
                continue
            value = level + 150 * math.sin(i / 9) + i * 2
            observations[p].append({
                'product': p,
                'date': str(day),
                'value': math.floor(value),
                'close_confirmed': True,
                'available_at': datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=KST).isoformat(),
                'source': 'synthetic_demo',
            })
    return state, observations


def save_audit(report: dict, audits: list, output_root: Path, run_id: str) -> Path:
    output_root.mkdir(parents=True, exist_ok=True)
    destination = output_root / run_id
    if destination.exists():
        raise FileExistsError(f'이미 존재하는 실행 결과입니다: {destination}')
    staging = Path(tempfile.mkdtemp(prefix='.iog_audit_', dir=output_root))
    try:
        (staging / 'input_audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        with (staging / 'input_exclusions.csv').open('w', encoding='utf-8-sig', newline='') as handle:
            columns = ['product', 'source_path', 'source_line', 'raw_date', 'date', 'reasons']
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            for audit in audits:
                for exclusion in audit.exclusions:
                    writer.writerow({**exclusion, 'reasons': ';'.join(exclusion['reasons'])})
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return destination


def publish(report, output_root, run_id, turnaround_data=None):
    output_root.mkdir(parents=True, exist_ok=True)
    destination = output_root / run_id
    if destination.exists():
        raise FileExistsError(str(destination))
    staging = Path(tempfile.mkdtemp(prefix='.iog_run_', dir=output_root))
    try:
        (staging / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        if report.get('schema_version') == 'iog-endgame-validation-v1':
            rows = []
            for candidate in report['comparisons']['endgame']:
                rows.append({
                    'id': candidate['id'],
                    'status': candidate['status'],
                    'selectable': candidate['selectable'],
                    'recommended': candidate.get('recommended'),
                    'delta_profit': candidate.get('metrics', {}).get('profit_delta_vs_keep'),
                    **candidate.get('metrics', {}),
                    'remaining_inventory': candidate.get('remaining_inventory'),
                    'procurement_optimal': candidate.get('procurement_optimal'),
                    'global_optimal': candidate.get('global_optimal', False),
                    'method': candidate.get('method'),
                    'reason': candidate.get('reason'),
                })
            with (staging / 'endgame_comparison.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                fields = list(dict.fromkeys(k for row in rows for k in row))
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows({k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()} for row in rows)
        if report.get('schema_version') == 'iog-discount-validation-v1':
            rows = []
            for c in report['discount_search']['candidates']:
                rows.append({
                    'id': c['id'],
                    'status': c['status'],
                    'recommended': c.get('recommended'),
                    'date': c['application_date'],
                    'P1_rate': c['rates']['P1'],
                    'P2_rate': c['rates']['P2'],
                    'replanned': c.get('replanned'),
                    'baseline_profit': c.get('baseline_profit'),
                    'delta_profit': c.get('metrics', {}).get('profit_delta_vs_no_discount'),
                    'profit': c.get('metrics', {}).get('profit'),
                    'revenue_delta': c.get('revenue_delta'),
                    'worst_tested_delta': c.get('worst_tested_delta'),
                    'application_day_delta': c.get('application_day', {}).get('delta_profit'),
                    'loss_risk': c.get('loss_risk'),
                    'optimality_status': c.get('optimality_status'),
                    'price_before_after': c.get('price_before_after'),
                    'cost_delta': c.get('cost_delta'),
                    'quantity_before_after': c.get('quantity_before_after'),
                    'orders_before_after': c.get('orders_before_after'),
                    'global_optimal': c.get('global_optimal'),
                    'reason': c.get('reason'),
                })
            with (staging / 'discount_comparison.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                fields = list(dict.fromkeys(k for row in rows for k in row))
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows({k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()} for row in rows)
            selected = report.get('selected_discount')
            if selected:
                with (staging / 'discount_nextday_preview.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                    writer = csv.DictWriter(handle, fieldnames=['date', 'product', 'discount_fraction', 'price', 'profit', 'delta_profit', 'basis'])
                    writer.writeheader()
                    writer.writerows(
                        {
                            'date': selected['application_date'],
                            'product': p,
                            'discount_fraction': selected['rates'][p],
                            'price': selected['price_before_after'][p]['after'],
                            'profit': selected['metrics']['profit'],
                            'delta_profit': selected['metrics']['profit_delta_vs_no_discount'],
                            'basis': 'preview; manual selection; assumptions apply',
                        }
                        for p in PRODUCTS
                    )
        if report.get('ordering_validation'):
            rows, orders = [], []
            for c in report['ordering_validation']['comparisons']:
                rows.append({
                    'case': c['case'],
                    'inventory': c['inventory'],
                    'strategy': c['id'],
                    'status': c['status'],
                    'solver_executed': c.get('solver_executed', False),
                    'optimal': c.get('optimal', False),
                    'selectable': c['selectable'],
                    'financial_basis': 'feasible_scenario' if c['selectable'] else 'infeasible_diagnostic_not_ranked',
                    'quantity': sum(o['quantity'] for o in c['orders']),
                    **c['simulation']['totals'],
                })
                orders.extend({'case': c['case'], 'inventory': c['inventory'], 'strategy': c['id'], **o} for o in c['orders'])
            for name, data in [('ordering_comparison.csv', rows), ('ordering_orders.csv', orders)]:
                with (staging / name).open('w', encoding='utf-8-sig', newline='') as handle:
                    fields = list(dict.fromkeys(k for row in data for k in row))
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(data)
        if report.get('inventory_validation'):
            rows = []
            for candidate in report['inventory_validation']['candidates']:
                sim = candidate.get('comparison_simulation')
                validation = candidate.get('validation', {})
                rows.append({
                    'id': candidate['id'],
                    'status': candidate['status'],
                    'selectable': candidate['selectable'],
                    'requested_quantity': candidate.get('metrics', {}).get('requested_quantity'),
                    'financial_basis': 'feasible_scenario' if candidate.get('selectable') and candidate.get('comparison_feasible') else 'not_executable_diagnostic',
                    **(sim['totals'] if sim else {}),
                    'ending_inventory': sim['closing_inventory'] if sim else None,
                    'production_shortfall': validation.get('production_shortfall'),
                    'safety_deficits': validation.get('safety_deficits'),
                })
            with (staging / 'inventory_comparison.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                fields = list(dict.fromkeys(k for row in rows for k in row))
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in row.items()} for row in rows)
        if report.get('production_validation'):
            validation = report['production_validation']
            exports = [
                ('production_sequences.csv', validation['sequencing_rows']),
                (
                    'production_lots.csv',
                    [
                        {
                            'id': c['id'],
                            'status': c['status'],
                            'makespan_sum': c.get('makespan_sum'),
                            'runtime_seconds': c.get('runtime_seconds'),
                            **c.get('simulation', {}).get('totals', {}),
                        }
                        for c in validation['paired_lot_comparisons']
                    ],
                ),
            ]
            for name, rows in exports:
                with (staging / name).open('w', encoding='utf-8-sig', newline='') as handle:
                    fields = list(dict.fromkeys(k for row in rows for k in row))
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in row.items()} for row in rows)
        if report.get('context_results'):
            rows = []
            for product, models in report['context_results'].items():
                for model, result in models.items():
                    for phase, summary in result['phases'].items():
                        for fold in summary['folds']:
                            selection = fold['selection']
                            for window, score in selection['candidate_scores'].items():
                                rows.append({
                                    'product': product,
                                    'model': model,
                                    'phase': phase,
                                    'origin': fold['origin'],
                                    'window': int(window),
                                    'selected_window': selection['selected_window'],
                                    'reason': selection['reason'],
                                    **(score or {}),
                                })
            with (staging / 'context_scores.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                fields = list(dict.fromkeys(k for row in rows for k in row))
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
        if report.get('results'):
            metric_rows, prediction_rows = [], []
            for p, result in report['results'].items():
                prediction_rows.extend({'product': p, **r} for r in result['records'])
                for model, score in result['models'].items():
                    for split in ('overall', 'validation', 'test', 'weekly_total'):
                        metric_rows.append({'product': p, 'model': model, 'split': split, 'horizon': '', 'eligible': score['eligible_for_ranking'], **score[split]})
                    for horizon, metrics in score['by_horizon'].items():
                        metric_rows.append({'product': p, 'model': model, 'split': 'all_by_horizon', 'horizon': horizon, 'eligible': score['eligible_for_ranking'], **metrics})
            for name, rows in [('feature_metrics.csv', metric_rows), ('feature_predictions.csv', prediction_rows)]:
                if not rows:
                    continue
                with (staging / name).open('w', encoding='utf-8-sig', newline='') as handle:
                    writer = csv.DictWriter(handle, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
                    writer.writeheader()
                    writer.writerows({k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()} for row in rows)
        game = report.get('game_validation')
        if game:
            rows = game['checks']
            with (staging / 'game_checks.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                fields = list(dict.fromkeys(k for row in rows for k in row))
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            actual = {r['date']: r for r in game['observed_ledger']}
            with (staging / 'game_daily_comparison.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=['date', 'field', 'observed', 'calculated', 'delta'])
                writer.writeheader()
                for row in game['simulation']['ledger']:
                    for key in actual[row['date']]:
                        if key != 'date':
                            writer.writerow({
                                'date': row['date'],
                                'field': key,
                                'observed': actual[row['date']][key],
                                'calculated': row[key],
                                'delta': row[key] - actual[row['date']][key],
                            })
        with (staging / 'comparisons.csv').open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=['stage', 'id', 'status', 'selectable', 'runtime_seconds', 'metrics', 'reason'])
            writer.writeheader()
            for stage, candidates in report.get('comparisons', {}).items():
                for candidate in candidates:
                    writer.writerow({
                        'stage': stage,
                        **{
                            k: json.dumps(candidate.get(k), ensure_ascii=False) if k == 'metrics' else candidate.get(k)
                            for k in writer.fieldnames
                            if k != 'stage'
                        },
                    })
        records = [{'product': p, **row} for p, bt in report.get('backtests', {}).items() for row in bt.get('records', [])]
        if records:
            with (staging / 'backtest.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=list(dict.fromkeys(k for row in records for k in row)))
                writer.writeheader()
                writer.writerows(records)
        exclusions = report.get('source', {}).get('exclusions', [])
        if exclusions:
            with (staging / 'market_exclusions.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(['excluded_record'])
                writer.writerows([[json.dumps(row, ensure_ascii=False)] for row in exclusions])
        final = report.get('final')
        if final:
            with (staging / 'scenario_daily.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                rows = final['simulation']['ledger']
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            with (staging / 'inventory_flow.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                rows = final['simulation']['daily']
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v for k, v in row.items()} for row in rows)
            name = 'manual_instructions.csv' if report.get('game_inputs_ready', report.get('live_ready')) else 'scenario_instructions.csv'
            fields = ['status', 'date', 'kind', 'target', 'quantity', 'jobs', 'sequence', 'mode', 'arrival', 'discount', 'input_timing']
            today = report['context']['as_of'][:10]
            tomorrow = str(parse_date(today) + timedelta(days=1))
            label = 'user_selected_forecast_plan' if report.get('game_inputs_ready', report.get('live_ready')) else report['status']

            def write_instructions_csv_file(target_filename, plan_final, plan_label):
                with (staging / target_filename).open('w', encoding='utf-8-sig', newline='') as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    for p in PRODUCTS:
                        for day, value in report.get('selected_base_demand', {}).get(p, {}).items():
                            writer.writerow({
                                'status': plan_label,
                                'date': day,
                                'kind': 'demand_forecast',
                                'target': p,
                                'quantity': math.floor(value),
                                'input_timing': 'forecast_reference_only',
                            })
                    for row in (report.get('state') or {}).get('orders', []):
                        writer.writerow({
                            'status': 'existing_record',
                            'date': row['date'],
                            'kind': 'committed_order',
                            'target': row['material'],
                            'quantity': row['quantity'],
                            'mode': row['mode'],
                            'arrival': row['arrival'],
                            'input_timing': 'existing_record_do_not_resubmit',
                        })
                    for row in plan_final['orders']:
                        writer.writerow({
                            'status': plan_label,
                            'date': row['date'],
                            'kind': 'order',
                            'target': row['material'],
                            'input_timing': 'today_decision' if row['date'] == today else 'future_plan',
                            'quantity': row['quantity'],
                            'mode': row['mode'],
                            'arrival': row['arrival'],
                        })
                    for row in (report.get('state') or {}).get('production', []):
                        writer.writerow({
                            'status': 'existing_record; sequence basis: ' + row.get('simulation_sequence_basis', 'reported or unavailable'),
                            'date': row['date'],
                            'kind': 'committed_production',
                            'target': row['product'],
                            'quantity': row['jobs'] * report['rules']['items_per_job'],
                            'jobs': row['jobs'],
                            'sequence': ','.join(map(str, row.get('sequence', []))),
                            'input_timing': 'existing_record_do_not_resubmit',
                        })
                    for row in plan_final['production']:
                        writer.writerow({
                            'status': plan_label,
                            'date': row['date'],
                            'kind': 'production',
                            'target': row['product'],
                            'input_timing': 'today_decision' if row['date'] == today else 'future_plan',
                            'quantity': row['jobs'] * report['rules']['items_per_job'],
                            'jobs': row['jobs'],
                            'sequence': ','.join(map(str, row['sequence'])),
                        })
                    for p, path in plan_final['discounts'].items():
                        for day, value in path.items():
                            writer.writerow({
                                'status': plan_label,
                                'date': day,
                                'kind': 'discount',
                                'target': p,
                                'discount': value,
                                'input_timing': 'today_for_next_day' if day == tomorrow else 'future_plan',
                            })

            write_instructions_csv_file(name, final, label)
            write_instructions_csv_file('manual_instructions_(일반).csv', final, label)
            write_instructions_csv_file('turnaround.csv', (turnaround_data['final'] if turnaround_data else final), 'turnaround_recovery_plan' if turnaround_data else label)
            if turnaround_data:
                write_instructions_csv_file('manual_instructions_(턴어라운드).csv', turnaround_data['final'], 'turnaround_recovery_plan')
                write_instructions_csv_file('manual_instructions_turnaround.csv', turnaround_data['final'], 'turnaround_recovery_plan')
            else:
                write_instructions_csv_file('manual_instructions_turnaround.csv', final, label)

            with (staging / name).open(encoding='utf-8-sig', newline='') as handle:
                weekly = [r for r in csv.DictReader(handle) if report['context']['plan_start'] <= r['date'] <= report['context']['plan_end']]
            with (staging / 'weekly_instructions.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(weekly)
            with (staging / 'weekly_instructions_(일반).csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(weekly)

            t_source_csv = 'manual_instructions_(턴어라운드).csv' if turnaround_data else name
            with (staging / t_source_csv).open(encoding='utf-8-sig', newline='') as handle:
                t_weekly = [r for r in csv.DictReader(handle) if report['context']['plan_start'] <= r['date'] <= report['context']['plan_end']]
            with (staging / 'weekly_turnaround.csv').open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(t_weekly)

            if turnaround_data:
                with (staging / 'weekly_instructions_(턴어라운드).csv').open('w', encoding='utf-8-sig', newline='') as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(t_weekly)
            if report.get('all_stages_selected') or report.get('game_inputs_ready'):
                from result.manual_report import generate_manual_report
                try:
                    generate_manual_report(report, staging, strategy_label, suffix='_(일반)')
                    generate_manual_report(report, staging, strategy_label, suffix='')
                    if turnaround_data:
                        turnaround_report = deepcopy(report)
                        turnaround_report['final'] = turnaround_data['final']
                        if 'mrp_balance_tables' in turnaround_data:
                            turnaround_report.setdefault('whitebox_theory', {})['mrp_balance_tables'] = turnaround_data['mrp_balance_tables']
                        generate_manual_report(turnaround_report, staging, strategy_label, suffix='_(턴어라운드)', turnaround_data=turnaround_data)
                        generate_manual_report(turnaround_report, staging, strategy_label, suffix='_turnaround', turnaround_data=turnaround_data)
                    target_html = staging / ('manual_instructions_(턴어라운드).html' if turnaround_data else 'manual_instructions.html')
                    if target_html.exists():
                        shutil.copyfile(target_html, staging / 'turnaround.html')
                except Exception as exc:
                    print('HTML 보고서 생성 실패: ' + str(exc) + ' / CSV와 터미널 입력값은 계속 제공합니다.')
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return destination


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='IOG 4.2: 생산·재고·발주 수급 의사결정지원시스템 (Turnaround & Endgame Edition)')
    parser.add_argument(
        '--mode',
        choices=(
            'audit', 'run', 'backtest', 'fetch-btc',
            'validate-game', 'validate-production', 'validate-inventory',
            'validate-ordering', 'validate-discount', 'validate-endgame',
            'ablate', 'optimize-context',
        ),
        default='audit',
    )
    parser.add_argument('--months', type=int, help='수요예측 조회 기간(개월 수, 정수; 일수 = months * 30)')
    parser.add_argument('--auto-context', action='store_true', help='실험용: 과거 전용 내부 검증으로 입력 구간 선택')
    parser.add_argument('--exogenous-file', type=Path, help='API에서 확보한 가용 시각 포함 외생변수 JSON')
    parser.add_argument('--experiment-family', choices=('lightgbm', 'chronos2', 'timesfm'), help='실패한 모델군만 같은 기준으로 재실행')
    parser.add_argument('--demo', action='store_true', help='명시적 합성 STATUS/시세 데모; 실전 권고 아님')
    parser.add_argument('--demo-select', action='store_true', help='데모에서만 명시된 기준 전략 세트를 선택')
    parser.add_argument('--market-file', type=Path, help='확정/공개시각과 출처를 포함한 정규화 JSON 시세')
    parser.add_argument('--reference-research', action='store_true', help='Investing CSV를 가정 시각의 참고 실험에만 사용')
    parser.add_argument('--status-file', type=Path, default=PROJECT_ROOT / 'userinput/IOG_gamedata/status_raw.txt')
    parser.add_argument('--rules-file', type=Path, help='규칙 덮어쓰기와 충돌 해결 근거 JSON')
    parser.add_argument('--calendar-file', type=Path, help='start/end/sessions/known_at/source가 있는 완전한 달력 JSON')
    parser.add_argument('--settings-file', type=Path, default=PROJECT_ROOT / "userinput/professor's files/IOG_program_setting.txt")
    parser.add_argument('--processing-zip', type=Path, default=PROJECT_ROOT / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
    parser.add_argument('--safety-file', type=Path, default=PROJECT_ROOT / 'userinput/safestocksetting.txt')
    parser.add_argument('--select', action='append', default=[], metavar='STAGE=ID')
    parser.add_argument('--interactive', action='store_true', help='비교표를 보고 선택; 완료 후 change STAGE=ID로 수정')
    parser.add_argument('--resume', type=Path, help='이전 결과 JSON의 선택/이력을 불러옴')
    parser.add_argument('--backtest-weeks', type=int, default=12)
    parser.add_argument('--chronos-checkpoint', type=Path)
    parser.add_argument('--timesfm-checkpoint', type=Path)
    parser.add_argument('--model-timeout', type=float, default=30)
    parser.add_argument('--ledger-file', type=Path, help='실제 일별 장부 JSON 목록, prove 대조용')
    parser.add_argument('--fetch-start', help='Coinbase 참고 데이터 시작일')
    parser.add_argument('--fetch-end', help='Coinbase 참고 데이터 종료일')
    parser.add_argument('--as-of', help='ISO 기준시각. 오프셋 생략 시 KST, 미지정 시 현재 KST')
    parser.add_argument('--game-date', help='게임 기준일 YYYY-MM-DD. 미지정 시 as-of의 KST 날짜')
    parser.add_argument('--week', choices=('current', 'next'), default='next', help='계획 주간 (기본: next, 일~토)')
    parser.add_argument('--endgame-file', type=Path, default=PROJECT_ROOT / 'userinput/IOG_gamedata/endgame_date')
    parser.add_argument('--p1-csv', type=Path, default=PROJECT_ROOT / 'userinput/investing/Samsung Electronics Stock Price History.csv')
    parser.add_argument('--p2-csv', type=Path, default=PROJECT_ROOT / 'userinput/investing/Bitcoin Historical Data.csv')
    parser.add_argument('--p1-holidays', type=Path, help='선택적 휴장일 목록: UTF-8, 한 줄에 YYYY-MM-DD')
    parser.add_argument('--output-root', type=Path, default=PROJECT_ROOT / 'outputs')
    return parser


def run_application(args, context, holidays):
    if args.backtest_weeks < 2 or args.model_timeout <= 0 or args.model_timeout > 300:
        raise ValueError('백테스트 최소 2주, 추론 제한 0초 초과 300초 이하')
    run_id = datetime.now(KST).strftime('%Y%m%dT%H%M%S%f') + '_' + uuid4().hex[:8]
    if args.mode == 'fetch-btc':
        if not args.fetch_start or not args.fetch_end:
            raise ValueError('--fetch-start/--fetch-end 필요')
        verify_network_connection(timeout=5.0)
        data = fetch_coinbase(args.fetch_start, args.fetch_end)
        args.output_root.mkdir(parents=True, exist_ok=True)
        path = args.output_root / (run_id + '_coinbase_reference.json')
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'참고 시세 저장: {path}')
        return 0
    if args.mode == 'validate-endgame':
        upstream = deepcopy(args)
        upstream.mode = 'validate-discount'
        upstream.output_root = args.output_root / 'upstream_refresh'
        upstream.interactive = False
        upstream.select = [choice for choice in args.select if not choice.startswith('endgame=')]
        if not any(choice.startswith('discount=') for choice in upstream.select):
            previous = json.loads((PROJECT_ROOT / 'outputs/discount_validation/manifest.json').read_text())
            previous = json.loads((PROJECT_ROOT / previous['result']).read_text())
            upstream.select.append('discount=' + previous['selected_discount']['id'])
        if run_application(upstream, context, holidays) != 0:
            raise ValueError('최신 기본 계획이 실행 불가능합니다')
        source_path = sorted(upstream.output_root.glob('*/result.json'))[-1]
        source = json.loads(source_path.read_text())
        selected = source['selected_discount']
        state = source['scenario_state']
        rules = source['observed_validation']['replay_rules']
        tables, table_hash = load_tables(args.processing_zip)
        calendar = MarketCalendar(parse_date(state['date']), context.endgame_date + timedelta(days=7))

        def replan(changed):
            return replan_discount(
                changed,
                state,
                rules,
                calendar,
                tables,
                safety_stock.read_ratio(args.safety_file),
                {p: source['decisions']['selected']['production.' + p] for p in PRODUCTS},
                source['decisions']['selected']['inventory'],
                source['decisions']['selected']['ordering'],
                {},
            )

        candidates = endgame_optimization.compare(
            state,
            selected['demand'],
            selected['production'],
            selected['orders'],
            rules,
            calendar,
            tables,
            context.endgame_date,
            discounts=selected['discounts'],
            replan=replan,
            search=True,
            max_seconds=120,
            production_ids={p: source['decisions']['selected']['production.' + p] for p in PRODUCTS},
            procurement_method=source['decisions']['selected']['ordering'],
            inventory_method=source['decisions']['selected']['inventory'].split('.')[0],
        )
        decisions = Decisions(source['decisions'], interactive=args.interactive)
        decisions.selected.pop('endgame', None)
        for choice in args.select:
            if choice.startswith('endgame='):
                decisions.change('endgame', choice.split('=', 1)[1])
        chosen = decisions.choose('endgame', candidates, endgame_optimization.recommended_id(candidates))
        observed = source['observed_validation']['simulation']['totals']
        report = {
            'schema_version': 'iog-endgame-validation-v1',
            'run_id': run_id,
            'live_ready': False,
            'operating_mode': 'manual',
            'status': 'user_selected_scenario' if 'endgame' in decisions.selected else 'comparison_preview',
            'as_of': context.as_of.isoformat(),
            'context': context.to_dict(),
            'state': source['state'],
            'scenario_state': state,
            'forecast': source['forecast'],
            'demand': selected['demand'],
            'discounts': selected['discounts'],
            'base_plan': {'production': selected['production'], 'orders': selected['orders'], 'simulation': selected['simulation']},
            'comparisons': {'endgame': candidates},
            'decisions': decisions.to_dict(),
            'upstream_reference': str(source_path),
            'observed_totals': observed,
            'missing_or_assumed': source['missing_or_assumed'],
            'processing_sha256': table_hash,
            'input_signature': source['input_signature'],
        }
        if chosen:
            report['selected_endgame'] = chosen
            report['proof'] = prove_simulator.verify(chosen['simulation'])
            report['round_end_expected_profit'] = observed['profit'] + chosen['metrics']['profit']
            report['stress_baseline'] = prove_robustness.assess(
                state, selected['demand'], selected['production'], selected['orders'], rules, calendar, tables, discounts=selected['discounts'], terminal=True
            )
            report['stress_selected'] = prove_robustness.assess(
                state, selected['demand'], chosen['production'], chosen['orders'], rules, calendar, tables, discounts=selected['discounts'], terminal=True
            )
        destination = publish(report, args.output_root, run_id)
        print(f'Endgame 종료 {context.endgame_date} / 추천 {endgame_optimization.recommended_id(candidates)}')
        if chosen:
            print(f"모의 잔여이익 {chosen['metrics']['profit']:,.0f} / Δ {chosen['metrics']['profit_delta_vs_keep']:,.0f} / 과거확정+예상 {report['round_end_expected_profit']:,.0f}")
        print(f'Endgame 검증 결과: {destination.resolve()}')
        return 0 if chosen and report['proof']['passed'] else 1
    if args.mode == 'validate-discount':
        started = perf_counter()
        state = load_state(args.status_file)
        if 'observed_game' not in state:
            raise ValueError('실제 STATUS가 필요합니다')
        rules = load_rules(args.settings_file, json.loads(args.rules_file.read_text()) if args.rules_file else None)
        observed = prove_simulator.validate_game_status(state['observed_game'], rules)
        rules = observed['replay_rules']
        end = context.endgame_date - timedelta(days=0 if rules['end_inclusive'] else 1)
        calendar = MarketCalendar(date(2018, 5, 5), end + timedelta(days=7))
        tables, table_hash = load_tables(args.processing_zip)
        if args.market_file:
            observations, source = load_market(args.market_file, context.as_of, calendar)
        else:
            audits = [
                audit_market_csv(args.p1_csv, 'P1', as_of=context.as_of, p1_holidays=holidays),
                audit_market_csv(args.p2_csv, 'P2', as_of=context.as_of),
            ]
            observations = reference_observations(audits, calendar)
            source = {'role': 'reference_only', 'reason': 'latest connected local CSV, assumed release times; not game demand observations'}
        missing = []
        if parse_date(state['date']) not in (context.as_of.date(), context.as_of.date() + timedelta(days=1)):
            missing.append('STATUS opening date is stale or beyond the next KST day')
        if parse_date(state['snapshot_date']) == context.as_of.date() and context.as_of.hour < 20:
            missing.append('same-day completed snapshot before operation time; intraday availability unverified')
        if not observed['financial_reconciliation']:
            missing.append('STATUS/observed ledger mismatch')
        if context.as_of.hour >= 20 and parse_date(state['snapshot_date']) < context.as_of.date():
            missing.append('20:00 operation passed; latest processed-day snapshot absent')
        forecast = {
            p: benchmark.predict_candidate('wma3.recursive', observations[p], p, context.as_of, parse_date(state['date']), end, calendar)
            for p in PRODUCTS
        }
        if any(not c['selectable'] for c in forecast.values()):
            raise ValueError('종료일까지 사용할 수요예측 부재: ' + str(forecast))
        demand = {p: c['forecast'] for p, c in forecast.items()}
        for p, c in forecast.items():
            expected = context.as_of.date() - timedelta(days=1)
            while p == 'P1' and not calendar.is_session(expected):
                expected -= timedelta(days=1)
            if parse_date(c['training_end']) < expected:
                missing.append(p + ' latest expected close missing')
        scenario_state = deepcopy(state)
        assumed = []
        for row in scenario_state['production']:
            if 'sequence' not in row:
                day = parse_date(row['date'])
                row.update(
                    lot_sizing.sequence_jobs(tables[row['product']][day.strftime('%a').lower()], row['jobs'], 'neh'),
                    simulation_sequence_basis='NEH proxy, original CUSTOM sequence unavailable',
                )
                assumed.append({'date': row['date'], 'product': row['product']})
        if assumed:
            missing.append('future CUSTOM sequences missing; common NEH cost proxy')
        promotions = state['observed_game']['sections']['SALES_PROMOTIONS']
        if promotions['rows']:
            missing.append('promotion history present; causal elasticity not identified from sales alone')
        prod_man_path = PROJECT_ROOT / 'outputs/production_validation/manifest.json'
        ord_man_path = PROJECT_ROOT / 'outputs/ordering_validation/manifest.json'
        if not prod_man_path.exists() or not ord_man_path.exists():
            raise FileNotFoundError('사전 단계 검증 결과(manifest.json)가 누락되었습니다. --mode run 또는 이전 검증 모드를 먼저 실행하십시오.')
        production_manifest = json.loads(prod_man_path.read_text())
        saved_production = json.loads((PROJECT_ROOT / production_manifest['result']).read_text()) if 'result' in production_manifest else None
        if saved_production is None:
            saved_production = json.loads(sorted((PROJECT_ROOT / 'outputs/production_validation').glob('20*/result.json'))[-1].read_text())
        ordering_manifest = json.loads(ord_man_path.read_text())
        saved_ordering = json.loads((PROJECT_ROOT / ordering_manifest['result']).read_text())
        choices = {
            **{k: v for k, v in saved_production['decisions']['selected'].items() if k.startswith('production.')},
            **{k: v for k, v in saved_ordering['decisions']['selected'].items() if k in ('inventory', 'ordering')},
        }
        for choice in args.select:
            stage, identifier = choice.split('=', 1)
            if stage not in ('production.P1', 'production.P2', 'inventory', 'ordering', 'discount'):
                raise ValueError('지원하지 않는 기준 계획 선택')
            if stage != 'discount':
                choices[stage] = identifier
        prod_ids = {p: choices.get('production.' + p, 'daily:neh') for p in PRODUCTS}
        inventory_id = choices.get('inventory', 'lfl.none')
        ordering_id = choices.get('ordering', 'normal_only')
        ratio = safety_stock.read_ratio(args.safety_file)
        cache, production = {}, []
        for p in PRODUCTS:
            policy, sequencer = prod_ids[p].split(':')
            plan, _ = lot_sizing.make_plan(demand[p], scenario_state, p, rules, calendar, tables, policy, sequencer, cache=cache)
            production.extend(plan)
        inventories = inventory_candidates(
            production, scenario_state, date_range(parse_date(state['date']), end), rules, ratio, demand=demand, calendar=calendar, tables=tables
        )
        inventory = next(c for c in inventories if c['id'] == inventory_id)
        ordering = next(c for c in ordering_candidates(inventory, production, scenario_state, demand, rules, calendar, tables, cache) if c['id'] == ordering_id)
        baseline = deepcopy({'production': ordering['production'], 'orders': ordering['orders'], 'simulation': ordering['simulation']})

        def replan(changed):
            return replan_discount(changed, scenario_state, rules, calendar, tables, ratio, prod_ids, inventory_id, ordering_id, cache)

        optimized = discount_optimization.optimize(
            scenario_state,
            demand,
            baseline['production'],
            baseline['orders'],
            rules,
            calendar,
            tables,
            replan=replan,
            as_of=context.as_of,
            endgame=end,
            data_ready=not missing,
            max_seconds=30,
        )
        decisions = Decisions(interactive=args.interactive)
        for stage, identifier in choices.items():
            if stage in STAGES:
                decisions.change(stage, identifier, 'preserved_upstream_policy')
        for choice in args.select:
            stage, identifier = choice.split('=', 1)
            if stage == 'discount':
                decisions.change(stage, identifier)
        selected = decisions.choose('discount', optimized['candidates'], optimized['recommended'])
        input_hash = hashlib.sha256(
            json.dumps(
                {'raw_state': state, 'forecast': forecast, 'as_of': context.as_of.isoformat(), 'end': str(end), 'baseline': baseline, 'rules': rules},
                sort_keys=True,
            ).encode()
        ).hexdigest()
        report = {
            'schema_version': 'iog-discount-validation-v1',
            'run_id': run_id,
            'live_ready': False,
            'operating_mode': 'manual',
            'status': 'user_selected_scenario' if 'discount' in decisions.selected else 'comparison_preview',
            'as_of': context.as_of.isoformat(),
            'context': context.to_dict(),
            'observed_validation': observed,
            'state': state,
            'scenario_state': scenario_state,
            'missing_or_assumed': missing,
            'promotion_history': promotions,
            'forecast': forecast,
            'source': source,
            'base_plan': baseline,
            'discount_search': optimized,
            'decisions': decisions.to_dict(),
            'comparisons': {'discount': optimized['candidates']},
            'input_signature': input_hash,
            'processing_sha256': table_hash,
            'runtime_seconds': perf_counter() - started,
        }
        if selected:
            report['selected_discount'] = selected
            report['endgame_handoff'] = [
                c
                for c in endgame_optimization.compare(
                    scenario_state, selected['demand'], selected['production'], selected['orders'], rules, calendar, tables, context.endgame_date, discounts=selected['discounts']
                )
                if c['id'] == 'keep'
            ]
            report['endgame_handoff_scope'] = 'keep propagation only; Endgame optimization remains the next validation stage'
        destination = publish(report, args.output_root, run_id)
        print(f"KST 판단 {context.as_of.isoformat()} / 다음 날 적용 {optimized['application_date']}")
        print(f"기준 이익 {optimized['baseline_profit']:,.0f} / 추천 {optimized['recommended']} / {optimized['solver']}")
        print(f'부족/가정: {missing}')
        print(f'할인 검증 결과: {destination.resolve()}')
        return 0 if baseline['simulation']['status'] == 'feasible' and selected is not None else 1
    if args.mode == 'validate-ordering':
        inv_man_path = PROJECT_ROOT / 'outputs/inventory_validation/manifest.json'
        if not inv_man_path.exists():
            raise FileNotFoundError('사전 단계 검증 결과(outputs/inventory_validation/manifest.json)가 누락되었습니다. --mode validate-inventory 를 먼저 실행하십시오.')
        manifest = json.loads(inv_man_path.read_text())
        reference_path = args.resume or PROJECT_ROOT / manifest['result']
        reference = json.loads(reference_path.read_text(encoding='utf-8'))
        source = load_state(args.status_file)
        if source['observed_game']['source']['sha256'] != reference['observed_validation']['source']['sha256']:
            raise ValueError('현재 STATUS와 동결 재고 검증 결과가 다릅니다')
        validation = reference['inventory_validation']
        tables, table_hash = load_tables(args.processing_zip)
        cases = prove_simulator.validate_ordering_strategies(validation, reference['observed_validation'], tables, ordering_candidates)
        state, demand, rules = validation['scenario_state'], validation['demand'], validation['rules']
        calendar = MarketCalendar(parse_date(validation['period']['start']), parse_date(validation['period']['end']))
        decisions = Decisions(interactive=args.interactive)
        for choice in args.select:
            stage, identifier = choice.split('=', 1)
            if stage not in ('inventory', 'ordering'):
                raise ValueError('inventory/ordering 선택만 지원합니다')
            decisions.change(stage, identifier)
        inventory = decisions.choose('inventory', validation['candidates'], 'lfl.none')
        candidates = ordering_candidates(inventory, [], state, demand, rules, calendar, tables, {}, fixed_production=True)
        chosen = decisions.choose(
            'ordering',
            candidates,
            next((c['id'] for c in candidates if c['selectable'] and c['metrics']['profit'] == max(x['metrics']['profit'] for x in candidates if x['selectable'])), None),
        )
        report = {
            'schema_version': 'iog-ordering-validation-v1',
            'run_id': run_id,
            'live_ready': False,
            'status': 'user_selected_counterfactual' if 'ordering' in decisions.selected else 'comparison_preview',
            'operating_mode': 'manual',
            'ordering_validation': cases,
            'inventory_reference': str(reference_path),
            'comparisons': {'inventory': validation['candidates'], 'ordering': candidates},
            'decisions': decisions.to_dict(),
            'processing_sha256': table_hash,
            'selected_simulation': chosen['simulation'] if chosen else None,
        }
        if chosen:
            discounts = discount_optimization.compare(state, demand, chosen['production'], chosen['orders'], rules, calendar, tables)
            no_discount = next(c for c in discounts if c['id'] == 'none')
            report['selected_downstream'] = {
                'discount_none': no_discount,
                'endgame': endgame_optimization.compare(
                    state, demand, no_discount['production'], no_discount['orders'], rules, calendar, tables, context.endgame_date, discounts=no_discount['discounts']
                ),
            }
        destination = publish(report, args.output_root, run_id)
        for case in cases['comparisons']:
            basis = '실행 가능 모의값' if case['selectable'] else '불가 경로 진단값(추천 제외)'
            print(
                f"{case['case']}/{case['inventory']}/{case['id']}: {case['status']}, qty={sum(o['quantity'] for o in case['orders'])}, "
                f"solver_ran={case.get('solver_executed', False)}, optimal={case.get('optimal', False)}, {basis}, profit={case['simulation']['totals']['profit']:,.0f}"
            )
        print(f'자재발주 검증 결과: {destination.resolve()}')
        return 0 if cases['passed'] else 1
    if args.mode == 'validate-inventory':
        state = load_state(args.status_file)
        if 'observed_game' not in state:
            raise ValueError('실제 게임 재고·생산계획이 필요합니다')
        overrides = json.loads(args.rules_file.read_text(encoding='utf-8-sig')) if args.rules_file else None
        rules = load_rules(args.settings_file, overrides)
        observed = prove_simulator.validate_game_status(state['observed_game'], rules)
        rules = observed['replay_rules']
        tables, table_hash = load_tables(args.processing_zip)
        planned_dates = [parse_date(row['date']) for row in state['observed_game']['sections']['PRODUCTION_PLANS']['rows'] if row['status'] == 'Planned']
        start, end = parse_date(state['date']), max(planned_dates)
        dates = date_range(start, end)
        calendar = MarketCalendar(start, end)
        reference_path = PROJECT_ROOT / 'outputs/beta_holdout_audit/evaluation.json'
        reference = json.loads(reference_path.read_text(encoding='utf-8'))
        if parse_as_of(reference['origin']).date() >= start:
            raise ValueError('고정 수요 출력이 상태일 이전에 생성돼야 합니다')
        demand = {p: {str(d): reference['results'][p]['predictions']['wma3.recursive']['forecast'][str(d)] for d in dates} for p in PRODUCTS}
        scenario_state = deepcopy(state)
        assumed = []
        for row in scenario_state['production']:
            if 'sequence' not in row:
                day = parse_date(row['date'])
                seq = lot_sizing.sequence_jobs(tables[row['product']][day.strftime('%a').lower()], row['jobs'], 'neh')
                row.update(seq, simulation_sequence_basis='common_NEH_assumption_not_observed_CUSTOM')
                assumed.append({'date': row['date'], 'product': row['product'], 'jobs': row['jobs'], 'makespan': seq['makespan']})
        ratio = safety_stock.read_ratio(args.safety_file)
        residual_path = demand_profile_paths()[2]
        residual_reference = json.loads(residual_path.read_text(encoding='utf-8'))
        residuals = {
            p: {
                (row['origin'], row['target']): row['actual'] - row['prediction']
                for row in residual_reference['results'][p]['records']
                if row['model'] == 'wma3.recursive' and row['split'] == 'validation' and parse_date(row['target']) < start
            }
            for p in PRODUCTS
        }
        common = sorted(set(residuals['P1']) & set(residuals['P2']))
        errors = {m: [sum(rules['bom'][p][m] * residuals[p][key] for p in PRODUCTS) for key in common] for m in MATERIALS}
        candidates = inventory_candidates([], scenario_state, dates, rules, ratio, demand=demand, calendar=calendar, tables=tables, errors=errors)
        for candidate in candidates:
            if 'comparison_simulation' not in candidate:
                continue
            candidate['validation'] = prove_simulator.verify_inventory_plan(candidate, scenario_state, [], rules)
            candidate['selectable'] = candidate['comparison_feasible'] and candidate['validation']['contract_passed']
            candidate['status'] = 'available' if candidate['selectable'] else 'infeasible'
            if candidate['selectable'] and not candidate['id'].endswith('.none'):
                candidate['status'] = 'scenario_only'
            if not candidate['selectable']:
                candidate['reason'] = '고정 생산·발주 납기 조건을 충족하지 못함: ' + str(candidate['comparison_issues'])
        decisions = Decisions(interactive=args.interactive)
        for choice in args.select:
            stage, identifier = choice.split('=', 1)
            if stage != 'inventory':
                raise ValueError('재고 검증에서는 inventory=ID만 선택합니다')
            decisions.change(stage, identifier)
        chosen = decisions.choose('inventory', candidates, best_id(candidates, 'profit', True))
        report = {
            'schema_version': 'iog-inventory-validation-v1',
            'run_id': run_id,
            'status': 'user_selected_counterfactual' if decisions.selected else 'comparison_preview',
            'live_ready': False,
            'operating_mode': 'manual',
            'observed_validation': observed,
            'inventory_validation': {
                'period': {'start': str(start), 'end': str(end)},
                'raw_state': state,
                'scenario_state': scenario_state,
                'demand': demand,
                'ratio': ratio,
                'rules': rules,
                'assumed_sequences': assumed,
                'reference_demand_file': str(reference_path),
                'reference_demand_model': 'wma3.recursive',
                'reference_origin': reference['origin'],
                'reference_demand_sha256': hashlib.sha256(reference_path.read_bytes()).hexdigest(),
                'safety_residual_file': str(residual_path),
                'safety_residual_model': 'wma3.recursive',
                'safety_residual_sha256': hashlib.sha256(residual_path.read_bytes()).hexdigest(),
                'safety_residual_keys': [list(key) for key in common],
                'safety_errors': errors,
                'basis': 'current observed stocks and planned quantities; common assumed NEH sequences and frozen reference forecasts; not realized profit',
                'ordering_scope': 'existing mixed backward scheduler only; ordering optimizer and production replanning not executed',
                'candidates': candidates,
            },
            'comparisons': {'inventory': candidates},
            'decisions': decisions.to_dict(),
            'selected_simulation': chosen['comparison_simulation'] if chosen else None,
            'processing_sha256': table_hash,
        }
        destination = publish(report, args.output_root, run_id)
        for candidate in candidates:
            sim = candidate.get('comparison_simulation')
            if sim:
                basis = '실행 가능 모의값' if candidate['selectable'] else '미실행 요청 제외 진단값(순위 제외)'
                print(f"{candidate['id']}: {candidate['status']}, {basis}, 자재유지비={sim['totals']['material_holding']:,.0f}, 모의이익={sim['totals']['profit']:,.0f}")
        print(f'재고관리 검증 결과: {destination.resolve()}')
        passed = observed['financial_reconciliation'] and all(c['validation']['contract_passed'] for c in candidates if 'validation' in c)
        return 0 if passed else 1
    if args.mode == 'validate-production':
        state = load_state(args.status_file)
        if 'observed_game' not in state:
            raise ValueError('실제 게임 STATUS/장부가 필요합니다')
        overrides = json.loads(args.rules_file.read_text(encoding='utf-8-sig')) if args.rules_file else None
        rules = load_rules(args.settings_file, overrides)
        tables, table_hash = load_tables(args.processing_zip)
        validation = prove_simulator.validate_production_strategies(state['observed_game'], rules, tables)
        decisions = Decisions(interactive=args.interactive)
        for choice in args.select:
            stage, identifier = choice.split('=', 1)
            if stage not in ('production.P1', 'production.P2'):
                raise ValueError('생산 검증에서는 production.P1/P2만 선택합니다')
            decisions.change(stage, identifier)
        chosen = [
            decisions.choose('production.' + p, validation['comparisons'][p], best_id(validation['comparisons'][p], 'production_fg_shortage_cost'))
            for p in PRODUCTS
        ]
        plan = [row for candidate in chosen if candidate for row in candidate['production']]
        cal = MarketCalendar(parse_date(validation['period']['start']), parse_date(validation['period']['end']))
        selected = simulate(validation['opening_state'], validation['demand'], plan, [], validation['rules'], cal, end=validation['period']['end'], tables=tables)
        report = {
            'schema_version': 'iog-production-validation-v1',
            'run_id': run_id,
            'production_validation': validation,
            'comparisons': {'production.' + p: validation['comparisons'][p] for p in PRODUCTS},
            'decisions': decisions.to_dict(),
            'selected_simulation': selected,
            'selected_proof': prove_simulator.verify(selected),
            'processing_sha256': table_hash,
            'status': 'user_selected_counterfactual' if len(decisions.selected) == 2 else 'comparison_preview',
            'live_ready': False,
            'operating_mode': 'manual',
        }
        destination = publish(report, args.output_root, run_id)
        for entry in validation['paired_lot_comparisons']:
            total = entry.get('simulation', {}).get('totals', {})
            print(f"{entry['id']:<24} {entry['status']:<12} profit={total.get('profit')}")
        print(f"선택/미리보기 모의 손익: {selected['totals']['profit']:,.0f}원 / {selected['status']}")
        print(f'생산관리 검증 결과: {destination.resolve()}')
        passed = (
            validation['observed_validation']['financial_reconciliation']
            and all(x['proof']['passed'] for x in validation['fixed_quantity_comparisons'])
            and all(x['stage_cost_matches_full_execution'] for x in validation['paired_lot_comparisons'] if x['status'] == 'feasible')
        )
        return 0 if passed else 1
    if args.mode == 'validate-game':
        state = load_state(args.status_file)
        if 'observed_game' not in state:
            raise ValueError('실제 섹션별 STATUS/원장 데이터가 필요합니다')
        overrides = json.loads(args.rules_file.read_text(encoding='utf-8-sig')) if args.rules_file else None
        rules = load_rules(args.settings_file, overrides)
        game = prove_simulator.validate_game_status(state['observed_game'], rules)
        report = {
            'schema_version': 'iog-game-validation-v1',
            'run_id': run_id,
            'status': game['status'],
            'game_validation': game,
            'state': state,
            'context': context.to_dict(),
            'operating_mode': 'manual',
            'live_ready': False,
            'comparisons': {},
            'environment': inspect_environment(),
        }
        destination = publish(report, args.output_root, run_id)
        totals = game['simulation']['totals']
        print(f"실제 Ledger 검증: {game['status']}")
        print(f"매출 {totals['revenue']:,.0f}원 / 비용 {totals['total_cost']:,.0f}원 / 순이익 {totals['profit']:,.0f}원")
        print(f'결과: {destination.resolve()}')
        return 0 if game['financial_reconciliation'] else 1

    if args.demo_select and not args.demo:
        raise ValueError('--demo-select는 --demo에서만 사용')
    if sum([bool(args.demo), bool(args.market_file), bool(args.reference_research)]) > 1:
        raise ValueError('시세 입력은 demo/market-file/reference-research 중 하나')

    # [핵심 요구사항] 오프라인 폴백 비활성화: 실전 실행(run) 시 시작부터 인터넷 연결 여부를 즉시 확인하고 실패 시 알림 후 중단
    if args.mode == 'run' and not args.demo and not args.market_file and not args.reference_research:
        verify_network_connection(timeout=5.0)

    overrides = json.loads(args.rules_file.read_text(encoding='utf-8-sig')) if args.rules_file else None
    rules = load_rules(args.settings_file, overrides)
    schedule = json.loads(args.calendar_file.read_text(encoding='utf-8-sig')) if args.calendar_file else None
    calendar = MarketCalendar(
        date(2018, 5, 5),
        max(context.endgame_date, context.as_of.date()) + timedelta(days=7),
        holidays=holidays,
        schedule=schedule,
        as_of=context.as_of,
    )
    tables, table_hash = load_tables(args.processing_zip)
    ratio = safety_stock.read_ratio(args.safety_file)
    state, state_error = None, None
    snapshot_review = None
    game_validation = None
    source = {'role': 'missing'}
    observations = {p: [] for p in PRODUCTS}
    if args.demo:
        state, observations = demo_inputs(context, calendar)
        source = {'role': 'synthetic', 'reason': 'deterministic synthetic values, not game observations'}
    else:
        try:
            state = load_state(args.status_file)
            if state.get('snapshot_at') and parse_as_of(state['snapshot_at']) > context.as_of:
                raise ValueError('STATUS snapshot_at이 as-of 이후입니다')
            if state.get('snapshot_date') and parse_date(state['snapshot_date']) > context.as_of.date():
                raise ValueError('관측 게임 상태 날짜가 as-of 이후입니다')
            if state.get('system_date') and parse_date(state['system_date']) > context.as_of.date():
                raise ValueError('게임 시스템 날짜(sys_today)가 as-of 이후입니다')
            if args.mode == 'run':
                context, snapshot_review = state_planning_context(context, state, next_week=args.week == 'next')
            elif parse_date(state.get('system_date') or state['date']) != context.as_of.date():
                raise ValueError('STATUS가 as-of 날짜와 일치하지 않음; 현재 시작 재고로 갱신 필요')
            if snapshot_review:
                print(
                    f"[안내] 시세 조회·예측 기준은 오늘 {context.as_of.date()}로 유지합니다. "
                    f"게임 재고 파일 기준일은 {snapshot_review['state_date']}입니다. 현재 재고 갱신이 필요합니다.",
                    flush=True,
                )
            if 'observed_game' in state:
                game_validation = prove_simulator.validate_game_status(state['observed_game'], rules, calendar, tables)
                if game_validation['financial_reconciliation']:
                    rules.update(purchase_timing='receipt', ordering_timing='receipt')
            if args.mode == 'run' and not snapshot_review:
                state = editable_planning_state(state)
                if state['replaced_future_production']:
                    print(
                        '미래 Planned 생산 ' + str(len(state['replaced_future_production'])) + '건: 원본 보관 후 선택한 생산 전략으로 재계획합니다.',
                        flush=True,
                    )
            missing_sequences = [(r['date'], r['product']) for r in state.get('production', []) if 'sequence' not in r]
            if missing_sequences and not snapshot_review:
                print('미확보: 예정 생산 CUSTOM 순서 ' + str(missing_sequences) + '. 실제 순서를 임의 생성하지 않으며 해당 계획의 실행 가능 검증은 완료할 수 없습니다.', flush=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            state, state_error = None, str(exc)
        if snapshot_review and state is not None:
            state_error = f"게임 재고 파일 {snapshot_review['state_date']} → 오늘 {context.as_of.date()}의 새 파일 대기; 시장 시각은 소급하지 않음"
            state = None
        if state is None and args.interactive and not args.demo:
            print(f'\n[오류] 오늘자 IOG 게임 최신 상태(STATUS) 데이터 미확보로 실행을 중단합니다.\n사유: {state_error}\n게임 포털에서 오늘자 상태 파일(status_raw.txt 또는 status.json)을 갱신한 후 다시 실행하세요.')
            sys.exit(1)
        if args.market_file:
            observations, source = load_market(args.market_file, context.as_of, calendar)
        elif args.reference_research:
            audits = [
                audit_market_csv(args.p1_csv, 'P1', as_of=context.as_of, p1_holidays=holidays),
                audit_market_csv(args.p2_csv, 'P2', as_of=context.as_of),
            ]
            observations = reference_observations(audits, calendar)
            source = {
                'role': 'reference_only',
                'audit': {a.product: a.to_dict() for a in audits},
                'exclusions': [r for a in audits for r in a.exclusions],
                'reason': 'CSV release/timezone inferred for research, not a game-source substitution',
            }
        else:
            observations, source = load_auto_market(
                args, context, calendar, holidays, quote_as_of=snapshot_review['requested_as_of'] if snapshot_review else None
            )
        if state is None:
            print(f'[안내] STATUS 데이터 미확보: {state_error}')

    options = {
        'chronos_checkpoint': str(args.chronos_checkpoint) if args.chronos_checkpoint else None,
        'timesfm_checkpoint': str(args.timesfm_checkpoint) if args.timesfm_checkpoint else None,
        'model_timeout': args.model_timeout,
        'lookup_months': args.months,
    }
    for family, folder in [('chronos', 'models--amazon--chronos-2'), ('timesfm', 'models--google--timesfm-2.5-200m-pytorch')]:
        key = family + '_checkpoint'
        if options[key] is None:
            cached = sorted((Path.home() / '.cache/huggingface/hub' / folder / 'snapshots').glob('*'))
            if cached:
                options[key] = str(cached[-1])
    environment = inspect_environment()
    print(f"실행 Python: {environment['executable']} / 장치: {environment['compute']['device']}", flush=True)
    print('설치 라이브러리: ' + json.dumps(environment['packages'], ensure_ascii=False), flush=True)
    frozen_scores = {}
    adopted_settings = None
    if args.mode == 'run' and not args.demo and state is not None and not args.exogenous_file:
        refresh_exogenous_cache(context.as_of)
        adopted_options, frozen_scores, adopted_settings = adopted_demand_settings(context.as_of)
        options.update(adopted_options)
    if args.exogenous_file:
        options.update(exogenous_data=json.loads(args.exogenous_file.read_text(encoding='utf-8')), enable_beta_features=True)

    if args.mode == 'run' and not args.demo and not args.reference_research and not args.market_file:
        options['enforce_network'] = True

    # [수요예측 조회 기간(개월 수) 사전 확정 및 데이터 구간 동적 설정]
    if options.get('lookup_months') is None and args.interactive and args.mode == 'run':
        chosen_m, _ = prompt_lookup_months(args.interactive, default_months=12)
        options['lookup_months'] = chosen_m
    lookup_m = options.get('lookup_months') or 12
    lookup_days = int(lookup_m) * 30
    options['lookup_months'] = lookup_m
    options['context_window'] = min(1024, max(15, lookup_days))
    cutoff_date = context.as_of.date() - timedelta(days=lookup_days)
    active_observations = {}
    for p in PRODUCTS:
        filtered = [r for r in observations[p] if parse_date(r['date']) >= cutoff_date]
        active_observations[p] = filtered if len(filtered) >= 7 else observations[p]
    effective_backtest_weeks = min(args.backtest_weeks, max(1, (lookup_days - 14) // 7))

    if args.mode in ('ablate', 'optimize-context'):
        if not args.exogenous_file:
            raise ValueError('변수/구간 실험에는 --exogenous-file 필요')
        import os
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['TRANSFORMERS_OFFLINE'] = '1'
        try:
            import torch
            torch.set_num_threads(2)
        except ImportError:
            pass
        data = json.loads(args.exogenous_file.read_text(encoding='utf-8'))
        experiment_options = {k: v for k, v in options.items() if k not in ('exogenous_data', 'enable_beta_features', 'lookup_months')}
        if args.mode == 'optimize-context':
            args.output_root.mkdir(parents=True, exist_ok=True)
            plan = args.output_root / (run_id + '_context_plan.json')
            plan.write_text(json.dumps(benchmark.context_protocol(), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            result = benchmark.context_experiments(
                observations, calendar, context.as_of, exogenous_data=data, **experiment_options, in_process=True, progress=True
            )
            result['frozen_plan_file'] = str(plan)
        else:
            result = benchmark.feature_experiments(
                observations,
                calendar,
                context.as_of,
                data,
                weeks=args.backtest_weeks,
                **experiment_options,
                in_process=True,
                progress=True,
                families=[args.experiment_family] if args.experiment_family else None,
            )
        result.update(run_id=run_id, source=source, operating_mode='manual', live_ready=False, comparisons={}, environment=inspect_environment())
        destination = publish(result, args.output_root, run_id)
        print(f'실험 결과: {destination.resolve()}')
        return 0
    if args.auto_context:
        options['auto_context'] = True
    recover_scores = bool(
        adopted_settings
        and adopted_settings['applied']
        and frozen_scores
        and all(s['status'] == 'unavailable' for s in frozen_scores.values())
        and args.backtest_weeks == 12
    )
    if frozen_scores and args.backtest_weeks == 12 and not recover_scores:
        backtests = frozen_scores
        status = next(iter(backtests.values()))['status']
        print(
            (
                '선정 점수 없음: 실제 추론·선택 계속, 새 점수는 생성하지 않음' if status == 'unavailable'
                else '고정 프로필 재생성 점수 사용(과거 원본 복구 아님)' if status == 'regenerated_fixed_profile_scores'
                else '기존 공통 Walk-forward 선정 점수 재사용(새 백테스트 아님)'
            )
            + ': '
            + str(adopted_settings['score_source']),
            flush=True,
        )
    else:
        print('성적 파일 자동 재생성: 기존 고정 모델·12주 검증 실행' if recover_scores else '공통 주간 walk-forward 검증 중…', flush=True)
        wf_options = {k: v for k, v in options.items() if k != 'lookup_months'}
        validation_options = dict(wf_options, in_process=True, progress=True) if recover_scores else wf_options
        backtests = {
            p: benchmark.walk_forward(
                active_observations[p],
                p,
                calendar,
                context.as_of,
                weeks=effective_backtest_weeks,
                models=options.get('adopted_models', {}).get(p, benchmark.feature_candidate_ids(p) if args.exogenous_file else benchmark.DEMAND_IDS),
                **validation_options,
            )
            for p in PRODUCTS
        }
        if recover_scores:
            profile_path, profile, _ = demand_profile_paths()
            score_path = PROJECT_ROOT / 'outputs/beta_features/recovered/result.json'
            score_path.parent.mkdir(parents=True, exist_ok=True)
            generated = datetime.now(KST).isoformat()
            saved = {
                'schema_version': 'iog-regenerated-fixed-profile-scores',
                'as_of': context.as_of.isoformat(),
                'generated_at': generated,
                'status': 'regenerated_not_original',
                'results': backtests,
                'recovery': {'original_report_recovered': False, 'no_model_or_variable_reselection': True},
            }
            temporary = score_path.with_suffix('.rebuilding.json')
            temporary.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(score_path)
            profile.update(
                recovery_report_path=str(score_path.relative_to(PROJECT_ROOT)),
                recovery_report_sha256=hashlib.sha256(score_path.read_bytes()).hexdigest(),
                recovery_generated_at=generated,
            )
            profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            adopted_settings.update(score_source=str(score_path), score_regenerated_at=generated)
            adopted_settings['missing'] = [m for m in adopted_settings['missing'] if '성적 파일' not in m and '보고서 해시' not in m]
            from model.demand import chronos2, timesfm
            chronos2._PIPELINE_CACHE.clear()
            timesfm._MODEL_CACHE.clear()
            import gc
            gc.collect()
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except ImportError:
                pass
    input_signature = hashlib.sha256(
        json.dumps(
            {
                'observations': observations,
                'state': state,
                'rules': rules,
                'context': context.to_dict(),
                'calendar': calendar.to_dict(),
                'processing': table_hash,
                'ratio': ratio,
                'model_options': {k: v for k, v in options.items() if k != 'lookup_months'},
                'backtest_weeks': args.backtest_weeks,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    previous = json.loads(args.resume.read_text(encoding='utf-8-sig')) if args.resume else {}
    decisions = Decisions(previous.get('decisions'), args.interactive)
    if previous and previous.get('input_signature') != input_signature:
        decisions.history.append({'at': datetime.now(KST).isoformat(), 'event': 'input_changed', 'invalidated': decisions.selected.copy()})
        decisions.selected.clear()
    selected = {}
    if args.demo_select:
        selected = {
            'demand.P1': 'wma3.recursive',
            'demand.P2': 'wma3.recursive',
            'production.P1': 'daily:neh',
            'production.P2': 'daily:neh',
            'inventory': 'lfl.none',
            'ordering': 'supply_replan',
            'discount': 'none',
            'endgame': 'keep',
        }
    for argument in args.select:
        key, sep, value = argument.partition('=')
        if not sep or key not in STAGES:
            raise ValueError(f'선택 형식: STAGE=ID ({argument})')
        selected[key] = value
    for stage in STAGES:
        if stage in selected:
            decisions.change(stage, selected[stage], 'explicit_demo_policy' if args.demo_select else 'user_cli')
    actual_ledger = json.loads(args.ledger_file.read_text(encoding='utf-8-sig')) if args.ledger_file else None
    cache = {}
    if args.mode == 'backtest':
        report = {'status': 'backtest_only', 'comparisons': {}}
    else:
        report = pipeline(
            observations,
            state,
            rules,
            context,
            calendar,
            tables,
            ratio,
            decisions,
            backtests=backtests,
            model_options=options,
            cache=cache,
            actual_ledger=actual_ledger,
        )
    limitations = list(rules['unresolved'])
    if source['role'] != 'game':
        limitations.append('game_market_source_not_verified')
    if not calendar.verified:
        limitations.append('calendar_not_officially_verified')
    if state is None:
        limitations.append('missing_status: ' + str(state_error))
    if snapshot_review:
        limitations.append('stale_game_inventory')
    if args.demo:
        limitations.append('synthetic_demo')
    if not report.get('all_stages_selected'):
        limitations.append('user_selection_incomplete')
    if not report.get('prove', {}).get('passed'):
        limitations.append('plan_not_proven_feasible')
    if any(
        c.get('training_gaps')
        for stage, rows in report.get('comparisons', {}).items()
        if stage.startswith('demand.')
        for c in rows
        if c['id'] == decisions.preview.get(stage, {}).get('id')
    ):
        limitations.append('selected_demand_training_gaps')
    if decisions.selected.get('inventory', '').endswith('.ratio') and not rules['resolution_evidence'].get('safety_ratio_meaning'):
        limitations.append('safety_ratio_meaning_unverified')
    if decisions.selected.get('inventory', '').endswith('.normal') and not rules['resolution_evidence'].get('safety_error_distribution'):
        limitations.append('safety_error_distribution_unverified')
    if source.get('fatal_duplicates'):
        limitations.append('market_duplicate_observations')
    if source['role'] == 'game':
        for p in PRODUCTS:
            metadata = source.get('metadata', {}).get(p, {})
            if metadata.get('currency') != ('KRW' if p == 'P1' else 'USD'):
                limitations.append(p + '_currency_unverified')
            if metadata.get('availability_verified') is not True:
                limitations.append(p + '_publication_time_unverified')
            if p == 'P1' and metadata.get('price_kind') != 'unadjusted_regular_close':
                limitations.append('P1_unadjusted_regular_close_unverified')
    if state and not args.demo:
        if not state.get('snapshot_at') or not state.get('inventory_basis') == 'opening_of_state_date':
            limitations.append('status_snapshot_timing_unverified')
        limitations.extend('status_unverified:' + item for item in state.get('unverified', []))
    if game_validation is not None:
        report['game_validation'] = game_validation
        report['observed_totals'] = game_validation['simulation']['totals']
        if report.get('final'):
            report['expected_round_profit'] = report['observed_totals']['profit'] + report['final']['metrics']['profit']
        if not game_validation['financial_reconciliation']:
            limitations.append('observed_game_reconciliation_failed')
    if adopted_settings is not None:
        report['adopted_demand_settings'] = adopted_settings
        limitations.extend(adopted_settings['missing'])
    report.update(
        schema_version='iog-dss-v2',
        run_id=run_id,
        context=context.to_dict(),
        rules=rules,
        source=source,
        calendar=calendar.to_dict(),
        state=state,
        state_error=state_error,
        snapshot_review=snapshot_review,
        input_signature=input_signature,
        processing_sha256=table_hash,
        backtests=backtests,
        decisions=decisions.to_dict(),
        environment=inspect_environment(),
        limitations=limitations,
        live_ready=not limitations,
        operating_mode='manual',
    )
    report['game_inputs_ready'] = bool(
        not args.demo
        and not snapshot_review
        and state is not None
        and report.get('final')
        and report.get('all_stages_selected')
        and report.get('prove', {}).get('passed')
        and (game_validation is None or game_validation['financial_reconciliation'])
    )
    report['selected_base_demand'] = {
        p: next(
            (c.get('forecast', {}) for c in report['comparisons'].get('demand.' + p, []) if c['id'] == decisions.preview.get('demand.' + p, {}).get('id')),
            {},
        )
        for p in PRODUCTS
    }
    turnaround_data = None
    if report.get('final') and not args.demo:
        from result.turnaround import (
            prompt_turnaround_selection,
            derive_turnaround_plan,
            compute_target_safety_stock,
        )

        # D-8 게이팅: 종료일까지 남은 달력일 계산
        _days_to_endgame: int | None = None
        _endgame_raw = (report.get('context') or {}).get('endgame_date')
        _as_of_raw = (report.get('context') or {}).get('as_of')
        if _endgame_raw and _as_of_raw:
            try:
                from settings.time import parse_date as _pd
                _days_to_endgame = (_pd(str(_endgame_raw)[:10]) - _pd(str(_as_of_raw)[:10])).days
            except Exception:
                pass
        _endgame_eligible = _days_to_endgame is not None and _days_to_endgame <= 8

        # 최상위 메뉴: 정상 운영 / 턴어라운드 / 엔드게임
        top_choice = '1'
        if args.interactive:
            print("\n" + "=" * 70)
            print("▶ [다음 단계 선택] 기본 최적화 계획이 완성되었습니다.")
            print("  1. 정상 운영  — 기본 계획 그대로 발행")
            print("  2. 턴어라운드 — 안전재고 결손 갭 복원 · 생산 재스케줄링")
            if _endgame_eligible:
                print("  3. 엔드게임   — 소진형 계획 + D-8 5% 소진 할인 허용")
            else:
                _d_str = f"{_days_to_endgame}일 남음" if _days_to_endgame is not None else "날짜 미상"
                print(f"  3. 엔드게임   [비활성 — 종료까지 {_d_str}, D-8 이후에만 활성화]")
            print("=" * 70)
            try:
                top_choice = input("선택 (1~3 / Enter=1번 정상 운영): ").strip() or '1'
            except (EOFError, KeyboardInterrupt):
                top_choice = '1'

        if top_choice == '2':
            t_config = prompt_turnaround_selection(report, interactive=args.interactive)
            if t_config and t_config.get('enabled'):
                try:
                    turnaround_data = derive_turnaround_plan(report, t_config, rules, calendar, tables)
                    print(f"  → 턴어라운드 플랜 계산 완료 ({t_config['intensity_label']})")
                except Exception as exc:
                    print(f"  ⚠ 턴어라운드 재계산 실패: {exc} (일반 보고서만 단독 발행합니다)")
        elif top_choice == '3':
            if _endgame_eligible:
                _p1_ss = compute_target_safety_stock('P1', report, rules)
                _p2_ss = compute_target_safety_stock('P2', report, rules)
                eg_config = {
                    'enabled': True,
                    'products': ['P1', 'P2'],
                    'buffer_jobs': {'P1': 0, 'P2': 0},
                    'buffer_units': {'P1': 0, 'P2': 0},
                    'ss_info': {'P1': _p1_ss, 'P2': _p2_ss},
                    'allow_endgame_liquidation_discount': True,
                    'intensity_label': 'Endgame 소진형 (D-8 소진 할인 5% 허용)',
                }
                try:
                    turnaround_data = derive_turnaround_plan(report, eg_config, rules, calendar, tables)
                    print("  → 엔드게임 플랜 계산 완료 (D-8 소진 할인 허용)")
                except Exception as exc:
                    print(f"  ⚠ 엔드게임 재계산 실패: {exc} (일반 보고서만 단독 발행합니다)")
            else:
                print(f"  ⚠ 엔드게임 모드: 종료까지 {_days_to_endgame}일 남아 D-8 이후에만 활성화됩니다.")

    destination = publish(report, args.output_root, run_id, turnaround_data=turnaround_data)
    html_path = destination / 'manual_instructions.html'

    totals = (report.get('final') or {}).get('metrics')
    if totals:
        print(f"\n[실행 결과 요약] 예상 순이익: {totals.get('profit', 0):,.0f}원 (매출: {totals.get('revenue', 0):,.0f}원 / 총비용: {totals.get('total_cost', 0):,.0f}원)")
    bep = (turnaround_data or {}).get('bep_analysis') or report.get('bep_analysis')
    if bep:
        bep_d = bep.get('bep_date') or '기간 내 미달성'
        stab_d = bep.get('stabilization_date') or '기간 내 미달성'
        final_p = bep.get('final_profit', 0.0)
        sign_p = f'+{final_p:,.0f}원' if final_p >= 0 else f'{final_p:,.0f}원'
        print(f"[손익 전환(BEP) 로드맵] 최종 예상 누적 손익: {sign_p} | 최초 흑자 전환: {bep_d} | 영구 흑자 안정화: {stab_d}")

    print('\n' + '=' * 70)
    print('made by kgu-kmsb07 (IOG 4.2 Turnaround & Endgame Edition)')
    t_html = destination / 'turnaround.html'
    t_csv = destination / 'turnaround.csv'
    t_weekly_csv = destination / 'weekly_turnaround.csv'
    if not t_html.exists():
        t_html = destination / 'manual_instructions.html'
    if not t_csv.exists():
        t_csv = destination / 'manual_instructions.csv'
    if not t_weekly_csv.exists():
        t_weekly_csv = destination / 'weekly_instructions.csv'

    print(f"• 전체 지침 CSV: {t_csv}")
    print(f"• 주간 지침 CSV (토요일 입력용): {t_weekly_csv}")
    if t_html.exists():
        print(f"• 최종 보고서 HTML: {t_html.resolve()}")
    else:
        print("• 최종 보고서 HTML: (전략 확정 시 생성)")
    if args.interactive and not args.demo:
        from result.manual_report import open_manual_report
        opened = open_manual_report(t_html)
        print('  → 턴어라운드 보고서 브라우저 열기 완료' if opened else '  → 브라우저 자동 열기 불가: 위 HTML 파일을 직접 열어주세요.')
    print('=' * 70)
    return 0


def main(argv: list[str] | None = None) -> int:
    is_direct_run = argv is None and len(sys.argv) <= 1
    parser = make_parser()
    args = parser.parse_args(argv)

    if is_direct_run:
        args.mode = 'run'
        args.interactive = True
        print('=' * 80)
        print('IOG 4.2 (KGU-kmsb07, Turnaround & Endgame Edition)')
        print('수요예측 → 안전재고/리스크 풀링 → MRP 자재수급 → 발주·생산 스케줄링 → 청산 리포트')
        print('=' * 80)

    exit_code = 0
    try:
        try:
            context = build_context(
                as_of=args.as_of,
                game_date=parse_date(args.game_date) if args.game_date else None,
                endgame_date=parse_date(args.endgame_file.read_text(encoding='utf-8-sig').strip()),
                next_week=args.week == 'next',
            )
            holidays, holiday_info = read_holidays(args.p1_holidays)
        except (OSError, ValueError, OverflowError) as exc:
            parser.error(str(exc))
        if args.mode != 'audit' or args.demo:
            try:
                exit_code = run_application(args, context, holidays)
            except (OSError, ValueError, KeyError, TypeError, ConnectionError) as exc:
                print(f'입력/실행 오류: {exc}', file=sys.stderr)
                exit_code = 2
        else:
            audits = [
                audit_market_csv(args.p1_csv, 'P1', as_of=context.as_of, p1_holidays=holidays if args.p1_holidays is not None else None),
                audit_market_csv(args.p2_csv, 'P2', as_of=context.as_of),
            ]
            generated_at = datetime.now(KST)
            run_id = generated_at.strftime('%Y%m%dT%H%M%S%f') + '_' + uuid4().hex[:8]
            report = {
                'schema_version': 'iog-input-audit-v1',
                'run_id': run_id,
                'generated_at': generated_at.isoformat(),
                'python_version': sys.version.split()[0],
                'status': 'failed' if any(audit.has_errors for audit in audits) else 'needs_review',
                'execution_stage': 'time_and_market_input_audit_only',
                'operating_mode': 'manual',
                'forecast_ready': False,
                'context': context.to_dict(),
                'p1_holiday_source': holiday_info,
                'products': {audit.product: audit.to_dict() for audit in audits},
                'limitations': [
                    '종가 확정·공개시각·통화·시장 원천 정합성은 미검증이며 당일 관측은 제외합니다.',
                    '휴장일 목록의 전체 범위·과거 공지 시각과 P2 캔들 마감·게임 적용일은 미검증입니다.',
                    '게임 STATUS·손익·수요모델·전략 선택 기능은 구현 범위에 포함되지 않습니다.',
                ],
            }
            try:
                destination = save_audit(report, audits, args.output_root, run_id)
            except OSError as exc:
                print(f'결과 저장 실패: {exc}', file=sys.stderr)
                exit_code = 2
            else:
                print(f"입력 점검: {report['status']} (예측·실전 권고 가능 판정 아님)")
                print(f'계획 주간: {context.plan_start} ~ {context.plan_end} / KST 기준시각: {context.as_of.isoformat()}')
                for audit in audits:
                    print(
                        f'{audit.product}: 읽은 행 {audit.rows_read}, 날짜 정책 통과 {audit.date_policy_retained_rows}, '
                        f'보관 후보 {len(audit.observations)}, 제외 {len(audit.exclusions)}'
                    )
                print(f'결과: {destination.resolve()}')
                exit_code = 1 if any(audit.has_errors for audit in audits) else 0
    finally:
        if is_direct_run:
            print('\n' + '=' * 70)
            print('made by kgu-kmsb07 (IOG 4.2 Turnaround & Endgame Edition)')
            print('프로그램 실행이 완료되었습니다.')
            print('=' * 70)
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
