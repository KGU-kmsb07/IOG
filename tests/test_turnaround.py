import csv
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

import IOG
from model.production.makespan import load_tables
from result.profit import load_rules
from result.turnaround import (
    derive_turnaround_plan,
    prompt_turnaround_selection,
    render_turnaround_card_html,
)
from settings.time import MarketCalendar


class TurnaroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules(IOG.PROJECT_ROOT / "userinput/professor's files/IOG_program_setting.txt")
        cls.tables, _ = load_tables(IOG.PROJECT_ROOT / "userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        cls.calendar = MarketCalendar(date(2026, 11, 11), date(2026, 12, 4))

    def sample_report(self):
        inventory = {'P1': 0, 'P2': 15664, 'M1': 445000, 'M2': 120000, 'M3': 144000}
        days = [str(date(2026, 11, 11) + timedelta(days=i)) for i in range(14)]
        demand = {
            'P1': {d: 185000 for d in days if date.fromisoformat(d).weekday() < 5},
            'P2': {d: 90000 for d in days},
        }
        prod = [
            {'date': d, 'product': 'P1', 'jobs': 185, 'sequence': list(range(1, 186)), 'makespan': 10500}
            for d in sorted(demand['P1'].keys())
        ] + [
            {'date': d, 'product': 'P2', 'jobs': 90, 'sequence': list(range(1, 91)), 'makespan': 6000}
            for d in sorted(demand['P2'].keys())
        ]
        orders = [
            {'date': '2026-11-11', 'material': 'M2', 'mode': 'normal', 'quantity': 1000000, 'arrival': '2026-11-19'}
        ]
        discounts = {'P1': {d: 0.0 for d in days}, 'P2': {d: 0.0 for d in days}}
        return {
            'game_inputs_ready': True,
            'all_stages_selected': True,
            'live_ready': True,
            'status': 'selected_scenario',
            'context': {
                'as_of': '2026-11-11T10:00:00+09:00',
                'game_date': '2026-11-11',
                'endgame_date': '2026-12-04',
                'plan_start': '2026-11-11',
                'plan_end': '2026-11-24',
            },
            'state': {
                'date': '2026-11-11',
                'inventory': inventory,
                'orders': [],
                'production': [],
                'snapshot_date': '2026-11-11',
            },
            'rules': self.rules,
            'calendar': self.calendar.to_dict(),
            'decisions': {
                'selected': {
                    'demand.P1': 'wma3.fixed',
                    'demand.P2': 'lightgbm',
                    'inventory': 'eoq.newsvendor',
                    'ordering': 'milp',
                    'production.P1': 'daily:neh',
                    'production.P2': 'daily:neh',
                    'discount': 'none',
                    'endgame': 'keep',
                }
            },
            'comparisons': {},
            'observed_totals': {'profit': -29183990},
            'selected_base_demand': demand,
            'final': {
                'metrics': {'revenue': 500000000, 'total_cost': 350000000, 'profit': 150000000},
                'demand': demand,
                'production': prod,
                'orders': orders,
                'discounts': discounts,
                'simulation': {
                    'totals': {'revenue': 500000000, 'total_cost': 350000000, 'profit': 150000000},
                    'ledger': [
                        {'date': '2026-11-11', 'revenue': 40000000, 'profit': 15000000},
                        {'date': '2026-11-12', 'revenue': 40000000, 'profit': -25000000},
                        {'date': '2026-11-13', 'revenue': 40000000, 'profit': 15000000},
                        {'date': '2026-11-14', 'revenue': 10000000, 'profit': 5000000},
                        {'date': '2026-11-15', 'revenue': 10000000, 'profit': 5000000},
                        {'date': '2026-11-16', 'revenue': 40000000, 'profit': 15000000},
                        {'date': '2026-11-17', 'revenue': 40000000, 'profit': -30000000},
                        {'date': '2026-11-18', 'revenue': 40000000, 'profit': 15000000},
                        {'date': '2026-11-19', 'revenue': 40000000, 'profit': 18000000},
                        {'date': '2026-11-20', 'revenue': 40000000, 'profit': 18000000},
                    ],
                    'daily': [{'date': '2026-11-11', 'closing': inventory}],
                    'closing_inventory': inventory,
                },
            },
        }

    def test_prompt_turnaround_non_interactive_defaults_to_p1_rapid_recovery(self):
        report = self.sample_report()
        cfg = prompt_turnaround_selection(report, interactive=False)
        self.assertIsNotNone(cfg)
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['products'], ['P1'])
        self.assertGreater(cfg['buffer_jobs']['P1'], 0)
        self.assertEqual(cfg['buffer_jobs']['P1'], cfg['ss_info']['P1']['target_jobs'])
        self.assertEqual(cfg['buffer_units']['P1'], cfg['ss_info']['P1']['target_ss'])
        self.assertIn('신속 복원', cfg['intensity_label'])

    def test_derive_turnaround_plan_resequences_jobs_and_finds_bep(self):
        report = self.sample_report()
        cfg = {
            'enabled': True,
            'products': ['P1'],
            'buffer_jobs': {'P1': 20, 'P2': 0},
            'buffer_units': {'P1': 20000, 'P2': 0},
            'intensity_label': '철벽 방어형 (+20,000개 / 20 Jobs)',
        }
        turnaround = derive_turnaround_plan(report, cfg, self.rules, self.calendar, self.tables)
        self.assertIn('final', turnaround)
        self.assertIn('bep_analysis', turnaround)

        final = turnaround['final']
        # Check P1 jobs front-loaded (+20 Jobs) on Day 1 to fill cushion, then auto-taper to normal 185
        p1_prods = [r for r in final['production'] if r['product'] == 'P1']
        self.assertEqual(p1_prods[0]['jobs'], 205)
        self.assertEqual(p1_prods[1]['jobs'], 185)
        self.assertEqual(p1_prods[2]['jobs'], 185)
        # Check sequence length and valid permutation on Day 1
        self.assertEqual(len(p1_prods[0]['sequence']), 205)
        self.assertEqual(sorted(p1_prods[0]['sequence']), list(range(1, 206)))
        self.assertGreater(p1_prods[0]['makespan'], 10500)

        # Check discounts locked to 0.00
        for p in ('P1', 'P2'):
            for d, rate in final['discounts'][p].items():
                self.assertEqual(float(rate), 0.0)

        # Check BEP analysis
        bep = turnaround['bep_analysis']
        self.assertEqual(bep['initial_loss'], -29183990)
        self.assertIn('bep_date', bep)
        self.assertIn('stabilization_date', bep)
        self.assertGreater(len(bep['trajectory']), 0)

    def test_render_turnaround_card_html_contains_critical_sections(self):
        report = self.sample_report()
        cfg = {
            'enabled': True,
            'products': ['P1'],
            'buffer_jobs': {'P1': 15, 'P2': 0},
            'buffer_units': {'P1': 15000, 'P2': 0},
            'intensity_label': '균형형 (+15,000개 / 15 Jobs)',
        }
        turnaround = derive_turnaround_plan(report, cfg, self.rules, self.calendar, self.tables)
        card_html = render_turnaround_card_html(turnaround)
        self.assertIn('IOG 4.0 TURNAROUND ROADMAP', card_html)
        self.assertIn('턴어라운드 흑자 로드맵 & 누적 손익 안정화 분석', card_html)
        self.assertIn('흑자 전환(BEP) 돌파 예상일', card_html)
        self.assertIn('영구 흑자 안정화 안착일', card_html)
        self.assertIn('일자별 손익 회복 궤적표', card_html)

    def test_publish_dual_reports(self):
        report = self.sample_report()
        cfg = {
            'enabled': True,
            'products': ['P1'],
            'buffer_jobs': {'P1': 20, 'P2': 0},
            'buffer_units': {'P1': 20000, 'P2': 0},
            'intensity_label': '철벽 방어형 (+20,000개 / 20 Jobs)',
        }
        turnaround = derive_turnaround_plan(report, cfg, self.rules, self.calendar, self.tables)

        with tempfile.TemporaryDirectory() as tmp:
            dest = IOG.publish(report, Path(tmp), 'dual-test', turnaround_data=turnaround)
            
            # 1. Base files
            self.assertTrue((dest / 'manual_instructions.html').exists())
            self.assertTrue((dest / 'manual_instructions.csv').exists())
            
            # 2. General (일반) files
            self.assertTrue((dest / 'manual_instructions_(일반).html').exists())
            self.assertTrue((dest / 'manual_instructions_(일반).csv').exists())
            self.assertTrue((dest / 'weekly_instructions_(일반).csv').exists())
            normal_html = (dest / 'manual_instructions_(일반).html').read_text(encoding='utf-8')
            self.assertIn('입력값 + 참고자료 (일반)', normal_html)
            self.assertNotIn('turnaround-hero-card', normal_html)
            
            # 3. Turnaround (턴어라운드) files
            self.assertTrue((dest / 'manual_instructions_(턴어라운드).html').exists())
            self.assertTrue((dest / 'manual_instructions_(턴어라운드).csv').exists())
            self.assertTrue((dest / 'weekly_instructions_(턴어라운드).csv').exists())
            turnaround_html = (dest / 'manual_instructions_(턴어라운드).html').read_text(encoding='utf-8')
            self.assertIn('입력값 + 참고자료 (턴어라운드)', turnaround_html)
            self.assertIn('turnaround-hero-card', turnaround_html)
            self.assertIn('IOG 4.0 TURNAROUND ROADMAP', turnaround_html)
            
            # 4. Check CSV quantities reflect buffer difference
            with (dest / 'manual_instructions_(일반).csv').open(encoding='utf-8-sig') as h:
                n_rows = [r for r in csv.DictReader(h) if r['kind'] == 'production' and r['target'] == 'P1']
            with (dest / 'manual_instructions_(턴어라운드).csv').open(encoding='utf-8-sig') as h:
                t_rows = [r for r in csv.DictReader(h) if r['kind'] == 'production' and r['target'] == 'P1']
                
            self.assertEqual(int(n_rows[0]['jobs']), 185)
            self.assertEqual(int(t_rows[0]['jobs']), 205)

    def test_dynamic_cushion_deficit_gap_auto_tapering(self):
        """재고가 채워지면 추가 증량이 0으로 자동 소멸하고, 중간 수요 급등 시에만 필요한 만큼 재가동되는지 검증."""
        report = self.sample_report()
        # Day 3(index 2)에 수요 급증 시나리오 설정
        p1_dates = sorted(report['selected_base_demand']['P1'].keys())
        day3 = p1_dates[2]
        report['final']['demand']['P1'][day3] = 195000  # 10,000개 수요 급증
        report['selected_base_demand']['P1'][day3] = 195000

        cfg = {
            'enabled': True,
            'products': ['P1'],
            'buffer_jobs': {'P1': 20, 'P2': 0},
            'buffer_units': {'P1': 20000, 'P2': 0},
            'intensity_label': '동적 안전재고 갭 테스트',
        }
        turnaround = derive_turnaround_plan(report, cfg, self.rules, self.calendar, self.tables)
        p1_prods = [r for r in turnaround['final']['production'] if r['product'] == 'P1']

        # Day 1: 재고 0개에서 20,000개 쿠션 충전 (+20 Jobs -> 205)
        self.assertEqual(p1_prods[0]['jobs'], 205)
        # Day 2: 쿠션 충전 완료 상태 유지 -> 0 Jobs 추가 (기본 185)
        self.assertEqual(p1_prods[1]['jobs'], 185)
        # Day 3: 수요 10,000개 급증으로 쿠션 결손 발생 -> 정확히 +10 Jobs만 동적 가동 (185 + 10 = 195)
        self.assertEqual(p1_prods[2]['jobs'], 195)
        # Day 4: 다시 쿠션 회복 완료 -> 0 Jobs 추가 (기본 185)
        self.assertEqual(p1_prods[3]['jobs'], 185)

    def test_dynamic_turnaround_recommendation_all_four_gap_cases(self):
        """P1·P2 결손 상태에 따라 턴어라운드 (추천)이 1/2/3/4번으로 유동 변경되는지 검증."""
        from copy import deepcopy
        import contextlib
        import io
        from unittest.mock import patch

        cases = [
            ({'P1': 0, 'P2': 50000}, 1, ['P1']),
            ({'P1': 50000, 'P2': 0}, 2, ['P2']),
            ({'P1': 0, 'P2': 0}, 3, ['P1', 'P2']),
            ({'P1': 50000, 'P2': 50000}, 4, None),
        ]
        for inv, expected_num, expected_products in cases:
            with self.subTest(expected_num=expected_num):
                rep = deepcopy(self.sample_report())
                rep['state']['inventory'].update(inv)
                cfg_auto = prompt_turnaround_selection(rep, interactive=False)
                if expected_products is None:
                    self.assertIsNone(cfg_auto)
                else:
                    self.assertEqual(cfg_auto['products'], expected_products)
                out = io.StringIO()
                with patch('builtins.input', return_value='') as mock_input, contextlib.redirect_stdout(out):
                    cfg_enter = prompt_turnaround_selection(rep, interactive=True)
                txt = out.getvalue()
                rec_lines = [line for line in txt.splitlines() if line.strip().startswith(f'{expected_num}.')]
                other_lines = [
                    line for line in txt.splitlines()
                    if line.strip()[:2] in {'1.', '2.', '3.', '4.'} and not line.strip().startswith(f'{expected_num}.')
                ]
                self.assertEqual(len(rec_lines), 1)
                self.assertIn('(추천)', rec_lines[0])
                self.assertTrue(all('(추천)' not in line for line in other_lines))
                self.assertIn(f'Enter={expected_num}번 (추천)', mock_input.call_args[0][0])
                if expected_products is None:
                    self.assertIsNone(cfg_enter)
                else:
                    self.assertEqual(cfg_enter['products'], expected_products)

    def test_poq_cash_cap_and_staggered_ordering_prevent_collisions(self):
        """POQ+ 현금흐름 캡 분할 및 staggered 도착일 분산이 한도 내에서 실행 가능 발주를 생성하는지 검증."""
        from copy import deepcopy
        from model.inventory import mrp
        from model.ordering import normal_emergency
        from result.profit import MATERIALS

        rep = deepcopy(self.sample_report())
        state = rep['state']
        state['inventory'] = {'P1': 0, 'P2': 0, 'M1': 600000, 'M2': 4000000, 'M3': 300000}
        dates = [date.fromisoformat(d) for d in sorted(rep['final']['demand']['P1'])]
        req = mrp.requirements(rep['final']['production'], state, dates, self.rules, buffer={m: 0 for m in MATERIALS})
        receipts = mrp.receipt_lots(req, state, self.rules, method='poq')

        setup_sum = sum(float(v) for v in self.rules['setup'].values())
        reg_line_labor = (float(self.rules['regular_capacity']) / 100.0) * float(self.rules['labor_per_100'])
        weekday_cap = setup_sum + len(MATERIALS) * reg_line_labor

        for m in MATERIALS:
            for row in receipts[m]:
                pay = row['quantity'] * self.rules['unit_cost'][m]['normal'] + self.rules['order_cost'][m]['normal']
                self.assertLessEqual(pay, weekday_cap)

        res = normal_emergency.execute('staggered', receipts, state, self.rules, str(dates[-1]), allow_urgent=True)
        self.assertEqual(res['status'], 'feasible')
        self.assertGreaterEqual(len(res['orders']), 3)
        pay_by_arrival = {}
        for o in res['orders']:
            c = o['quantity'] * self.rules['unit_cost'][o['material']][o['mode']] + self.rules['order_cost'][o['material']][o['mode']]
            pay_by_arrival[o['arrival']] = pay_by_arrival.get(o['arrival'], 0.0) + c
        self.assertTrue(all(total <= weekday_cap for total in pay_by_arrival.values()))


if __name__ == '__main__':
    unittest.main()
