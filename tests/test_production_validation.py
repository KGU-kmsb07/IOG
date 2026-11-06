"""Requested production rules and existing algorithms against the supplied 20-stage tables."""
import unittest
from pathlib import Path
from datetime import date
from copy import deepcopy
from model.production import lot_sizing, spt, dispatching, neh, local_search, metaheuristics
from model.production.makespan import load_tables, makespan, validate_sequence, WEEKDAYS
from result.profit import load_rules, production_cost
from result.simulation import simulate
from settings.time import MarketCalendar

ROOT = Path(__file__).resolve().parents[1]


def independent_completion(table, sequence):
    # Column-first full matrix, independent of the rolling row implementation.
    completion = [[0]*20 for _ in sequence]
    for machine in range(20):
        for i, job in enumerate(sequence):
            completion[i][machine] = max(completion[i-1][machine] if i else 0,
                completion[i][machine-1] if machine else 0)+table[job][machine]
    return completion


class ProductionValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.table_hash = load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        cls.rules = load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        cls.calendar = MarketCalendar(date(2026,11,1), date(2026,11,8))

    def test_all_fourteen_tables_and_twenty_machine_recurrence(self):
        for product in ('P1','P2'):
            for weekday in WEEKDAYS:
                table = self.tables[product][weekday]
                self.assertEqual(set(table), set(range(1,501)))
                self.assertTrue(all(len(v)==20 for v in table.values()))
                sequence = list(range(1,501))
                actual = makespan(table, sequence, details=True)
                expected = independent_completion(table, sequence)
                self.assertEqual(actual['completion'], expected)
                self.assertEqual(actual['makespan'], expected[-1][-1])

    def test_all_existing_sequencers_execute_real_twenty_stage_tables(self):
        for product in ('P1','P2'):
            table = self.tables[product]['mon']; jobs = list(range(1,13))
            baseline = makespan(table, neh.sequence(table,jobs))
            for strategy in lot_sizing.SEQUENCERS:
                result = lot_sizing.sequence_jobs(table,12,strategy)
                validate_sequence(table,result['sequence'],jobs)
                self.assertEqual(result['makespan'], independent_completion(table,result['sequence'])[-1][-1])
                if strategy in ('local_search','annealing','ga','ils'):
                    self.assertLessEqual(result['makespan'],baseline)
            self.assertEqual(lot_sizing.sequence_jobs(table,12,'spt.machine1')['sequence'], spt.sequence(table,jobs,0))
            self.assertEqual(lot_sizing.sequence_jobs(table,12,'lpt')['sequence'], dispatching.sequence(table,jobs,'lpt'))

    def test_local_and_metaheuristic_trace_and_fixed_seed(self):
        table=self.tables['P1']['thu']; initial=neh.sequence(table,range(1,21))
        for function in (local_search.improve,metaheuristics.anneal,metaheuristics.genetic_algorithm,metaheuristics.iterated_local_search):
            first=function(table,initial,budget=64); second=function(table,initial,budget=64)
            self.assertEqual(first,second)
            self.assertEqual(first['trace'],sorted(first['trace'],reverse=True))
            self.assertEqual(first['makespan'],makespan(table,first['sequence']))

    def test_dynamic_policy_uses_loaded_setup_not_hidden_default(self):
        r=deepcopy(self.rules);r['setup']['P1']=1
        state={'date':'2026-11-02','inventory':dict(P1=0,P2=0,M1=100000,M2=200000,M3=0),'orders':[],'production':[]}
        demand={'2026-11-02':10000,'2026-11-03':10000}
        plan,_=lot_sizing.make_plan(demand,state,'P1',r,self.calendar,self.tables,'dynamic','fcfs')
        self.assertEqual([row['jobs'] for row in plan],[10,10])
        r['setup']['P1']=5000000
        plan,_=lot_sizing.make_plan(demand,state,'P1',r,self.calendar,self.tables,'dynamic','fcfs')
        self.assertEqual([row['jobs'] for row in plan],[20])

    def test_thousand_unit_rounding_and_maximum_jobs(self):
        state={'date':'2026-11-02','inventory':dict(P1=0,P2=0,M1=1000000,M2=3000000,M3=1000000),'orders':[],'production':[]}
        plan,score=lot_sizing.make_plan({'2026-11-02':500001},state,'P1',self.rules,self.calendar,self.tables,'daily','fcfs')
        self.assertEqual(plan[0]['jobs'],500)
        self.assertEqual(score['lost_sales_without_material_constraints'],1)
        plan,_=lot_sizing.make_plan({'2026-11-02':1001},state,'P1',self.rules,self.calendar,self.tables,'daily','fcfs')
        self.assertEqual(plan[0]['jobs'],2)
        invalid=[dict(date=state['date'],product='P1',jobs=501,sequence=list(range(1,502)),makespan=100)]
        simulation=simulate(state,{'P1':{state['date']:0},'P2':{state['date']:0}},invalid,[],self.rules,self.calendar,end=state['date'],tables=self.tables)
        self.assertIn('invalid_jobs',[i['code'] for i in simulation['issues']])
        self.assertEqual(simulation['daily'][0]['production']['P1'],0)

    def test_product_calendar_and_material_consumption(self):
        state={'date':'2026-11-01','inventory':dict(P1=0,P2=0,M1=1000,M2=6000,M3=2000),'orders':[],'production':[]}
        plan=[]
        for p in ('P1','P2'):
            seq=lot_sizing.sequence_jobs(self.tables[p]['sun'],1,'fcfs')
            plan.append(dict(date=state['date'],product=p,jobs=1,**seq))
        simulation=simulate(state,{'P1':{state['date']:0},'P2':{state['date']:1000}},plan,[],self.rules,self.calendar,end=state['date'],tables=self.tables)
        self.assertIn('closed_production_day',[i['code'] for i in simulation['issues']])
        self.assertEqual(simulation['daily'][0]['production'],dict(P1=0,P2=1000))
        self.assertEqual(simulation['daily'][0]['consumption'],dict(M1=0,M2=2000,M3=1000))

    def test_paid_overtime_and_setups_match_observed_ledger(self):
        for product,cmax,expense in [('P1',13515,25000000),('P1',13142,24200000),('P1',12261,22400000),
                                    ('P2',12085,21000000),('P2',10688,18200000),('P2',9469,15800000),('P2',8571,14000000)]:
            self.assertEqual(sum(production_cost(product,cmax,self.rules).values()),expense)
        for product in ('P1','P2'):
            self.assertEqual(production_cost(product,0,self.rules,active=False),dict(setup=0,labor=0))


if __name__=='__main__':unittest.main()
