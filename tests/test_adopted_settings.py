"""Operational routing of frozen beta choices, without a new feature selection/backtest."""
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch
import contextlib
import io
import unittest
import IOG
from prove import benchmark
from settings.time import MarketCalendar

class AdoptedSettingsTests(unittest.TestCase):
    def test_editable_future_plans_preserve_source_and_locked_records(self):
        state = dict(date='2026-11-05', inventory={}, production=[
            dict(date='2026-11-05', product='P1', jobs=2, status='Planned', editable=True),
            dict(date='2026-11-06', product='P2', jobs=3, status='Planned', editable=False),
            dict(date='2026-11-04', product='P1', jobs=1, status='Planned', editable=True)])
        before = deepcopy(state)
        planned = IOG.editable_planning_state(state)
        self.assertEqual(state, before)
        self.assertEqual(planned['replaced_future_production'], state['production'][:1])
        self.assertEqual(planned['production'], state['production'][1:])
        changed = deepcopy(state); changed['production'][0]['jobs'] = 4
        self.assertEqual(IOG.editable_planning_state(changed)['replaced_future_production'][0]['jobs'], 4)

    def test_original_missing_sequences_are_unknown_not_proven_infeasible(self):
        from prove.prove_validator import load_state
        from result.profit import load_rules
        from model.production.makespan import load_tables
        from model.inventory import mrp
        from settings.time import date_range
        args=IOG.make_parser().parse_args([])
        fixture_path = IOG.PROJECT_ROOT/'tests/fixtures/status_reference.txt'
        if not fixture_path.exists():
            self.skipTest("status_reference.txt fixture not found")
        state=load_state(fixture_path);before=deepcopy(state)
        rules=load_rules(args.settings_file)
        tables,_=load_tables(args.processing_zip)
        dates=date_range(date(2026,11,5),date(2026,11,6))
        cal=MarketCalendar(dates[0],dates[-1])
        req=mrp.requirements([],state,dates,rules)
        inventory=dict(receipts={m:[dict(date=d,quantity=q) for d,q in path.items() if q] for m,path in req['net'].items()},buffer={m:0 for m in req['net']})
        demand={p:{str(d):0 for d in dates} for p in ('P1','P2')}
        rows=IOG.ordering_candidates(inventory,[],state,demand,rules,cal,tables,{})
        self.assertTrue(all(r['status']=='insufficient_data' and not r['selectable'] for r in rows))
        self.assertTrue(all(len(r['input_gaps'])==4 for r in rows))
        self.assertEqual(state,before)

    def test_unavailable_candidate_is_not_presented_as_a_recommendation(self):
        choices=[dict(id='timesfm+fx',status='failed',selectable=False,metrics={'MAE':1},reason='missing jax'),
                 dict(id='naive',status='available',selectable=True,metrics={'MAE':2})]
        output=io.StringIO();d=IOG.Decisions()
        with contextlib.redirect_stdout(output):chosen=d.choose('demand.P1',choices,'timesfm+fx')
        self.assertIsNone(chosen)
        self.assertNotIn('시스템 추천: timesfm+fx',output.getvalue())
        self.assertIn('missing jax',output.getvalue())
        self.assertFalse(d.selected)

    def test_frozen_profiles_preserve_baselines_and_exclude_rejected_features(self):
        _,plan,_=IOG.demand_profile_paths()
        as_of=plan.get('recovery_generated_at','2026-11-05T12:00:00+09:00')
        options,scores,meta=IOG.adopted_demand_settings(as_of)
        self.assertEqual(meta['retained']['P1']['chronos2'],'chronos2+fx')
        self.assertEqual(meta['retained']['P1']['timesfm'],'timesfm+fx')
        self.assertEqual(meta['retained']['P2']['lightgbm'],'lightgbm+calendar,funding')
        self.assertEqual(meta['retained']['P2']['chronos2'],'chronos2+calendar')
        self.assertEqual(meta['retained']['P2']['timesfm'],'timesfm')
        for p in ('P1','P2'):
            self.assertTrue(set(benchmark.DEMAND_IDS)<=set(options['adopted_models'][p]))
            self.assertEqual(len(options['adopted_models'][p]),11)
            self.assertEqual(set(scores[p]['models']),set(options['adopted_models'][p]))
            self.assertIn(scores[p]['status'],('reused_frozen_selection_scores','regenerated_fixed_profile_scores'))
        self.assertNotIn('lightgbm+nasdaq',options['adopted_models']['P1'])
        self.assertNotIn('timesfm+calendar,funding',options['adopted_models']['P2'])
        self.assertFalse(meta['publication_vintages_verified'])

    def test_scores_after_forecast_origin_are_never_loaded(self):
        options,scores,meta=IOG.adopted_demand_settings('2026-10-01T12:00:00+09:00')
        self.assertEqual(scores,{})
        self.assertFalse(meta['applied'])
        self.assertEqual(options['adopted_models']['P1'],list(benchmark.DEMAND_IDS))

    def test_missing_external_cache_never_replaces_adopted_covariates_with_fake_values(self):
        original=Path.read_text
        target=IOG.PROJECT_ROOT/'outputs/beta_features/exogenous.json'
        def read(path,*args,**kwargs):
            if path==target:raise FileNotFoundError(str(path))
            return original(path,*args,**kwargs)
        with patch.object(Path,'read_text',read):
            options,_,meta=IOG.adopted_demand_settings('2026-11-05T12:00:00+09:00')
        self.assertTrue(meta['missing'])
        self.assertEqual(options['exogenous_data'],{'sources':{}})
        history=[dict(date=d,value=100,close_confirmed=True,available_at=d+'T18:00:00+09:00')
                 for d in ('2026-11-02','2026-11-03','2026-11-04')]
        cal=MarketCalendar(date(2026,11,1),date(2026,11,7))
        result=benchmark.predict_candidate('chronos2+fx',history,'P1','2026-11-05T12:00:00+09:00',date(2026,11,5),date(2026,11,6),cal,**options)
        self.assertFalse(result['selectable']);self.assertNotIn('forecast',result)
        self.assertIn('no observation available',result['reason'])

    def test_untrusted_scores_are_excluded_while_frozen_models_still_run(self):
        original=Path.read_bytes
        target=IOG.demand_profile_paths()[2]
        def read(path):
            raw=original(path)
            return raw+b' ' if path==target else raw
        with patch.object(Path,'read_bytes',read):
            options,scores,meta=IOG.adopted_demand_settings('2026-11-05T23:59:00+09:00')
        self.assertTrue(all(s['status']=='unavailable' for s in scores.values()))
        self.assertTrue(any('해시 불일치' in s for s in meta['missing']))
        self.assertIn('timesfm+fx',options['adopted_models']['P1'])

    def test_missing_scores_do_not_stop_inference_or_invent_metrics(self):
        original=Path.read_bytes;target=IOG.demand_profile_paths()[2]
        def read(path):
            if path==target:raise FileNotFoundError(str(path))
            return original(path)
        with patch.object(Path,'read_bytes',read):
            options,scores,meta=IOG.adopted_demand_settings('2026-11-05T23:59:00+09:00')
        self.assertEqual(scores['P1']['models'],{})
        self.assertTrue(scores['P1']['reason']);self.assertTrue(meta['missing'])
        self.assertEqual(len(options['adopted_models']['P1']),11)
