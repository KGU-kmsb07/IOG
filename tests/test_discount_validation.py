"""Next-day promotion, incremental P&L, immutable baseline and daily data refresh."""
import contextlib
import io
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest
from model.discount import demend_response as response,discount_optimization as discount
from result.profit import load_rules
from result.simulation import simulate
from settings.time import MarketCalendar,date_range
from prove.prove_validator import load_state
from prove.prove_simulator import validate_game_status
import IOG

ROOT=Path(__file__).resolve().parents[1]

class DiscountValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        cls.rules.update(purchase_timing='receipt',ordering_timing='receipt',discount_rates=[0,.1],discount_elasticities=[1])
        cls.calendar=MarketCalendar(date(2026,11,1),date(2026,12,5))
        cls.tables,_=IOG.load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")

    def state(self,day='2026-11-05',**inventory):
        return dict(date=day,inventory=dict(P1=1000,P2=1000,M1=0,M2=0,M3=0,**{})|inventory,production=[],orders=[])

    def demand(self,end='2026-11-07'):
        return {p:{str(d):100 if p=='P2' or self.calendar.is_session(d) else 0 for d in date_range(date(2026,11,5),date.fromisoformat(end))} for p in ('P1','P2')}

    def test_independent_exact_nonlinear_responses_and_date_mask(self):
        demand=self.demand();rates={'P1':.1,'P2':.2};elasticity={'P1':1,'P2':2}
        result=response.scenario(demand,rates,elasticity,'isoelastic',apply_date='2026-11-06')
        self.assertEqual(result['P1']['2026-11-05'],100)
        self.assertAlmostEqual(result['P1']['2026-11-06'],100/.9)
        self.assertAlmostEqual(result['P2']['2026-11-06'],100/.8**2)
        self.assertAlmostEqual(response.response(100,.1,2,'exponential'),100*__import__('math').exp(.2))
        self.assertEqual(demand,self.demand())

    def test_manual_float_range_and_100_percent_boundary(self):
        self.assertEqual(response.response(100,1,1),200)
        with self.assertRaises(ValueError):response.response(100,1,1,'isoelastic')
        s=self.state();d=self.demand();rates={'P1':{'2026-11-06':1},'P2':{}}
        result=simulate(s,d,[],[],self.rules,self.calendar,discounts=rates)
        day=next(r for r in result['ledger'] if r['date']=='2026-11-06')
        self.assertEqual(day['revenue'],35000)
        self.assertEqual(result['status'],'feasible')

    def test_zero_discount_equals_baseline_and_inputs_preserved(self):
        s=self.state();d=self.demand();frozen=deepcopy((s,d))
        base=simulate(s,d,[],[],self.rules,self.calendar)
        rows=discount.compare(s,d,[],[],self.rules,self.calendar,None,as_of='2026-11-05T02:00:00+09:00')
        zero=rows[0]
        self.assertEqual(zero['simulation'],base)
        self.assertEqual(zero['metrics']['profit_delta_vs_no_discount'],0)
        self.assertEqual((s,d),frozen)
        after=next(r for r in rows if r['id']=='P1.0.1.e1.fixed')
        self.assertEqual(after['discounts']['P1'],{'2026-11-05':0,'2026-11-06':.1,'2026-11-07':0})
        self.assertEqual(after['application_day']['after']['revenue'],110*225+100*350)
        self.assertEqual(after['full_period']['delta_profit'],after['metrics']['profit']-base['totals']['profit'])

    def test_loss_and_ties_keep_zero_not_sales_maximum(self):
        result=discount.optimize(self.state(),self.demand(),[],[],self.rules,self.calendar,None,
            as_of='2026-11-05T02:00:00+09:00',rate_values=[0,.1],endgame='2026-11-07')
        self.assertEqual(result['recommended'],'none')
        for row in result['candidates'][1:]:
            self.assertFalse(row['recommendable'])
            self.assertLess(row['worst_tested_delta'],0)
        self.assertTrue(result['candidates'][0]['recommended'])
        self.assertFalse(result['solver']['global_optimal'])

    def test_negative_baseline_is_separate_from_incremental_loss(self):
        s=self.state(P1=0,P2=0)
        d=self.demand();seq=IOG.lot_sizing.sequence_jobs(self.tables['P1']['thu'],1,'fcfs')
        s['inventory'].update(M1=1000,M2=2000)
        prod=[dict(date='2026-11-05',product='P1',jobs=1,**seq)]
        result=discount.optimize(s,d,prod,[],self.rules,self.calendar,self.tables,rate_values=[0,.1],
                                 as_of='2026-11-05T02:00:00+09:00')
        self.assertLess(result['baseline_profit'],0)
        self.assertEqual(result['recommended'],'none')
        self.assertEqual(result['candidates'][0]['metrics']['profit_delta_vs_no_discount'],0)

    def test_actual_replan_includes_future_urgent_order_and_all_costs(self):
        s=self.state(P1=0,P2=0,M1=2000,M2=4000)
        dates=date_range(date(2026,11,5),date(2026,11,9))
        d={p:{str(day):(1000 if p=='P1' and str(day) in ('2026-11-06','2026-11-09') else 0) for day in dates} for p in ('P1','P2')}
        prod,_=IOG.lot_sizing.make_plan(d['P1'],s,'P1',self.rules,self.calendar,self.tables,'daily','neh')
        def replan(changed):
            return IOG.replan_discount(changed,s,self.rules,self.calendar,self.tables,.05,
                {'P1':'daily:neh','P2':'daily:neh'},'lfl.none','mixed',{})
        rows=discount.compare(s,d,prod,[],self.rules,self.calendar,self.tables,replan=replan,as_of='2026-11-05T02:00:00+09:00')
        candidate=next(r for r in rows if r['id']=='P1.0.1.e1.replan')
        self.assertTrue(candidate['selectable'])
        self.assertEqual(candidate['cost_delta']['ordering'],4000000)
        self.assertEqual(candidate['cost_delta']['purchase'],130000)
        self.assertEqual({(o['material'],o['mode'],o['quantity']) for o in candidate['orders']},
                         {('M1','normal',1000),('M2','urgent',2000)})
        self.assertFalse(candidate['recommendable'])
        self.assertLess(candidate['metrics']['profit_delta_vs_no_discount'],0)

    def test_lost_sales_are_costed_but_failed_replan_is_infeasible(self):
        rows=discount.compare(self.state(P1=100),self.demand(),[],[],self.rules,self.calendar,None,
            replan=lambda _:(_ for _ in ()).throw(ValueError('lead time unreachable')),as_of='2026-11-05T02:00:00+09:00')
        candidate=next(r for r in rows if r['id']=='P1.0.1.e1.fixed')
        self.assertTrue(candidate['selectable'])
        self.assertTrue(candidate['incremental_unserved'])
        self.assertLess(candidate['metrics']['profit_delta_vs_no_discount'],0)
        self.assertFalse(candidate['recommendable'])
        self.assertEqual(next(r for r in rows if r['id']=='P1.0.1.e1.replan')['status'],'infeasible')

    def test_replanning_cannot_insert_orders_before_decision_day(self):
        s=self.state(day='2026-11-02')
        d=self.demand()
        def old_order(_):return {'production':[],'orders':[dict(id='old',material='M1',mode='normal',quantity=1,date='2026-11-03',arrival='2026-11-06')]}
        rows=discount.compare(s,d,[],[],self.rules,self.calendar,None,replan=old_order,as_of='2026-11-05T02:00:00+09:00')
        failed=next(r for r in rows if r['id']=='P1.0.1.e1.replan')
        self.assertEqual(failed['status'],'infeasible')
        self.assertIn('판단일 이전',failed['reason'])

    def test_missing_application_or_end_forecast_never_recommends_discount(self):
        result=discount.optimize(self.state(),self.demand(),[],[],self.rules,self.calendar,None,
            as_of='2026-11-06T02:00:00+09:00',endgame='2026-12-04',rate_values=[0,.1])
        self.assertFalse(result['full_horizon_covered'])
        self.assertFalse(result['data_ready'])
        self.assertEqual(result['recommended'],'none')

    def test_continuous_solver_and_nonlinear_objective_really_execute(self):
        try:
            import scipy.optimize
        except ImportError:
            self.skipTest("scipy 미설치 환경에서는 continuous solver 테스트를 건너뜁니다.")
        result=discount.optimize(self.state(),self.demand(),[],[],self.rules,self.calendar,None,
            as_of='2026-11-05T02:00:00+09:00',response_model='isoelastic',maxiter=1,popsize=3,max_seconds=3)
        self.assertTrue(result['solver']['executed'])
        self.assertGreater(result['solver']['nfev'],0)
        self.assertGreater(result['solver']['actual_rate_pairs'],0)
        self.assertFalse(result['solver']['global_optimal'])
        self.assertEqual(result['solver']['objective_assumption']['response_model'],'isoelastic')

    def test_allowed_float_rates_have_distinct_user_selection_ids(self):
        result=discount.optimize(self.state(),self.demand(),[],[],self.rules,self.calendar,None,
            as_of='2026-11-05T02:00:00+09:00',rate_values=[0,.10000001,.10000002])
        identifiers=[row['id'] for row in result['candidates']]
        self.assertEqual(len(identifiers),len(set(identifiers)))
        self.assertEqual(len(identifiers),9)
        one=next(c for c in result['candidates'] if c['id']=='continuous.0.0.10000001.fixed')
        self.assertEqual(one['rates']['P2'],.10000001)

    def test_marginal_labor_is_not_fabricated(self):
        theory=discount.theoretical_optimal_discount('P1',2,self.rules)
        self.assertIsNone(theory['optimal_rate'])
        self.assertEqual(theory['status'],'marginal_cost_not_identified')

    def test_historical_discount_price_applied_exactly_once(self):
        fix_path = ROOT/'tests/fixtures/status_reference.txt'
        if not fix_path.exists():
            self.skipTest(f"Fixture missing: {fix_path}")
        doc=deepcopy(load_state(fix_path)['observed_game'])
        row=next(r for r in doc['sections']['LEDGER_ENTRIES']['rows'] if r['date']=='2026-11-02' and r['action']=='SALES_P1')
        row['revenue']='51525000';row['description']=row['description'].replace('dc 0.00','dc 0.10')
        summary=doc['sections']['LEDGER_SUMMARY']['values']
        summary['total_revenue']='269376500';summary['net_profit']='89610270'
        summary['profit_margin_pct']=str((Decimal(89610270)*100/Decimal(269376500)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
        result=validate_game_status(doc,self.rules)
        self.assertTrue(result['financial_reconciliation'])
        self.assertEqual(result['simulation']['totals']['revenue'],269376500)

    def test_discount_choice_invalidates_endgame_only(self):
        d=IOG.Decisions()
        for stage,choice in [('inventory','lfl.none'),('ordering','mixed'),('discount','none'),('endgame','keep')]:d.change(stage,choice)
        d.change('discount','another')
        self.assertEqual(d.selected,dict(inventory='lfl.none',ordering='mixed',discount='another'))

    def test_discount_date_change_recomputes_endgame_even_if_demand_unchanged(self):
        # Zero P1 demand isolates the date/price schedule from the demand path in the cache key.
        state=self.state();end=date(2026,11,7);cache={};decisions=IOG.Decisions()
        choices={'demand.P1':'sma3','demand.P2':'sma3','production.P1':'daily:neh','production.P2':'daily:neh',
                 'inventory':'lfl.none','ordering':'mixed','discount':'continuous.0.1.0.fixed','endgame':'keep'}
        for stage in IOG.STAGES:decisions.change(stage,choices[stage])
        def forecast(observations,product,as_of,start,last,calendar,**options):
            return [dict(id='sma3',target=product,status='available',selectable=True,
                forecast={str(day):0 if product=='P1' else 100 for day in date_range(start,last)})]
        # Isolate cache invalidation with the existing next-day candidate; schedule
        # search itself has separate coverage below.
        with patch('prove.benchmark.compare_demand',side_effect=forecast), \
             patch.object(discount,'optimize_schedule',side_effect=discount.optimize),contextlib.redirect_stdout(io.StringIO()):
            first=IOG.pipeline({'P1':[],'P2':[]},state,self.rules,IOG.build_context(as_of='2026-11-04T18:00:00+09:00',endgame_date=end),
                self.calendar,self.tables,.05,decisions,cache=cache)
            second=IOG.pipeline({'P1':[],'P2':[]},state,self.rules,IOG.build_context(as_of='2026-11-05T02:00:00+09:00',endgame_date=end),
                self.calendar,self.tables,.05,decisions,cache=cache)
        self.assertFalse(second['recalculation']['endgame']['reused'])
        self.assertEqual(first['final']['discounts']['P1']['2026-11-05'],.1)
        self.assertEqual(second['final']['discounts']['P1']['2026-11-05'],0)
        self.assertEqual(second['final']['discounts']['P1']['2026-11-06'],.1)

    def test_schedule_search_covers_next_week_sunday_and_keeps_safe_baseline(self):
        try:
            import scipy.optimize
        except ImportError:
            self.skipTest("scipy 미설치 환경에서는 continuous schedule search solver 테스트를 건너뜁니다.")
        state=self.state(P1=100000,P2=100000);demand=self.demand('2026-11-20')
        before=deepcopy((state,demand))
        result=discount.optimize_schedule(state,demand,[],[],self.rules,self.calendar,self.tables,
            as_of='2026-11-05T18:00:00+09:00',endgame='2026-11-20',max_seconds=.3)
        self.assertEqual(result['planning_end'],'2026-11-20')
        self.assertEqual(result['display_end'],'2026-11-15')
        self.assertEqual([r['date'] for r in result['daily_searches']],
            [str(d) for d in date_range(date(2026,11,6),date(2026,11,20))])
        self.assertTrue(all(r['solver']['executed'] for r in result['daily_searches']))
        winner=next(r for r in result['candidates'] if r['recommended'])
        self.assertEqual(winner['id'],'none')
        self.assertEqual(winner['metrics']['profit_delta_vs_no_discount'],0)
        self.assertEqual((state,demand),before)
        self.assertFalse(result['solver']['global_optimal'])

    def test_discount_after_next_sunday_is_in_full_period_profit(self):
        state=self.state(P1=100000,P2=100000)
        demand=self.demand('2026-11-20')
        baseline=simulate(state,demand,[],[],self.rules,self.calendar)
        paths={p:{day:0. for day in demand[p]} for p in demand}
        paths['P2']['2026-11-20']=.1
        row=discount._evaluate(state,demand,[],[],self.rules,self.calendar,self.tables,
            baseline,{'P1':0,'P2':0},0,'linear','2026-11-06',False,None,'late.schedule',
            discount_schedule=paths,decision_date='2026-11-05')
        self.assertTrue(row['selectable'])
        self.assertEqual(row['metrics']['profit_delta_vs_no_discount'],-3500)
        self.assertEqual(row['metrics']['revenue'],baseline['totals']['revenue']-3500)
        self.assertEqual(row['discounts']['P2']['2026-11-20'],.1)
        differences=[a['profit']-b['profit'] for a,b in zip(row['simulation']['ledger'],baseline['ledger'])]
        self.assertEqual(differences[:-1],[0]*(len(differences)-1))
        self.assertEqual(differences[-1],-3500)

    def test_combined_discount_schedule_applies_each_day_once_and_counts_full_cost(self):
        state=self.state();demand=self.demand('2026-11-10')
        baseline=simulate(state,demand,[],[],self.rules,self.calendar)
        paths={p:{d:0 for d in demand[p]} for p in demand}
        paths['P2'].update({'2026-11-06':.1,'2026-11-07':.2})
        row=discount._evaluate(state,demand,[],[],self.rules,self.calendar,self.tables,baseline,
            {'P1':0,'P2':.1},2,'linear','2026-11-06',False,None,'joint',discount_schedule=paths,
            decision_date='2026-11-05')
        self.assertTrue(row['selectable'])
        self.assertEqual(row['demand']['P2']['2026-11-06'],120)
        self.assertEqual(row['demand']['P2']['2026-11-07'],140)
        self.assertEqual(row['demand']['P2']['2026-11-08'],100)
        exact=simulate(state,row['demand'],[],[],self.rules,self.calendar,discounts=paths,tables=self.tables)
        self.assertEqual(row['simulation'],exact)
        self.assertEqual(row['metrics']['profit_delta_vs_no_discount'],exact['totals']['profit']-baseline['totals']['profit'])

    def test_daily_raw_reload_changes_baseline_and_input_signature(self):
        fix_path = ROOT/'tests/fixtures/status_reference.txt'
        if not fix_path.exists():
            self.skipTest("status_reference.txt fixture not found")
        # Isolated future-plan edit is a test fixture; original STATUS/confirmed records remain untouched.
        original=fix_path.read_text()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);status=folder/'status';status.write_text(original);end=folder/'end';end.write_text('2026-11-07')
            args=['--mode','validate-discount','--status-file',str(status),'--endgame-file',str(end),
                  '--as-of','2026-11-05T02:00:00+09:00','--select','discount=none','--output-root',str(folder/'out')]
            with contextlib.redirect_stdout(io.StringIO()):
                first_code=IOG.main(args)
            first=json.loads(next((folder/'out').glob('*/result.json')).read_text())
            status.write_text(original.replace('P2 | CUSTOM | 269 |','P2 | CUSTOM | 270 |'))
            with contextlib.redirect_stdout(io.StringIO()):
                second_code=IOG.main([arg.replace('discount=none','discount=continuous.0.0.1.fixed') for arg in args])
            second=json.loads(sorted((folder/'out').glob('*/result.json'))[-1].read_text())
            self.assertEqual((first_code,second_code),(0,0))
            self.assertNotEqual(first['input_signature'],second['input_signature'])
            self.assertNotEqual(first['base_plan']['simulation']['totals']['profit'],second['base_plan']['simulation']['totals']['profit'])
            self.assertEqual(first['observed_validation']['simulation']['totals'],second['observed_validation']['simulation']['totals'])
            self.assertEqual(second['selected_discount']['application_date'],'2026-11-06')
            self.assertEqual(second['selected_discount']['rates'],{'P1':0.0,'P2':0.1})
            self.assertEqual(second['discount_search']['recommended'],'none')
            self.assertTrue(second['selected_discount']['loss_risk'])
            self.assertEqual(second['decisions']['selected']['discount'],'continuous.0.0.1.fixed')
            self.assertEqual(second['endgame_handoff'][0]['metrics']['profit'],second['selected_discount']['metrics']['profit'])
            late_args=[arg.replace('2026-11-05T02:00:00+09:00','2026-11-05T21:00:00+09:00') for arg in args]
            with contextlib.redirect_stdout(io.StringIO()):late_code=IOG.main(late_args)
            late=json.loads(sorted((folder/'out').glob('*/result.json'))[-1].read_text())
            self.assertEqual(late_code,0)
            self.assertTrue(any('20:00 operation passed' in gap for gap in late['missing_or_assumed']))
            self.assertFalse(late['discount_search']['data_ready'])
            self.assertNotEqual(late['input_signature'],second['input_signature'])
            self.assertEqual(late['discount_search']['recommended'],'none')
        self.assertEqual(fix_path.read_text(),original)

if __name__=='__main__':unittest.main()
