"""Availability, native covariate contracts and evaluation accounting, without API calls."""
from datetime import date,timedelta
from unittest.mock import patch
import unittest
from model.demand.exogenous import Covariates,build
from prove.benchmark import turning_metrics,predict_candidate,select_feature_groups,evaluate_frozen
from settings.time import MarketCalendar

class BetaFeatureTests(unittest.TestCase):
    def test_lightgbm_missing_official_package_has_no_custom_substitute(self):
        import sys
        from model.demand import lightgbm
        with patch.dict(sys.modules,{'lightgbm':None}),self.assertRaises(ImportError):
            lightgbm.predict([100+i for i in range(100)],2)

    def test_availability_audit_does_not_certify_assumed_lag(self):
        source=Covariates({'sources':{'funding':{'availability_basis':'event + 5 min assumption','vintage_verified':False,
            'observations':[{'date':'2026-01-01','value':.001,'available_at':'2026-01-01T01:05:00+09:00'},
                            {'date':'2026-01-01','value':.9,'available_at':'2026-01-01T09:05:00+09:00'}]}}})
        audit=source.audit_lookup('funding','2026-01-01T09:00:00+09:00')
        self.assertEqual(audit['feature_value'],10)
        self.assertTrue(audit['configured_time_gate_passed'])
        self.assertFalse(audit['strict_point_in_time_verified'])
        self.assertFalse(audit['publication_time_verified'])

    def test_frozen_evaluation_rejects_reused_dates_before_inference(self):
        with patch('prove.benchmark.predict_candidate') as predict,self.assertRaises(ValueError):
            evaluate_frozen({}, {}, None,'2026-10-31T23:59:00+09:00','2026-11-01','2026-11-04',used_targets=['2026-11-02'])
        predict.assert_not_called()

    def test_frozen_evaluation_never_reselects_or_changes_ids(self):
        from copy import deepcopy
        selected={'P2':{'wma3':{'baseline':'wma3.fixed','retained_model':'wma3.recursive'}}}
        original=deepcopy(selected)
        rows=[{'date':'2026-11-01','value':100,'close_confirmed':True}]
        def predict(model,*args,**kwargs):
            return {'selectable':True,'anchor':100,'forecast':{'2026-11-01':100 if model=='wma3.fixed' else 120}}
        with patch('prove.benchmark.predict_candidate',side_effect=predict),patch('prove.benchmark.select_feature_groups',side_effect=AssertionError('no reselection')):
            result=evaluate_frozen({'P2':rows},selected,None,'2026-10-31T23:59:00+09:00','2026-11-01','2026-11-01')
        self.assertEqual(selected,original)
        self.assertFalse(result['selection_changed'])
        self.assertTrue(result['results']['P2']['comparisons']['wma3']['worsened']['MAE'])
        self.assertEqual(result['results']['P2']['comparisons']['wma3']['frozen_retained'],'wma3.recursive')

    def test_frozen_partial_scores_keep_full_week_forecast(self):
        selected={'P2':{'wma3':{'baseline':'wma3.fixed','retained_model':'wma3.fixed'}}}
        rows=[{'date':'2026-11-01','value':100,'close_confirmed':True}]
        with patch('prove.benchmark.predict_candidate',return_value={'selectable':True,'anchor':100,'forecast':{'2026-11-01':100}}) as predict:
            result=evaluate_frozen({'P2':rows},selected,None,'2026-10-31T23:59:00+09:00','2026-11-01','2026-11-01',forecast_end='2026-11-07')
        self.assertEqual(predict.call_args.args[5],date(2026,11,7))
        self.assertEqual(result['results']['P2']['models']['wma3.fixed']['n'],1)

    def test_holdout_never_selects_a_different_variable(self):
        def score(val,test):return {'eligible_for_ranking':True,'validation':{'MAE':val},'test':{'MAE':test,'RMSE':test,'Bias':1}}
        scores={'lightgbm':score(10,5),'lightgbm+calendar':score(8,6),'lightgbm+fx':score(9,4)}
        result=select_feature_groups(scores)['lightgbm']
        self.assertEqual(result['selected_on_validation'],'lightgbm+calendar')
        self.assertFalse(result['holdout_gate_passed'])
        self.assertEqual(result['adopted_groups'],[])
        self.assertEqual(result['retained_model'],'lightgbm')
        self.assertEqual(result['evaluation_role'],'model_selection_result')
        self.assertFalse(result['independent_final_evaluation'])

    def test_horizon_turn_score_uses_precomputed_full_path(self):
        r=turning_metrics([{'origin':'x','target':'3','turn_actual':True,'turn_predicted':True,'step_direction_correct':True}])
        self.assertEqual(r['turning_point_counts']['TP'],1)
    def test_late_release_is_not_visible_early(self):
        rows=[{'date':'2026-01-01','value':i+100,'available_at':f'2026-01-{i+2:02}T12:00:00+09:00'} for i in range(8)]
        a=Covariates({'sources':{'DEXKOUS':{'observations':rows}}})
        v=a.value('DEXKOUS','2026-01-07T13:00:00+09:00')
        rows[-1]['value']=999999
        b=Covariates({'sources':{'DEXKOUS':{'observations':rows}}})
        self.assertEqual(v,b.value('DEXKOUS','2026-01-07T13:00:00+09:00'))
        with self.assertRaises(ValueError):a.value('DEXKOUS','2025-12-01T00:00:00+09:00')

    def test_calendar_is_known_and_unknown_external_persists(self):
        rows=[{'date':'2026-01-01','value':.001,'available_at':'2026-01-01T01:00:00+09:00'},
              {'date':'2026-01-02','value':.002,'available_at':'2026-01-02T01:00:00+09:00'}]
        source=Covariates({'sources':{'funding':{'observations':rows}}})
        train=[{'date':'2026-01-01','available_at':'2026-01-01T02:00:00+09:00'},
               {'date':'2026-01-02','available_at':'2026-01-02T02:00:00+09:00'}]
        b=build(train,[date(2026,1,3),date(2026,1,4)],'2026-01-02T23:59:00+09:00',['calendar','funding'],source)
        self.assertEqual(b['past']['funding'],[10,20]);self.assertEqual(b['future']['funding'],[20,20])
        lag=build(train,[date(2026,1,3)],'2026-01-02T23:59:00+09:00',['funding'],source,lag_external=True)
        self.assertEqual(lag['past']['funding'],[10,10])

    def test_strict_turning_points_and_flat_class(self):
        rows=[{'origin':'x','target':'1','anchor':100,'previous_anchor':90,'actual':90,'prediction':95},
              {'origin':'x','target':'2','anchor':100,'previous_anchor':90,'actual':95,'prediction':90}]
        r=turning_metrics(rows)
        self.assertEqual(r['turning_point_counts'],{'TP':1,'FP':0,'FN':1,'TN':0})
        self.assertEqual(r['turning_point_recall'],50)

    def test_variant_never_uses_future_target_rows(self):
        training=[{'date':str(date(2026,9,1)+timedelta(days=i)),'value':100+i,'available_at':str(date(2026,9,2)+timedelta(days=i))+'T00:00:00+09:00','close_confirmed':True} for i in range(30)]
        cal=MarketCalendar(date(2026,1,1),date(2026,12,31))
        args=('chronos2+calendar',training,'P2','2026-10-01T00:00:00+09:00',date(2026,10,1),date(2026,10,3),cal)
        with patch('prove.benchmark.bounded_predict',return_value=[131,132,133]) as fn:
            c=predict_candidate(*args)
            self.assertTrue(c['selectable'])
            self.assertEqual(fn.call_args.args[1][-1],129)
            self.assertEqual(len(fn.call_args.args[4]['_covariates']['past']['dow_sin']),30)

if __name__=='__main__':unittest.main()
