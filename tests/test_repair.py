"""Existing feedback/solvers repair timing and safety without inventing supply."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch
from model.production import lot_sizing
from model.production.makespan import load_tables, WEEKDAYS
from result.profit import load_rules, MATERIALS
from result.simulation import simulate
from settings.time import MarketCalendar, date_range

ROOT=Path(__file__).resolve().parents[1]

class RepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables,_=load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        cls.calendar=MarketCalendar(date(2026,11,5),date(2026,11,13))

    def setUp(self):
        self.rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        # Fixture costs isolate timing; real-data money comparisons are recorded separately.
        self.rules['setup']={'P1':0,'P2':0};self.rules['labor_per_100']=0
        self.rules['order_cost']={m:{k:0 for k in v} for m,v in self.rules['order_cost'].items()}
        self.rules['price']={'P1':1000,'P2':1000}
        self.state=dict(date='2026-11-05',inventory=dict(P1=0,P2=0,M1=1000,M2=100000,M3=100000),orders=[],production=[])

    def demand(self,end='2026-11-09'):
        return {p:{str(d):0 for d in date_range(date(2026,11,5),date.fromisoformat(end))} for p in ('P1','P2')}

    def production(self,day,product='P1',jobs=2):
        seq=lot_sizing.sequence_jobs(self.tables[product][WEEKDAYS[date.fromisoformat(day).weekday()]],jobs,'neh')
        return [dict(date=day,product=product,jobs=jobs,sequencer='neh',**seq)]

    def test_M1_delays_production_keeps_safety_and_costs_lost_sales(self):
        d=self.demand();d['P1']['2026-11-06']=2000;d['P1']['2026-11-09']=2000
        prod=self.production('2026-11-06');before=deepcopy((self.state,prod,d))
        result=lot_sizing.repair_plan(prod,self.state,d,self.rules,self.calendar,self.tables,
                                     buffer=dict(M1=100,M2=0,M3=0),cache={})
        self.assertEqual(result['status'],'feasible')
        self.assertTrue(any(r['date']=='2026-11-09' for r in result['production']))
        self.assertTrue(all(row['closing']['M1'] >= 0 for row in result['simulation']['daily']))
        self.assertTrue(result['safety_assessment']['deficits'])
        self.assertEqual(result['safety_assessment']['materials']['M1']['target'], 100)
        self.assertEqual(sum(row['lost_sales']['P1'] for row in result['simulation']['daily']),2000)
        for o in result['orders']:
            self.assertGreaterEqual(o['date'],self.state['date'])
            self.assertEqual((date.fromisoformat(o['arrival'])-date.fromisoformat(o['date'])).days,self.rules['lead'][o['material']][o['mode']])
        self.assertEqual(before,(self.state,prod,d))
        self.assertFalse(result['global_optimal'])

    def test_M2_urgent_is_optional_and_normal_only_does_not_cheat(self):
        s=deepcopy(self.state);s['inventory']['M2']=0
        d=self.demand('2026-11-07');d['P2']['2026-11-07']=2000
        prod=self.production('2026-11-07','P2')
        urgent=lot_sizing.repair_plan(prod,s,d,self.rules,self.calendar,self.tables,cache={})
        normal=lot_sizing.repair_plan(prod,s,d,self.rules,self.calendar,self.tables,allow_urgent=False,cache={})
        self.assertEqual(urgent['status'],'feasible');self.assertEqual(normal['status'],'feasible')
        self.assertTrue(any(o['mode']=='urgent' for o in urgent['orders']))
        self.assertTrue(all(o['mode']!='urgent' for o in normal['orders']))
        self.assertGreater(urgent['simulation']['totals']['profit'],normal['simulation']['totals']['profit'])

    def test_supply_feedback_keeps_the_selected_sequence_algorithm(self):
        s=deepcopy(self.state);s['inventory']['M1']=0
        d=self.demand();d['P1']['2026-11-09']=4000
        prod=self.production('2026-11-06',jobs=4);prod[0]['sequencer']='spt.machine1'
        result=lot_sizing.supply_replan(prod,s,self.rules,self.calendar,self.tables,'2026-11-09',demand=d)
        self.assertTrue(result['production'])
        for row in result['production']:
            self.assertEqual(row['sequencer'],'spt.machine1')
            table=self.tables['P1'][WEEKDAYS[date.fromisoformat(row['date']).weekday()]]
            expected=lot_sizing.sequence_jobs(table,row['jobs'],'spt.machine1')
            self.assertEqual(row['sequence'],expected['sequence'])

    def test_locked_missing_sequence_is_unavailable_not_reconstructed(self):
        s=deepcopy(self.state);s['production']=[dict(date='2026-11-06',product='P1',jobs=2)]
        result=lot_sizing.repair_plan([],s,self.demand(),self.rules,self.calendar,self.tables)
        self.assertEqual(result['status'],'unavailable');self.assertNotIn('sequence',s['production'][0])

    def test_repair_milp_keeps_solver_and_sequence_identity(self):
        try:
            import numpy
            import scipy.optimize
        except ImportError:
            self.skipTest("numpy/scipy 미설치 환경에서는 HiGHS MILP 테스트를 건너뜁니다.")
        from model.ordering import ordering_optimization
        d=self.demand();d['P1']['2026-11-09']=4000
        prod=self.production('2026-11-06',jobs=4)
        prod[0]['sequencer']='spt.machine1'
        with patch('model.ordering.normal_emergency.plan',side_effect=AssertionError('MILP 대체 금지')), \
             patch.object(ordering_optimization,'_optimize_dp',side_effect=AssertionError('DP 대체 금지')):
            result=lot_sizing.repair_plan(prod,self.state,d,self.rules,self.calendar,self.tables,
                                         procurement_method='milp')
        self.assertEqual(result['status'],'feasible')
        self.assertEqual(result['solver']['requested_algorithm'],'milp')
        self.assertTrue(result['solver']['solver_executed'])
        self.assertTrue(result['production'])
        for row in result['production']:
            table=self.tables[row['product']][WEEKDAYS[date.fromisoformat(row['date']).weekday()]]
            self.assertEqual(row['sequence'],lot_sizing.sequence_jobs(table,row['jobs'],'spt.machine1')['sequence'])

    def test_normal_only_repair_never_invokes_milp_or_urgent(self):
        d=self.demand();d['P1']['2026-11-09']=4000
        with patch('model.ordering.ordering_optimization.optimize',side_effect=AssertionError('방식 변경 금지')):
            result=lot_sizing.repair_plan(self.production('2026-11-06',jobs=4),self.state,d,
                self.rules,self.calendar,self.tables,procurement_method='normal_only',allow_urgent=False)
        self.assertEqual(result['status'],'feasible')
        self.assertTrue(all(o['mode']=='normal' for o in result['orders']))

    def test_rop_generates_receipts_then_selected_procurement_executes(self):
        try:
            import numpy
            import scipy.optimize
        except ImportError:
            self.skipTest("numpy/scipy 미설치 환경에서는 HiGHS MILP 테스트를 건너뜁니다.")
        from model.inventory import eoq_rop
        from model.ordering import normal_emergency
        s=deepcopy(self.state);s['inventory']['M1']=200
        gross={str(d):0 for d in date_range(date(2026,11,5),date(2026,11,13))}
        gross['2026-11-09']=300;gross['2026-11-13']=300
        r=deepcopy(self.rules);r['order_cost']['M1']['normal']=100
        lots=eoq_rop.rop_lots(gross,s,'M1',r)
        self.assertTrue(lots)
        self.assertEqual(lots[0]['date'],'2026-11-08')  # ROP trigger before physical stockout.
        self.assertEqual(sum(x['quantity'] for x in lots),400)
        receipts={m:lots if m=='M1' else [] for m in MATERIALS}
        solved=normal_emergency.execute('milp',receipts,s,r,'2026-11-13')
        self.assertEqual(solved['status'],'feasible');self.assertTrue(solved['solver_executed'])
        self.assertTrue(all(o['date']>=s['date'] and o['arrival']<='2026-11-13' for o in solved['orders']))

    def test_common_constraint_comparison_runs_each_scheduler_with_real_profit(self):
        d=self.demand();d['P1']['2026-11-09']=4000
        before=deepcopy((self.state,d))
        with patch.object(lot_sizing,'SEQUENCERS',('spt.machine1','neh','ils')), \
             patch.object(lot_sizing,'LOT_POLICIES',('daily',)):
            rows=lot_sizing.compare(d['P1'],self.state,'P1',self.rules,self.calendar,self.tables,
                                   demand_all=d)
        for row in rows[:-1]:
            self.assertTrue(row['selectable'],row.get('reason'))
            self.assertEqual(row['metrics']['profit'],row['comparison_simulation']['totals']['profit'])
            for job in row['production']:
                self.assertEqual(job['sequencer'],row['sequencer'])
                table=self.tables['P1'][WEEKDAYS[date.fromisoformat(job['date']).weekday()]]
                self.assertEqual(job['sequence'],lot_sizing.sequence_jobs(table,job['jobs'],row['sequencer'])['sequence'])
        self.assertEqual((self.state,d),before)

    def test_hypothetical_demand_shocks_run_bounded_selected_replanning(self):
        try:
            import numpy
            import scipy.optimize
        except ImportError:
            self.skipTest("numpy/scipy 미설치 환경에서는 MILP replan 테스트를 건너뜁니다.")
        import IOG
        from prove.prove_robustness import assess
        d=self.demand();d['P1']['2026-11-09']=4000
        ids={'P1':'daily:spt.machine1','P2':'daily:neh'}
        calls=[]
        def replan(changed):
            calls.append(changed)
            return IOG.replan_discount(changed,self.state,self.rules,self.calendar,self.tables,.05,
                                       ids,'rop.none','milp',{})
        original=replan(d);calls.clear()
        result=assess(self.state,d,original['production'],original['orders'],self.rules,self.calendar,
                      self.tables,replan=replan)
        self.assertEqual(len(calls),2)
        for scenario in result['scenarios']:
            if 'response' not in scenario:continue
            self.assertEqual(scenario['event_type'],'hypothetical_stress')
            response=scenario['response'];self.assertEqual(response['status'],'feasible')
            self.assertEqual(response['delta_profit'],response['profit']-scenario['profit'])
            self.assertTrue(all(r['sequencer']==ids[r['product']].split(':')[1] for r in response['production_after']))

    def test_impossible_safety_and_committed_production_are_not_relaxed(self):
        s=deepcopy(self.state);s['production']=self.production('2026-11-06')
        d=self.demand();d['P1']['2026-11-06']=2000
        result=lot_sizing.repair_plan([],s,d,self.rules,self.calendar,self.tables,buffer=dict(M1=100000,M2=0,M3=0))
        self.assertEqual(result['status'],'infeasible')
        self.assertTrue(result['attempts']);self.assertTrue(all(not a['feasible'] for a in result['attempts']))

    def test_inventory_repair_production_and_safety_reach_ordering(self):
        import IOG
        d=self.demand();d['P1']['2026-11-06']=2000;d['P1']['2026-11-09']=2000
        prod=self.production('2026-11-06');cache={}
        rows=IOG.inventory_candidates(prod,self.state,[date.fromisoformat(x) for x in d['P1']],self.rules,.05,
            demand=d,calendar=self.calendar,tables=self.tables,repair=True,cache=cache)
        repaired=next(r for r in rows if r['id']=='lfl.ratio')
        self.assertEqual(repaired['status'],'repaired')
        self.assertNotEqual(repaired['production'],prod)
        choices=IOG.ordering_candidates(repaired,repaired['production'],self.state,d,self.rules,self.calendar,self.tables,cache)
        valid=[c for c in choices if c['selectable']];self.assertTrue(valid)
        self.assertTrue(all(row['closing'][m] >= 0
                            for c in valid for row in c['simulation']['daily'] for m in MATERIALS))
        self.assertTrue(all(c['safety_assessment']['materials']['M1']['target'] == repaired['buffer']['M1'] for c in valid))

    def test_endgame_reports_safety_goal_without_rejecting_physical_plan(self):
        from model.endgame import endgame_optimization
        s=deepcopy(self.state);s['inventory']['P1']=10000
        d=self.demand();d['P1']['2026-11-06']=1000
        rows=endgame_optimization.compare(s,d,[],[],self.rules,self.calendar,self.tables,'2026-11-09',
            buffer=dict(M1=1001,M2=0,M3=0),search=True,max_seconds=.01)
        self.assertTrue(rows[0]['safety_deficits'])
        self.assertTrue(rows[0]['selectable'])
        self.assertEqual(rows[0]['safety_assessment']['materials']['M1']['target'], 1001)
        self.assertTrue(all(row['closing']['M1'] >= 0 for c in rows if c['selectable'] for row in c['simulation']['daily']))

    def test_zero_opening_safety_does_not_disqualify_any_inventory_policy(self):
        import IOG
        s = deepcopy(self.state)
        s['inventory']['M1'] = 0
        demand = self.demand()
        demand['P1']['2026-11-09'] = 2000
        production = self.production('2026-11-09')
        before = deepcopy((s, demand, production))
        rows = IOG.inventory_candidates(
            production, s, [date.fromisoformat(d) for d in demand['P1']], self.rules, .05,
            demand=demand, calendar=self.calendar, tables=self.tables,
            errors={m: [0, 100]*10 for m in MATERIALS}, repair=True, cache={})
        self.assertEqual(len(rows), 12)
        self.assertTrue(all(row['selectable'] for row in rows))
        for row in rows:
            self.assertTrue(all(day['closing'][m] >= 0
                                for day in row['comparison_simulation']['daily'] for m in MATERIALS))
            for order in row['comparison_order_plan']['orders']:
                self.assertGreaterEqual(order['date'], s['date'])
                self.assertLessEqual(order['arrival'], max(demand['P1']))
        ratio = next(row for row in rows if row['id'] == 'lfl.ratio')
        self.assertEqual(ratio['buffer']['M1'], 20)
        goal = ratio['safety_assessment']['materials']['M1']
        self.assertEqual(goal['sustained_recovery_date'], '2026-11-08')
        self.assertEqual(goal['shortfall_days'], 3)
        self.assertEqual((s, demand, production), before)

    def test_end_before_replenishment_keeps_goal_but_places_no_useless_order(self):
        s = deepcopy(self.state)
        s['inventory']['M1'] = 0
        demand = self.demand('2026-11-06')
        result = lot_sizing.repair_plan(
            [], s, demand, self.rules, self.calendar, self.tables,
            buffer=dict(M1=100, M2=0, M3=0))
        self.assertEqual(result['status'], 'feasible')
        self.assertEqual(result['orders'], [])
        goal = result['safety_assessment']['materials']['M1']
        self.assertEqual(goal['target'], 100)
        self.assertEqual(goal['closing_shortfall'], 100)
        self.assertIsNone(goal['sustained_recovery_date'])

    def test_settings_reach_bom_overtime_and_joint_production_ledger(self):
        from result.profit import production_cost
        source = (ROOT/"userinput/professor's files/IOG_program_setting.txt").read_text()
        changed = source.replace('M2_QTY_PER_ITEM\t2\t', 'M2_QTY_PER_ITEM\t3\t')
        changed = changed.replace('EXT_PROD_COST\t1.0\t', 'EXT_PROD_COST\t2.0\t')
        changed = changed.replace('PROD_JOB_CHANGE_COST\t0\t', 'PROD_JOB_CHANGE_COST\t12345\t')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'settings.txt'
            path.write_text(changed+'\nSAFETY_SERVICE_LEVEL\t0.9\t\n')
            rules = load_rules(path)
        self.assertEqual(rules['bom']['P1']['M2'], 3)
        self.assertEqual(rules['bom']['P2']['M2'], 3)
        self.assertEqual(rules['safety_service_level'], .9)
        self.assertEqual(production_cost('P1', 7100, rules)['labor'], 7300000)
        production = self.production('2026-11-05', jobs=1) + self.production('2026-11-05', 'P2', 1)
        demand = self.demand('2026-11-05')
        with_cost = simulate(self.state, demand, production, [], rules, self.calendar, tables=self.tables)
        baseline_rules = deepcopy(rules)
        baseline_rules['joint_production_cost'] = 0
        baseline = simulate(self.state, demand, production, [], baseline_rules, self.calendar, tables=self.tables)
        self.assertEqual(with_cost['status'], 'feasible')
        self.assertEqual(with_cost['daily'][0]['consumption']['M2'], 6000)
        self.assertEqual(with_cost['totals']['total_cost']-baseline['totals']['total_cost'], 12345)
        self.assertEqual(baseline['totals']['profit']-with_cost['totals']['profit'], 12345)

if __name__=='__main__':unittest.main()
