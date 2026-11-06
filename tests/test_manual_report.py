"""HTML exports existing decisions without running planning algorithms."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import IOG
from result.manual_report import read_instructions, today_summary, open_manual_report


class ManualReportTests(unittest.TestCase):
    def test_forecasts_align_dates_models_missing_closed_days_and_totals(self):
        report=self.report();report['context']['endgame_date']='2026-11-09'
        report['decisions']['selected'].update({'demand.P1':'wma3.fixed','demand.P2':'lightgbm'})
        report['selected_base_demand']={'P1':{'2026-11-06':1200,'2026-11-07':0},
            'P2':{'2026-11-06':2000,'2026-11-07':2100,'2026-11-09':2200}}
        before=deepcopy(report)
        with tempfile.TemporaryDirectory() as tmp,patch.object(IOG,'compare_operational_demand',side_effect=AssertionError('no forecasting')):
            dest=IOG.publish(report,Path(tmp),'forecast-layout')
            text=(dest/'manual_instructions.html').read_text()
        forecast=text.split('<section id="reference"',1)[1].split('</section>',1)[0]
        self.assertNotIn('<details',forecast)
        self.assertIn('<div id="demand-forecast">',forecast)
        self.assertIn('<details id="profit">',text)
        self.assertIn('P1: wma3.fixed(3일 가중이동평균·고정)',forecast)
        self.assertIn('P2: lightgbm(',forecast)
        self.assertIn('<th>날짜</th><th>P1 예측 수요(개)</th><th>P2 예측 수요(개)</th>',forecast)
        days=['2026-11-06','2026-11-07','2026-11-08','2026-11-09']
        positions=[forecast.index('data-forecast-date="'+day+'"') for day in days]
        self.assertEqual(positions,sorted(positions))
        missing_day=forecast.split('data-forecast-date="2026-11-08"',1)[1].split('</tr>',1)[0]
        self.assertIn('미제공 · 비거래일',missing_day)
        self.assertNotIn('data-value="0"',missing_day)
        closed_day=forecast.split('data-forecast-date="2026-11-07"',1)[1].split('</tr>',1)[0]
        self.assertIn('data-value="0"',closed_day);self.assertIn('비거래일',closed_day)
        total=forecast.split('class="forecast-total"',1)[1]
        self.assertIn('1,200',total);self.assertIn('6,300',total)
        self.assertIn('부분 합계',total)
        self.assertEqual(report,before)

    def report(self):
        inventory=dict(P1=5,P2=6,M1=7,M2=8,M3=9)
        return dict(game_inputs_ready=True,all_stages_selected=True,live_ready=False,
            context=dict(as_of='2026-11-05T10:00:00+09:00',game_date='2026-11-05',endgame_date='2026-12-04',
                         plan_start='2026-11-08',plan_end='2026-11-14'),
            state=dict(inventory=inventory,orders=[],production=[],snapshot_date='2026-11-04'),
            rules=dict(items_per_job=1000),status='selected_scenario',prove=dict(passed=True),
            decisions=dict(selected={'demand.P1':'naive','discount':'none'}),
            comparisons={},limitations=['terminal_settlement'],profit_comparison=dict(total_delta=0),
            selected_base_demand={'P1':{'2026-11-05':2000},'P2':{'2026-11-06':1000}},
            final=dict(metrics=dict(revenue=123,total_cost=10,profit=113),
                production=[dict(date='2026-11-05',product='P1',jobs=2,sequence=[2,1]),
                            dict(date='2026-11-06',product='P2',jobs=1,sequence=[1])],
                orders=[dict(date='2026-11-05',material='M2',mode='urgent',quantity=500,arrival='2026-11-07')],
                discounts={'P1':{'2026-11-06':.05},'P2':{'2026-11-06':0}},
                simulation=dict(ledger=[dict(date='2026-11-05',profit=113)],
                    daily=[dict(date='2026-11-05',closing=inventory)],closing_inventory=inventory)))

    def test_publish_generates_exact_inputs_and_does_not_run_algorithms(self):
        report=self.report();before=deepcopy(report)
        with tempfile.TemporaryDirectory() as tmp,patch.object(IOG,'simulate',side_effect=AssertionError('no recalculation')):
            dest=IOG.publish(report,Path(tmp),'html-test')
            text=(dest/'manual_instructions.html').read_text()
            _,rows=read_instructions(report,dest)
            summary='\n'.join(today_summary(report,rows))
        self.assertEqual(report,before)
        self.assertIn('2,1</textarea>',text);self.assertIn('data-value="500">500</strong>',text)
        self.assertIn('2026-11-07',text);self.assertIn('data-value="0.05">0.05</strong>',text)
        self.assertIn('잔여 기간 예상 순이익',text);self.assertIn('113</td>',text)
        self.assertIn('P1 생산: 2,000개',summary);self.assertNotIn('P2 생산',summary)
        self.assertIn('2026-11-06 적용 P1 할인: 5%',summary)
        self.assertIn('입력할 항목 없음',text)

    def test_unselected_preview_has_no_manual_html_and_selected_preview_warns(self):
        report=self.report();report.update(game_inputs_ready=False,all_stages_selected=False)
        with tempfile.TemporaryDirectory() as tmp:
            preview=IOG.publish(report,Path(tmp),'preview')
            self.assertFalse((preview/'manual_instructions.html').exists())
            report['all_stages_selected']=True
            selected=IOG.publish(report,Path(tmp),'selected-preview')
            text=(selected/'manual_instructions.html').read_text()
            self.assertIn('입력표 확인 사항',text);self.assertIn('disabled',text)
            self.assertFalse((selected/'manual_instructions.csv').exists())

    def test_data_is_escaped_and_not_executable_html(self):
        report=self.report();report['limitations']=['<img src=x onerror="evil()">']
        report['comparisons']={'ordering':[dict(id='bad',selectable=False,status='infeasible',reason='<script>evil()</script>')]}
        with tempfile.TemporaryDirectory() as tmp:
            dest=IOG.publish(report,Path(tmp),'escaped');text=(dest/'manual_instructions.html').read_text()
        self.assertNotIn('<img src=x',text);self.assertNotIn('<script>evil()',text)
        self.assertIn('&lt;script&gt;evil()',text)

    def test_browser_launch_failure_is_nonfatal(self):
        with patch.dict('os.environ',{'WSL_DISTRO_NAME':'Ubuntu'}), \
             patch('result.manual_report.shutil.which',return_value='/wslview'), \
             patch('result.manual_report.subprocess.Popen',side_effect=OSError('no browser')):
            self.assertFalse(open_manual_report(Path('manual_instructions.html')))

    def test_last_snapshot_review_is_not_labeled_as_current_game_inputs(self):
        report=self.report();report['game_inputs_ready']=False
        report['snapshot_review']=dict(state_date='2026-11-05',requested_as_of='2026-11-06T01:00:00+09:00')
        with tempfile.TemporaryDirectory() as tmp:
            dest=IOG.publish(report,Path(tmp),'old-state-review');text=(dest/'manual_instructions.html').read_text()
            self.assertFalse((dest/'manual_instructions.csv').exists())
            self.assertTrue((dest/'scenario_instructions.csv').exists())
        self.assertIn('저장된 재고 기준일: 2026-11-05',text)
        self.assertIn('이후 갱신된 재고·실적은 이 저장 파일에 포함되지 않습니다',text)
        self.assertIn('2026-11-06T01:00:00+09:00',text)
        self.assertIn('disabled',text)

    def test_discount_schedule_includes_today_through_next_sunday_without_fabricating_rates(self):
        report=self.report()
        report['final']['discounts']['P2']['2026-11-15']=.2
        report['final']['discounts']['P2']['2026-11-20']=.15
        report['discount_search']={'daily_searches':[{'date':'2026-11-15','data_ready':True}]}
        with tempfile.TemporaryDirectory() as tmp:
            dest=IOG.publish(report,Path(tmp),'schedule');text=(dest/'manual_instructions.html').read_text()
        self.assertEqual(text.count('data-discount-date='),11)
        self.assertIn('data-discount-date="2026-11-15"',text)
        self.assertNotIn('data-discount-date="2026-11-16"',text)
        self.assertIn('data-discount-forecast-date="2026-11-20"',text)
        self.assertIn('다음 주 일요일 이후 예측 종료일까지의 할인 계획',text)
        self.assertIn('data-value="0.2">0.2</strong>',text)
        self.assertIn('사전 탐색·전체 손익 검증 후 선택한 계획',text)
        self.assertIn('미제공 — 임의 입력 금지',text)

    def test_order_schedule_shows_dates_channels_and_arrivals_without_resubmitting_committed_orders(self):
        report=self.report()
        report['final']['orders'] += [dict(date='2026-11-15',material='M2',mode='normal',quantity=123,arrival='2026-11-23'),
                                     dict(date='2026-11-16',material='M1',mode='normal',quantity=456,arrival='2026-11-19')]
        report['state']['orders']=[dict(date='2026-11-05',material='M3',mode='normal',quantity=999,arrival='2026-11-10')]
        with tempfile.TemporaryDirectory() as tmp:
            dest=IOG.publish(report,Path(tmp),'orders');text=(dest/'manual_instructions.html').read_text()
        section=text.split('id="order-schedule"',1)[1].split('</section>',1)[0]
        self.assertEqual(section.count('data-order-date='),11)
        self.assertIn('data-date="2026-11-05" data-target="M2" data-kind="order" data-mode="urgent"',section)
        self.assertIn('data-value="500">500</strong>',section);self.assertIn('입고 2026-11-07',section)
        self.assertIn('data-date="2026-11-15" data-target="M2" data-kind="order" data-mode="normal"',section)
        self.assertIn('data-value="123">123</strong>',section);self.assertIn('입고 2026-11-23',section)
        self.assertNotIn('data-value="456"',section);self.assertNotIn('data-value="999"',section)
        self.assertIn('신규 발주 없음',section)

    def test_tabs_preserve_inputs_choices_and_code_with_copy_only_for_production_sequences(self):
        import hashlib
        report=self.report()
        report['comparisons']['demand.P1']=[dict(id='naive',context_window=3,feature_groups=[])]
        with tempfile.TemporaryDirectory() as tmp:
            dest=IOG.publish(report,Path(tmp),'tabs');text=(dest/'manual_instructions.html').read_text()
            _,rows=read_instructions(report,dest)
            kinds=[r['kind'] for r in rows]
            self.assertLess(kinds.index('demand_forecast'),kinds.index('order'))
            self.assertLess(kinds.index('order'),kinds.index('production'))
            self.assertLess(kinds.index('production'),kinds.index('discount'))
            summary='\n'.join(today_summary(report,rows))
            self.assertLess(summary.index('긴급발주'),summary.index('생산:'))
        nav=text.split('<nav ',1)[1].split('</nav>',1)[0]
        positions=[nav.index('id="tab-'+key+'"') for key in
                   ('reference','order-schedule','production-schedule','discount-schedule','strategies')]
        self.assertEqual(positions,sorted(positions))
        self.assertEqual(text.count('<button type="button" role="tab"'),7)
        for tab in ('user-inputs','strategies','calculation-code'):
            self.assertIn('id="'+tab+'"',text)
        self.assertEqual(text.count('class="copy"'),2)
        self.assertNotIn('aria-label="Job 수"',text)
        self.assertNotIn('aria-label="할인율 입력값"',text)
        self.assertIn('원본 재고 · 개',text);self.assertIn('사용자가 선택한 전략',text)
        self.assertIn('model/demand/wma3.py',text)
        self.assertIn('3*history[-1] + 2*history[-2]',text)
        source=Path(IOG.__file__).parent/'model/demand/wma3.py'
        self.assertIn(hashlib.sha256(source.read_bytes()).hexdigest(),text)
        self.assertIn('실행 당시 코드 해시 미기록 · 동일성 미검증',text)

if __name__=='__main__':unittest.main()
