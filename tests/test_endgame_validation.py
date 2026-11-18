"""Endgame: inventory transitions, immutable records, conditional solver proof and closing-date scope."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import unittest
from model.endgame import endgame_optimization as endgame
from model.production.makespan import load_tables
from model.production.lot_sizing import sequence_jobs
from model.inventory import mrp
from model.ordering.normal_emergency import plan as order_plan
from result.profit import load_rules
from result.simulation import simulate
from settings.time import MarketCalendar,date_range

ROOT=Path(__file__).resolve().parents[1]

class EndgameValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        cls.rules.update(purchase_timing='receipt',ordering_timing='receipt')
        cls.calendar=MarketCalendar(date(2026,11,1),date(2026,12,6))
        cls.tables,_=load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")

    def state(self,**inventory):
        return dict(date='2026-11-02',inventory=dict(P1=0,P2=0,M1=10000,M2=20000,M3=10000)|inventory,orders=[],production=[])

    def demand(self,end='2026-11-04',amount=100):
        return {p:{str(d):amount if p=='P1' else 0 for d in date_range(date(2026,11,2),date.fromisoformat(end))} for p in ('P1','P2')}

    def test_seed_deducts_daily_sales_before_next_day_need(self):
        s=self.state();d=self.demand('2026-11-03',1000)
        result=endgame.endgame_profit_max(s,d,self.rules,self.calendar,self.tables,date(2026,11,3))
        self.assertEqual([(r['date'],r['jobs']) for r in result['production']],[('2026-11-02',1),('2026-11-03',1)])
        self.assertFalse(result['optimal'])
        sim=simulate(s,d,result['production'],[],self.rules,self.calendar,tables=self.tables)
        self.assertEqual(sim['closing_inventory']['P1'],0)

    def test_seed_uses_existing_fg_instead_of_unnecessary_early_production(self):
        s=self.state(P1=1500);d=self.demand('2026-11-03',1000)
        result=endgame.endgame_profit_max(s,d,self.rules,self.calendar,self.tables,date(2026,11,3))
        self.assertEqual([(r['date'],r['jobs']) for r in result['production']],[('2026-11-03',1)])

    def test_endgame_search_preserves_selected_methods_and_marks_equal_actions(self):
        from unittest.mock import patch
        ids={'P1':'daily:spt.machine1','P2':'daily:ils'}
        with patch('model.ordering.ordering_optimization.optimize',side_effect=AssertionError('발주 방식 변경 금지')):
            rows=endgame.compare(self.state(P1=1000),self.demand(),[],[],self.rules,self.calendar,self.tables,
                '2026-11-04',production_ids=ids,procurement_method='normal_only',inventory_method='rop',
                search=True,max_seconds=.1,maxiter=1)
        self.assertEqual(rows[0]['search']['full_pair_space'],16)
        self.assertTrue(any(row.get('identical_plan_as') for row in rows))
        for row in rows:
            for job in row.get('production',[]):
                self.assertEqual(job['sequencer'],ids[job['product']].split(':')[1])
            self.assertTrue(all(o['mode']=='normal' for o in row.get('orders',[])))

    def test_no_claimed_global_optimality_or_invented_terminal_refund(self):
        s=self.state(P1=1000);d=self.demand()
        rows=endgame.compare(s,d,[],[],self.rules,self.calendar,self.tables,'2026-11-04')
        self.assertTrue(all(not r['optimal'] for r in rows))
        self.assertTrue(all(not r['global_optimal'] for r in rows))
        self.assertFalse(rows[0]['terminal_valuation']['verified'])
        self.assertTrue(rows[0]['terminal_valuation']['neutral_default'])
        self.assertEqual(rows[0]['metrics']['terminal'],0)
        self.assertEqual(rows[0]['remaining_inventory']['P1'],700)
        self.assertEqual(endgame.recommended_id(rows),'keep')

    def test_actual_cutoff_and_full_date_coverage(self):
        rules=deepcopy(self.rules);rules['end_inclusive']=False
        rows=endgame.compare(self.state(P1=1000),self.demand(),[],[],rules,self.calendar,self.tables,'2026-11-04')
        self.assertEqual(rows[0]['terminal_date'],'2026-11-03')
        self.assertEqual(list(rows[0]['demand']['P1']),['2026-11-02','2026-11-03'])
        broken=self.demand();del broken['P1']['2026-11-03']
        result=endgame.compare(self.state(),broken,[],[],self.rules,self.calendar,self.tables,'2026-11-04')
        self.assertEqual(result[0]['status'],'insufficient_data')

    def test_new_unusable_arrivals_rejected_without_canceling_committed_orders(self):
        s=self.state(P1=1000)
        committed=dict(id='committed',material='M3',mode='normal',quantity=100,date='2026-11-01',arrival='2026-11-06')
        s['orders']=[committed]
        new=dict(id='new',material='M1',mode='normal',quantity=100,date='2026-11-02',arrival='2026-11-05')
        rows=endgame.compare(s,self.demand(),[],[new],self.rules,self.calendar,self.tables,'2026-11-04')
        keep=rows[0];self.assertFalse(keep['selectable']);self.assertEqual(keep['new_unusable_orders'],[new])
        clean=next(r for r in rows if r['id']=='no_new_orders')
        self.assertTrue(clean['selectable'])
        self.assertEqual(clean['simulation']['outstanding_orders'][0]['id'],'committed')
        self.assertEqual(s['orders'],[committed])

    def test_native_ordering_solver_runs_and_certificate_is_conditional(self):
        try:
            import numpy
            import scipy.optimize
        except ImportError:
            self.skipTest("numpy/scipy 미설치 환경에서는 MILP procurement 테스트를 건너뜁니다.")
        s=self.state(M1=0,M2=0,M3=0);d=self.demand('2026-11-06',0);d['P1']['2026-11-06']=1000
        seq=sequence_jobs(self.tables['P1']['fri'],1,'neh')
        production=[dict(date='2026-11-06',product='P1',jobs=1,**seq)]
        req=mrp.requirements(production,s,date_range(date(2026,11,2),date(2026,11,6)),self.rules)
        receipts={m:[dict(date=day,quantity=q) for day,q in req['net'][m].items() if q] for m in ('M1','M2','M3')}
        orders=order_plan(receipts,s,self.rules)['orders'];original=deepcopy((s,d,production,orders))
        rows=endgame.compare(s,d,production,orders,self.rules,self.calendar,self.tables,'2026-11-06',search=True,max_seconds=1,maxiter=1)
        optimized=next(r for r in rows if r['id']=='milp.procurement')
        self.assertTrue(optimized['selectable'])
        self.assertTrue(optimized['solver']['solver_executed'])
        self.assertTrue(optimized['procurement_optimal'])
        self.assertFalse(optimized['optimal']);self.assertFalse(optimized['global_optimal'])
        self.assertEqual((s,d,production,orders),original)
        self.assertEqual(rows[0]['simulation'],simulate(s,d,production,orders,self.rules,self.calendar,tables=self.tables,terminal=True))

    def test_negative_delta_never_recommended_and_tie_retains_keep(self):
        rows=endgame.compare(self.state(P1=1000),self.demand(),[],[],self.rules,self.calendar,self.tables,'2026-11-04',search=True,max_seconds=.1,maxiter=1)
        self.assertEqual(endgame.recommended_id(rows),'keep')
        for row in rows:
            if row.get('metrics',{}).get('profit_delta_vs_keep',0)<0:self.assertFalse(row['recommended'])

    def test_discount_schedule_is_preserved_in_every_endgame_alternative(self):
        s=self.state(P1=1000);d=self.demand();discounts={'P1':{'2026-11-03':.1},'P2':{}}
        rows=endgame.compare(s,d,[],[],self.rules,self.calendar,self.tables,'2026-11-04',discounts=discounts)
        keep=rows[0];self.assertEqual(keep['discounts'],discounts)
        baseline=simulate(s,d,[],[],self.rules,self.calendar,tables=self.tables,discounts=discounts,terminal=True)
        self.assertEqual(keep['simulation'],baseline)
        self.assertTrue(all(row['discounts']==discounts for row in rows))

if __name__=='__main__':unittest.main()
