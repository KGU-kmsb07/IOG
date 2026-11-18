"""Actual ordering boundary, solver proof and downstream propagation."""
import contextlib
import io
import json
from pathlib import Path
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import IOG
from model.ordering import ordering_optimization as opt
from model.discount import discount_optimization
from model.endgame import endgame_optimization
from settings.time import MarketCalendar

ROOT=Path(__file__).resolve().parents[1]

class OrderingValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        status_ref = ROOT / 'tests/fixtures/status_reference.txt'
        inv_manifest = ROOT / 'outputs/inventory_validation/manifest.json'
        if not status_ref.exists() or not inv_manifest.exists():
            raise unittest.SkipTest("Required fixture or inventory_validation manifest missing")
        cls.temp=tempfile.TemporaryDirectory()
        with contextlib.redirect_stdout(io.StringIO()),patch('prove.benchmark.predict_candidate',side_effect=AssertionError('demand frozen')):
            cls.exit_code=IOG.main(['--mode','validate-ordering','--select','inventory=lfl.none','--select','ordering=milp','--status-file',str(ROOT/'tests/fixtures/status_reference.txt'),'--output-root',cls.temp.name])
        cls.report=json.loads(next(Path(cls.temp.name).glob('*/result.json')).read_text())
        manifest=json.loads((ROOT/'outputs/inventory_validation/manifest.json').read_text())
        cls.inventory=json.loads(Path(manifest['result']).read_text())['inventory_validation']
        cls.rules=cls.inventory['rules'];cls.state=cls.inventory['scenario_state'];cls.demand=cls.inventory['demand']
        cls.calendar=MarketCalendar(date(2026,11,5),date(2026,11,7))
        cls.tables,_=IOG.load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        cls.validation=cls.report['ordering_validation']

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def test_actual_rules_and_received_fee_date(self):
        self.assertEqual(self.rules['lead'],dict(M1={'normal':3},M2={'normal':8,'urgent':2},M3={'normal':5}))
        self.assertEqual(self.rules['unit_cost'],dict(M1={'normal':30},M2={'normal':25,'urgent':50},M3={'normal':50}))
        self.assertEqual(self.rules['ordering_timing'],'receipt')
        self.assertEqual(self.rules['material_holding'],dict(M1=1,M2=1,M3=2))
        self.assertEqual(self.validation['observed_totals']['profit'],95335270)
        original=self.inventory['raw_state']['observed_game']['sections']['LEDGER_ENTRIES']['rows']
        purchase=next(r for r in original if r['action']=='MATERIAL_PURCHASE_M1_NORMAL')
        self.assertEqual(purchase['date'],'2026-11-03')
        self.assertEqual(int(purchase['expense']),25450000)

    def test_current_commitments_no_duplicate_or_unnecessary_orders(self):
        cases=[c for c in self.validation['comparisons'] if c['case']=='current_committed_snapshot']
        self.assertEqual(len(cases),27)
        self.assertEqual(sum(c['selectable'] for c in cases),9)
        for c in cases:
            self.assertEqual(c['orders'],[])
            self.assertTrue(c['audit']['passed'])
            if c['selectable']:
                self.assertEqual(c['metrics']['profit'],42495590)
                if c['id']=='milp':self.assertFalse(c['optimal']);self.assertFalse(c['solver_executed'])
        self.assertEqual(self.report['selected_simulation']['outstanding_orders'][0]['arrival'],'2026-11-09')

    def test_historical_positive_MILP_and_existing_DP_agree(self):
        checks=self.validation['DP_crosschecks'];self.assertEqual(len(checks),3)
        self.assertTrue(all(c['matched'] for c in checks))
        solved=[c for c in self.validation['comparisons'] if c['case']=='retrospective_M1_decision' and c['id']=='milp']
        self.assertEqual(len(solved),3)
        for c in solved:
            self.assertTrue(c['solver_executed']);self.assertTrue(c['optimal'])
            self.assertEqual(c['certificates'][0]['solver_status'],0)
            self.assertEqual(c['certificates'][0]['gap'],0)
            self.assertTrue(c['audit']['required_receipts_covered'])
            self.assertTrue(c['audit']['simulation_proof']['passed'])
        objective_constants=[sum(c['metrics'][k] for k in ('purchase','ordering','material_holding'))-
                             sum(x['objective_excluding_constant_inventory'] for x in c['certificates']) for c in solved]
        self.assertEqual(objective_constants,[52166000]*3)

    def test_fixed_lfl_order_consolidation_cost_and_profit(self):
        cases={c['id']:c for c in self.validation['comparisons'] if c['case']=='retrospective_M1_decision' and c['inventory']=='lfl.none'}
        normal,milp=cases['normal_only'],cases['milp']
        self.assertEqual([o['quantity'] for o in normal['orders']],[170000,215000,220000,210000])
        self.assertEqual([o['quantity'] for o in milp['orders']],[815000])
        self.assertEqual(milp['orders'][0]['date'],'2026-10-31')
        self.assertEqual(milp['orders'][0]['arrival'],'2026-11-03')
        self.assertEqual(normal['metrics']['profit'],136115860)
        self.assertEqual(milp['metrics']['profit'],137830860)
        self.assertEqual(milp['metrics']['profit']-normal['metrics']['profit'],1715000)
        self.assertEqual(milp['metrics']['material_holding']-normal['metrics']['material_holding'],1285000)

    def test_M2_normal_vs_urgent_rule_cases(self):
        early,late=self.validation['M2_rule_fixtures']
        self.assertEqual(early['results']['normal_only']['status'],'infeasible')
        for key in ('mixed','milp'):
            self.assertEqual(early['results'][key]['orders'][0]['mode'],'urgent')
            self.assertEqual(early['results'][key]['orders'][0]['date'],'2026-11-05')
            self.assertEqual(late['results'][key]['orders'][0]['mode'],'normal')
        self.assertTrue(early['results']['milp']['solver_executed'])

    def test_zero_need_never_claims_unexecuted_solver_optimum(self):
        with patch('scipy.optimize.milp') as solver:
            result=opt.optimize({m:{} for m in ('M1','M2','M3')},self.state,self.rules,'2026-11-07')
        solver.assert_not_called()
        self.assertEqual(result['status'],'feasible')
        self.assertFalse(result['solver_executed']);self.assertFalse(result['optimal'])

    def test_missing_milp_library_never_substitutes_dp(self):
        import builtins
        original=builtins.__import__
        def without_milp(name,*args,**kwargs):
            if name=='scipy.optimize':raise ImportError('검증용 MILP 미설치')
            return original(name,*args,**kwargs)
        with patch('builtins.__import__',side_effect=without_milp), \
             patch.object(opt,'_optimize_dp',side_effect=AssertionError('대체 금지')):
            result=opt.optimize(dict(M1={'2026-11-08':100},M2={},M3={}),self.state,self.rules,'2026-11-08')
        self.assertEqual(result['status'],'unavailable')
        self.assertFalse(result['solver_executed']);self.assertFalse(result['optimal'])

    def test_after_game_end_requirement_is_not_silently_dropped(self):
        net=dict(M1={'2026-12-05':1000},M2={},M3={})
        with patch('scipy.optimize.milp') as solver:
            result=opt.optimize(net,self.state,self.rules,'2026-12-04')
        solver.assert_not_called()
        self.assertEqual(result['status'],'infeasible')
        self.assertFalse(result['optimal']);self.assertFalse(result['solver_executed'])
        self.assertEqual(result['issues'][0]['reason'],'requirement_outside_horizon')

    def test_new_arrival_after_actual_game_end_is_not_a_cheap_feasible_plan(self):
        inventory=deepcopy(next(c for c in self.inventory['candidates'] if c['id']=='lfl.none'))
        inventory['receipts']['M2']=[dict(date='2026-12-05',quantity=2000)]
        # Zero sales are an interface fixture only, not a new forecast.
        dates=IOG.date_range(date(2026,11,5),date(2026,12,4))
        demand={p:{str(d):0 for d in dates} for p in ('P1','P2')}
        calendar=MarketCalendar(dates[0],dates[-1])
        candidates=IOG.ordering_candidates(inventory,[],self.state,demand,self.rules,calendar,self.tables,{},fixed_production=True)
        self.assertTrue(all(not c['selectable'] for c in candidates))
        normal=next(c for c in candidates if c['id']=='normal_only')
        self.assertEqual(normal['orders'][0]['arrival'],'2026-12-05')
        self.assertIn('new_arrival_after_horizon',[x.get('code') for x in normal['issues']])

    def test_valid_incumbent_without_optimality_is_not_certified(self):
        net=dict(M1={},M2={'2026-11-07':2000},M3={})
        import scipy.optimize
        original=scipy.optimize.milp
        def limited(*args,**kwargs):
            solved=original(*args,**kwargs)
            return SimpleNamespace(x=solved.x,fun=solved.fun,status=1,message='fixture: time limit',mip_gap=.1)
        with patch('scipy.optimize.milp',side_effect=limited):
            result=opt.optimize(net,self.state,self.rules,'2026-11-07')
        self.assertEqual(result['status'],'feasible');self.assertFalse(result['optimal'])
        self.assertTrue(result['solver_executed'])

    def test_discount_and_endgame_receive_changed_orders(self):
        added=[dict(id='handoff-fixture',material='M2',mode='urgent',quantity=2000,date='2026-11-05',arrival='2026-11-07')]
        profits=[]
        for orders in ([],added):
            discount=next(c for c in discount_optimization.compare(self.state,self.demand,[],orders,self.rules,self.calendar,self.tables) if c['id']=='none')
            self.assertEqual(discount['orders'],orders)
            # Nov-7 is a test boundary, not the actual Dec-4 game end.
            endgame=next(c for c in endgame_optimization.compare(self.state,self.demand,discount['production'],discount['orders'],
                self.rules,self.calendar,self.tables,date(2026,11,7),discounts=discount['discounts']) if c['id']=='keep')
            self.assertEqual(endgame['orders'],orders)
            self.assertEqual(endgame['metrics']['profit'],discount['metrics']['profit'])
            profits.append(endgame['metrics']['profit'])
        self.assertEqual(profits[0]-profits[1],3102000)
        actual=self.report['selected_downstream']['endgame'][0]
        self.assertEqual(actual['status'],'insufficient_data')

    def test_order_change_invalidates_only_following_decisions(self):
        decisions=IOG.Decisions()
        for stage,choice in [('inventory','lfl.none'),('ordering','normal_only'),('discount','none'),('endgame','keep')]:
            decisions.change(stage,choice)
        decisions.change('ordering','milp')
        self.assertEqual(decisions.selected,dict(inventory='lfl.none',ordering='milp'))
        self.assertEqual(self.exit_code,0)
        self.assertTrue(self.validation['passed'])

if __name__=='__main__':unittest.main()
