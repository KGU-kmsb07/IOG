"""Actual provided game records: independent arithmetic and honest replay scope."""
from pathlib import Path
from copy import deepcopy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from prove.prove_validator import load_state,parse_game_status
from prove.prove_simulator import validate_game_status
from result.profit import load_rules
from result.simulation import simulate
from settings.time import MarketCalendar
from datetime import date,timedelta

ROOT=Path(__file__).resolve().parents[1]
STATUS=ROOT/'tests/fixtures/status_reference.txt'

class ActualGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not STATUS.exists():
            raise unittest.SkipTest(f"Fixture missing: {STATUS}")
        cls.raw=STATUS.read_bytes()
        cls.doc=parse_game_status(cls.raw.decode('utf-8-sig'),STATUS)
        cls.rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        cls.report=validate_game_status(cls.doc,cls.rules)

    def test_all_sections_and_normalized_closing_state(self):
        s=load_state(STATUS)
        self.assertEqual(len(s['observed_game']['sections']),12)
        self.assertEqual(s['date'],'2026-11-05')
        self.assertEqual(s['inventory'],{'P1':19000,'P2':9710,'M1':430000,'M2':990000,'M3':180000})
        self.assertEqual(len(s['orders']),3);self.assertEqual(len(s['production']),4)
        self.assertEqual(s['operating_mode'],'manual');self.assertNotIn('snapshot_at',s)
        self.assertTrue(all('sequence' not in r for r in s['production']))
        self.assertEqual(s['source']['sha256'],hashlib.sha256(self.raw).hexdigest())

    def test_exact_ledger_totals_and_every_daily_field(self):
        r=self.report;t=r['simulation']['totals']
        self.assertEqual((t['revenue'],t['total_cost'],t['profit']),(275101500,179766230,95335270))
        self.assertTrue(r['financial_reconciliation'])
        self.assertTrue(r['proof']['actual_profit_validated'])
        self.assertTrue(all(c['matched'] for c in r['checks']))
        self.assertTrue(all(d['delta']==0 for d in r['proof']['ledger_differences']))
        costs=[25043360,46615520,69066050,39041300]
        for day,cost in zip(r['simulation']['ledger'],costs):self.assertEqual(day['revenue']-day['profit'],cost)

    def test_bom_flows_and_stock(self):
        r=self.report
        self.assertEqual(r['simulation']['closing_inventory'],{'P1':19000,'P2':9710,'M1':430000,'M2':990000,'M3':180000})
        self.assertEqual(sum(d['consumption']['M2'] for d in r['simulation']['daily']),2010000)
        self.assertEqual(sum(d['production']['P1'] for d in r['simulation']['daily']),685000)
        self.assertEqual(sum(d['production']['P2'] for d in r['simulation']['daily']),320000)

    def test_order_fee_is_recognized_with_receipt(self):
        r=self.report;cal=MarketCalendar(date(2026,11,1),date(2026,11,4))
        wrong=deepcopy(r['replay_rules']);wrong['ordering_timing']='order'
        s=simulate(r['opening_state'],{p:{d['date']:d['sales'][p] for d in r['simulation']['daily']} for p in ['P1','P2']},
            [dict(date=x['date'],product=x['product'],jobs=int(x['planned_jobs']),produced_qty=int(x['produced_qty']),
                  makespan=None if x['makespan']=='NULL' else int(x['makespan']),observed=True)
             for x in self.doc['sections']['PRODUCTION_PLANS']['rows'] if x['status']=='Produced'],[],wrong,cal,observed_execution=True)
        # Order-date recognition also charges the two Nov-1 pending orders (3m + 2m)
        # while omitting the Oct-31 M1 fee (1m): net overstatement of 4m.
        self.assertEqual(s['totals']['total_cost'],183766230)
        self.assertEqual(r['simulation']['totals']['ordering'],1000000)

    def test_summary_discrepancy_is_not_rewritten_as_cost(self):
        d={x['product']:x for x in self.report['source_discrepancies']}
        self.assertEqual(d['P1']['ledger_average_extra_cost'],5933333.33)
        self.assertEqual(d['P1']['reported'],5972666.67)
        self.assertEqual(d['P2']['ledger_average_extra_cost'],3125000)
        self.assertEqual(d['P2']['reported'],3203250)
        self.assertFalse(self.report['demand_metrics'][0]['daily_true_demand_validated'])
        self.assertEqual(self.report['demand_metrics'][0]['difference_inferred_demand_minus_sales'],3500)

    def test_tampered_ledger_does_not_pass_by_copying_summary(self):
        d=deepcopy(self.doc)
        row=d['sections']['LEDGER_ENTRIES']['rows'][0];row['expense']=str(int(row['expense'])+1)
        r=validate_game_status(d,self.rules)
        self.assertFalse(r['financial_reconciliation'])
        self.assertEqual(r['simulation']['totals']['profit'],95335270)

    def test_default_planning_cannot_use_missing_custom_sequence(self):
        s={'date':'2026-11-02','inventory':{'P1':0,'P2':0,'M1':1000,'M2':2000,'M3':0},'orders':[],'production':[]}
        plan=[{'date':s['date'],'product':'P1','jobs':1,'produced_qty':1000,'makespan':100,'observed':True}]
        sim=simulate(s,{'P1':{s['date']:0},'P2':{s['date']:0}},plan,[],self.rules,MarketCalendar(date(2026,11,1),date(2026,11,3)))
        self.assertEqual(sim['status'],'infeasible')

    def test_cli_actual_validation_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=subprocess.run([sys.executable,'-B',str(ROOT/'IOG.py'),'--mode','validate-game','--status-file',str(STATUS),'--output-root',tmp],capture_output=True,text=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            report=json.loads(next(Path(tmp).glob('*/result.json')).read_text())
            self.assertTrue(report['game_validation']['financial_reconciliation'])
            self.assertFalse(report['live_ready'])
            self.assertFalse(list(Path(tmp).rglob('manual_instructions.csv')))
        self.assertEqual(STATUS.read_bytes(),self.raw)

class ActualAutoGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path=ROOT/'tests/fixtures/status_auto_reference.txt'
        if not cls.path.exists():
            raise unittest.SkipTest(f"Fixture missing: {cls.path}")
        cls.state=load_state(cls.path)
        cls.doc=cls.state['observed_game']
        cls.rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        cls.report=validate_game_status(cls.doc,cls.rules)

    def test_dashboard_clock_and_last_actual_day_are_separate(self):
        from prove.prove_validator import game_state
        self.assertEqual(self.state['system_date'],'2026-11-06')
        self.assertEqual(self.state['snapshot_date'],'2026-11-05')
        self.assertEqual(self.state['date'],'2026-11-06')
        next_day=deepcopy(self.doc);next_day['sections']['META']['values']['sys_today']='2026-11-07'
        for row in next_day['sections']['LEDGER_ENTRIES']['rows']:
            row['date']=str(date.fromisoformat(row['date'])+timedelta(days=1))
        # Pending M3 is not silently assigned a new ETA when advancing this fixture.
        for row in next_day['sections']['MATERIAL_ORDERS']['rows']:
            if row['delivered_date'] in ('NULL','None','') and row['scheduled_arrival_date']=='2026-11-06':
                row['confirmed_arrival_date']='2026-11-07'
        shifted=game_state(next_day)
        self.assertEqual(shifted['date'],'2026-11-07')
        self.assertEqual(shifted['snapshot_date'],'2026-11-06')

    def test_confirmed_delays_keep_original_lead_but_use_actual_arrival(self):
        from prove.prove_validator import game_orders,game_state
        doc=deepcopy(self.doc)
        row=next(r for r in doc['sections']['MATERIAL_ORDERS']['rows']
                 if r['delivered_date'] in ('NULL','None','') and r['material']=='M3')
        row['confirmed_arrival_date']='2026-11-07'
        state=game_state(doc);orders=game_orders(doc,pending_only=True)
        late=next(o for o in orders if o['material']=='M3')
        self.assertEqual(late['scheduled_arrival'],'2026-11-06')
        self.assertEqual(late['arrival'],'2026-11-07');self.assertTrue(late['delay_confirmed'])
        demand={p:{'2026-11-06':0,'2026-11-07':0} for p in ('P1','P2')}
        sim=simulate(state,demand,[],[],self.report['replay_rules'],MarketCalendar(date(2026,11,6),date(2026,11,7)))
        self.assertEqual(sim['status'],'feasible')
        self.assertEqual(sim['daily'][0]['receipts']['M3'],0)
        self.assertEqual(sim['daily'][1]['receipts']['M3'],500000)
        # The same metadata cannot excuse an illegal new order.
        fake=dict(late,id='fake',date='2026-11-06')
        bad=simulate(self.state,demand,[],[fake],self.report['replay_rules'],MarketCalendar(date(2026,11,6),date(2026,11,7)))
        self.assertIn('invalid_order',[i['code'] for i in bad['issues']])

    def test_overdue_pending_order_requires_confirmed_new_eta(self):
        from prove.prove_validator import game_state
        doc=deepcopy(self.doc);doc['sections']['META']['values']['sys_today']='2026-11-07'
        with self.assertRaisesRegex(ValueError,'확정된 새 입고일'):
            game_state(doc)

    def test_auto_partial_production_and_stockout_reproduce_actual_profit(self):
        r=self.report;t=r['simulation']['totals']
        self.assertTrue(r['financial_reconciliation'])
        self.assertEqual((t['revenue'],t['total_cost'],t['profit']),(286844750,250003680,36841070))
        self.assertEqual(t['shortage'],67500000)
        day=next(x for x in r['simulation']['daily'] if x['date']=='2026-11-05')
        self.assertEqual(day['production']['P1'],73000)
        self.assertEqual(day['lost_sales']['P1'],121500)
        self.assertTrue(all(c['matched'] for c in r['checks']))

    def test_today_receipt_is_not_misclassified_as_a_past_order(self):
        self.assertTrue(all(o['source_mode']=='AUTO' for o in self.state['orders']))
        day=self.state['date'];demand={p:{day:0} for p in ('P1','P2')}
        result=simulate(self.state,demand,[],[],self.report['replay_rules'],MarketCalendar(date(2026,11,6),date(2026,11,7)))
        self.assertEqual(result['status'],'feasible')
        self.assertEqual(result['daily'][0]['receipts']['M3'],500000)
        self.assertEqual(result['closing_inventory']['M3'],605000)

    def test_auto_spt_m1_observations_are_consistent_with_equal_time_tie_orders(self):
        from model.production.makespan import load_tables,WEEKDAYS,makespan
        tables,_=load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        r=validate_game_status(self.doc,self.rules,tables=tables)
        self.assertEqual(len(r['auto_sequence_audit']),9)
        for row in r['auto_sequence_audit']:
            self.assertTrue(row['spt_m1_consistent'])
            self.assertFalse(row['original_order_uniquely_identified'])
            seq=row['sequence_witness'];table=tables[row['product']][WEEKDAYS[date.fromisoformat(row['date']).weekday()]]
            self.assertEqual(sorted(seq),list(range(1,row['executed_jobs']+1)))
            self.assertEqual([table[j][0] for j in seq],sorted(table[j][0] for j in seq))
            self.assertEqual(makespan(table,seq),row['reported_makespan'])

if __name__=='__main__':unittest.main()
