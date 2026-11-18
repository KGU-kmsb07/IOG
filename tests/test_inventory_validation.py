"""Current real game inventory, frozen plans and downstream ordering contracts."""
import contextlib
import io
import json
from pathlib import Path
from copy import deepcopy
import tempfile
import unittest
from unittest.mock import patch
import IOG
from prove.prove_simulator import verify_inventory_plan

ROOT=Path(__file__).resolve().parents[1]


class InventoryValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        status_ref = ROOT / 'tests/fixtures/status_reference.txt'
        if not status_ref.exists():
            raise unittest.SkipTest("status_reference.txt fixture not found")
        cls.temp=tempfile.TemporaryDirectory()
        with (patch('model.ordering.ordering_optimization.optimize',side_effect=AssertionError('next stage not executed')),
              patch('model.production.lot_sizing.supply_replan',side_effect=AssertionError('production frozen')),
              patch('prove.benchmark.predict_candidate',side_effect=AssertionError('demand frozen')),
              contextlib.redirect_stdout(io.StringIO())):
            cls.exit_code=IOG.main(['--mode','validate-inventory','--select','inventory=eoq.none','--status-file',str(status_ref),'--output-root',cls.temp.name])
        cls.report=json.loads(next(Path(cls.temp.name).glob('*/result.json')).read_text())
        cls.validation=cls.report['inventory_validation']
        cls.candidates={c['id']:c for c in cls.validation['candidates']}

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'temp'):
            cls.temp.cleanup()

    def test_real_inventory_and_frozen_plan_not_double_counted(self):
        state=self.validation['raw_state']
        self.assertEqual(state['inventory'],dict(M1=430000,M2=990000,M3=180000,P1=19000,P2=9710))
        req=self.candidates['lfl.none']['requirements']
        self.assertEqual({m:sum(req['gross'][m].values()) for m in ('M1','M2','M3')},dict(M1=430000,M2=1560000,M3=350000))
        self.assertTrue(all(v==0 for rows in req['net'].values() for v in rows.values()))
        self.assertEqual(len(state['production']),4)
        self.assertTrue(all('sequence' not in row for row in state['production']))
        self.assertTrue(all('sequence' in row and 'simulation_sequence_basis' in row for row in self.validation['scenario_state']['production']))

    def test_exact_committed_receipts_and_material_holding(self):
        sim=self.candidates['lfl.none']['comparison_simulation']
        self.assertEqual(sim['daily'][1]['receipts'],dict(M1=0,M2=876000,M3=318000))
        self.assertEqual(sim['daily'][0]['closing']['M2'],388000)
        self.assertEqual(sim['closing_inventory'],dict(M1=0,M2=306000,M3=148000,P1=0,P2=125993))
        self.assertEqual(sim['totals']['material_holding'],2000000)
        self.assertEqual([(o['material'],o['quantity'],o['arrival']) for o in sim['outstanding_orders']],[('M2',2094000,'2026-11-09')])

    def test_all_existing_inventory_lot_strategies_use_equal_inputs(self):
        costs=[]
        for name in ('lfl.none','eoq.none','ww.none'):
            candidate=self.candidates[name]
            self.assertTrue(candidate['selectable'])
            self.assertEqual(candidate['metrics']['requested_quantity'],0)
            self.assertTrue(candidate['validation']['contract_passed'])
            self.assertEqual(candidate['validation']['production_shortfall'],dict(P1=0,P2=0))
            costs.append(candidate['comparison_simulation']['totals'])
        self.assertEqual(costs,[costs[0]]*3)
        self.assertEqual(costs[0]['profit'],42495590)
        self.assertEqual(costs[0]['fg_holding'],10583610)
        self.assertEqual(costs[0]['shortage'],2171750)

    def test_safety_goal_failure_is_not_production_shortage(self):
        for name in ('lfl.ratio', 'eoq.ratio', 'ww.ratio'):
            candidate = self.candidates[name]
            self.assertEqual(candidate['buffer'], dict(M1=7167, M2=26000, M3=5834))
            self.assertTrue(candidate['selectable'])
            self.assertEqual(candidate['metrics']['requested_quantity'], 0)
            self.assertEqual(candidate['comparison_order_plan']['orders'], [])
            self.assertEqual(candidate['validation']['production_shortfall'], dict(P1=0, P2=0))
            self.assertEqual(candidate['validation']['safety_deficits']['M1'], [
                {'date': '2026-11-06', 'quantity': 7167}, {'date': '2026-11-07', 'quantity': 7167}])
            self.assertEqual(candidate['metrics']['profit'], self.candidates['lfl.none']['metrics']['profit'])
            self.assertEqual(candidate['requirements']['safety_replenishment_from']['M1'], '2026-11-08')

    def test_missing_residuals_do_not_become_verified_normal_safety(self):
        with contextlib.redirect_stdout(io.StringIO()):
            candidates=IOG.inventory_candidates([],self.validation['scenario_state'],
                [IOG.parse_date(d) for d in self.validation['demand']['P1']],self.validation['rules'],.05)
        candidate=next(c for c in candidates if c['id']=='normal_service_level')
        self.assertFalse(candidate['selectable'])
        self.assertEqual(candidate['status'],'unavailable')
        self.assertNotIn('comparison_simulation',candidate)
        self.assertEqual(len(self.validation['safety_residual_keys']),42)
        self.assertTrue(all(key[1]<'2026-11-05' for key in self.validation['safety_residual_keys']))
        for name in ('lfl.normal','eoq.normal','ww.normal'):
            self.assertIn(name,self.candidates)
            self.assertTrue(self.candidates[name]['validation']['contract_passed'])
            self.assertTrue(self.candidates[name]['assumptions'])

    def test_downstream_contract_preserves_lots_without_running_optimizer(self):
        for candidate in self.candidates.values():
            if 'validation' not in candidate:continue
            downstream=candidate['validation']['downstream_net_input']
            self.assertEqual(set(downstream),{'M1','M2','M3'})
            for material in downstream:
                self.assertEqual(downstream[material],{row['date']:row['quantity'] for row in candidate['receipts'][material]})
            self.assertTrue(candidate['validation']['contract_passed'])
        self.assertEqual(self.candidates['lfl.none']['validation']['EOQ_ROP_diagnostic_gross_mean']['M1']['ROP'],430000)

    def test_undersized_receipt_contract_detected(self):
        candidate = deepcopy(self.candidates['lfl.ratio'])
        candidate['requirements']['net']['M1']['2026-11-07'] = 2
        candidate['receipts']['M1'] = [dict(date='2026-11-07', quantity=1)]
        proof=verify_inventory_plan(candidate,self.validation['scenario_state'],[],self.validation['rules'])
        self.assertFalse(proof['contract_passed'])
        self.assertTrue(any('undercoverage' in e for e in proof['errors']))

    def test_selection_and_observed_profit_remain_distinct(self):
        self.assertEqual(self.exit_code,0)
        self.assertEqual(self.report['decisions']['selected'],{'inventory':'eoq.none'})
        self.assertFalse(self.report['live_ready'])
        self.assertEqual(self.report['observed_validation']['simulation']['totals']['profit'],95335270)
        decisions=IOG.Decisions();decisions.change('inventory','lfl.ratio')
        with contextlib.redirect_stdout(io.StringIO()):
            chosen = decisions.choose('inventory', list(self.candidates.values()))
        self.assertEqual(chosen['id'], 'lfl.ratio')


if __name__=='__main__':unittest.main()
