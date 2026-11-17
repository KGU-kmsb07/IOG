from pathlib import Path
from copy import deepcopy
from datetime import date
import contextlib, csv, io, tempfile, unittest
from unittest.mock import patch
from IOG import Decisions, publish
from Lib_installer import inspect
from prove.prove_validator import load_state
from settings.time import build_context, MarketCalendar
from result.profit import load_rules
from result.simulation import simulate

ROOT=Path(__file__).resolve().parents[1]
class FinalIntegrationTests(unittest.TestCase):
    def test_workflow_orders_inventory_procurement_before_production(self):
        import IOG
        ctx=build_context(as_of='2026-11-05T10:00:00+09:00',endgame_date=date(2026,11,7))
        cal=MarketCalendar(date(2026,11,5),date(2026,11,7))
        rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        tables,_=IOG.load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        state=dict(date='2026-11-05',inventory=dict(P1=0,P2=0,M1=10000,M2=40000,M3=10000),orders=[],production=[])
        def forecast(obs,p,*args,**kwargs):
            return [dict(id='sma3',status='available',selectable=True,
                         forecast={str(day):1000 if str(day)=='2026-11-06' else 0 for day in IOG.date_range(date(2026,11,5),date(2026,11,7))})]
        backtests={p:dict(models={'sma3':{'validation':{'MAE':1}}}) for p in ('P1','P2')}
        decisions=Decisions(interactive=True);order=[];choose=decisions.choose
        def review(stage,*args):order.append(stage);return choose(stage,*args)
        output=io.StringIO()
        with patch.object(decisions,'choose',side_effect=review),patch.object(IOG,'compare_operational_demand',side_effect=forecast), \
             patch('builtins.input',return_value=''),contextlib.redirect_stdout(output):
            report=IOG.pipeline({'P1':[],'P2':[]},state,rules,ctx,cal,tables,.05,decisions,backtests=backtests)
        self.assertEqual(order,list(IOG.STAGES))
        self.assertLess(order.index('ordering'),order.index('production.P1'))
        self.assertTrue(report['all_stages_selected']);self.assertTrue(report['prove']['passed'])
        coordination=report['procurement_coordination']
        self.assertEqual(coordination['preliminary_inventory']['id'],coordination['final_inventory']['id'])
        self.assertEqual(coordination['preliminary_ordering']['id'],coordination['final_ordering']['id'])
        for row in report['final']['production']:
            self.assertEqual(row['sequencer'],decisions.selected['production.'+row['product']].split(':')[1])

    def test_stale_inventory_never_backdates_market_or_decision_clock(self):
        from IOG import state_planning_context
        ctx=build_context(as_of='2026-11-06T01:00:00+09:00',endgame_date=date(2026,12,4))
        original=dict(date='2026-11-05',inventory={'P1':123})
        before=deepcopy(original)
        shifted,review=state_planning_context(ctx,original)
        self.assertIs(shifted,ctx)
        self.assertEqual(str(shifted.as_of.date()),'2026-11-06')
        self.assertEqual(shifted.as_of.hour,1)
        self.assertEqual(review['forecast_as_of'],ctx.as_of.isoformat())
        self.assertEqual(review['requested_as_of'],ctx.as_of.isoformat())
        self.assertEqual(original,before)
        fresh,review=state_planning_context(ctx,dict(date='2026-11-06'))
        self.assertIs(fresh,ctx);self.assertIsNone(review)
        # Simulated game_state output where planning_day advances to 2026-11-06 while sys_today is still 2026-11-05
        stale_sys,review=state_planning_context(ctx,dict(date='2026-11-06',system_date='2026-11-05'))
        self.assertIs(stale_sys,ctx);self.assertIsNotNone(review);self.assertEqual(review['state_date'],'2026-11-05')
        fresh_sys,review=state_planning_context(ctx,dict(date='2026-11-07',system_date='2026-11-06'))
        self.assertIs(fresh_sys,ctx);self.assertIsNone(review)



    def test_number_one_selects_best_mae_and_unavailable_has_no_rank(self):
        rows=[dict(id='failed',status='failed',selectable=False,metrics={'MAE':0}),
              dict(id='worse',status='available',selectable=True,metrics={'MAE':20}),
              dict(id='better',status='available',selectable=True,metrics={'MAE':10,'WAPE':2})]
        before=deepcopy(rows);output=io.StringIO();d=Decisions(interactive=True)
        with patch('builtins.input',return_value='1'),contextlib.redirect_stdout(output):
            chosen=d.choose('demand.P1',rows,'better')
        self.assertEqual(chosen['id'],'better');self.assertEqual(rows,before)
        text=output.getvalue()
        self.assertIn('1. [1등] better',text)
        self.assertLess(text.index('[1등] better'),text.index('[2등] worse'))
        self.assertIn('[선택 불가] failed',text);self.assertIn('WAPE=2.000',text)

    def test_profit_order_and_safety_guard_remain_distinct(self):
        rows=[dict(id='risk',status='scenario_only',selectable=True,recommendable=False,metrics={'profit':100}),
              dict(id='safe',status='scenario_only',selectable=True,recommendable=True,metrics={'profit':80})]
        d=Decisions(interactive=True)
        with patch('builtins.input',return_value='1'),contextlib.redirect_stdout(io.StringIO()):
            chosen=d.choose('discount',rows,'safe')
        self.assertEqual(chosen['id'],'safe')
        for stage,key,values in [('production.P1','production_fg_shortage_cost',(10,20)),
                                 ('ordering','profit',(20,10))]:
            rows=[dict(id='worse',status='available',selectable=True,metrics={key:values[1]}),
                  dict(id='better',status='available',selectable=True,metrics={key:values[0]})]
            with patch('builtins.input',return_value='1'),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(Decisions(interactive=True).choose(stage,rows,'better')['id'],'better')

    def test_eof_does_not_confirm_a_recommendation(self):
        d=Decisions(interactive=True)
        with patch('builtins.input',side_effect=EOFError),contextlib.redirect_stdout(io.StringIO()):
            chosen=d.choose('demand.P1',[dict(id='sma3',status='available',selectable=True)],'sma3')
        self.assertEqual(chosen['id'],'sma3')
        self.assertEqual(d.selected,{})
        self.assertEqual(d.preview['demand.P1']['selection'],'comparison_preview')

    def test_explicit_enter_is_a_user_choice(self):
        d=Decisions(interactive=True)
        with patch('builtins.input',return_value=''),contextlib.redirect_stdout(io.StringIO()):
            d.choose('demand.P1',[dict(id='sma3',status='available',selectable=True)],'sma3')
        self.assertEqual(d.selected,{'demand.P1':'sma3'})

    def test_naive_is_visible_but_never_an_automatic_fallback(self):
        baseline=dict(id='naive',status='available',selectable=True,metrics={'MAE':1})
        rows=[baseline,dict(id='sma3',status='available',selectable=True,metrics={'MAE':2})]
        output=io.StringIO()
        with patch('builtins.input',return_value=''),contextlib.redirect_stdout(output):
            chosen=Decisions(interactive=True).choose('demand.P1',rows,'naive')
        self.assertEqual(chosen['id'],'sma3')
        self.assertIn('비교 기준·선택 제외',output.getvalue())
        self.assertIn('직전 값 유지·비교 기준 (naive)',output.getvalue())
        decisions=Decisions(interactive=True)
        with patch('builtins.input',return_value=''),contextlib.redirect_stdout(io.StringIO()):
            chosen=decisions.choose('demand.P1',[baseline],'naive')
        self.assertIsNone(chosen)
        self.assertFalse(decisions.selected)
        # The baseline is forbidden through interactive, CLI and restored selections.
        with patch('builtins.input',side_effect=['naive','sma3']),contextlib.redirect_stdout(io.StringIO()):
            chosen=Decisions(interactive=True).choose('demand.P2',rows,'sma3')
        self.assertEqual(chosen['id'],'sma3')
        with self.assertRaises(ValueError):
            Decisions().change('demand.P1','naive')
        restored=Decisions({'selected':{'demand.P1':'naive','production.P1':'daily:neh','ordering':'milp'}})
        self.assertEqual(restored.selected,{})

    def test_operational_recommendation_excludes_frozen_naive_winner(self):
        import IOG
        context=build_context(as_of='2026-11-06T10:00:00+09:00',endgame_date=date(2026,11,7))
        rows=[dict(id=name,status='available',selectable=True,forecast={'2026-11-07':0})
              for name in ('naive','sma3')]
        scores={p:dict(recommended='naive',models={
            'naive':dict(validation={'MAE':1}), 'sma3':dict(validation={'MAE':2})}) for p in ('P1','P2')}
        decisions=Decisions()
        output=io.StringIO()
        with patch.object(IOG,'compare_operational_demand',return_value=rows),contextlib.redirect_stdout(output):
            IOG.pipeline({'P1':[],'P2':[]},None,{'end_inclusive':True},context,None,None,.05,
                         decisions,backtests=scores)
        self.assertEqual(decisions.preview['demand.P1']['id'],'sma3')
        self.assertEqual(decisions.preview['demand.P2']['id'],'sma3')
        self.assertIn('Naive 기준 1.000보다 큽니다',output.getvalue())

    def test_production_menu_groups_algorithms_then_preserves_lot_choice(self):
        rows=[dict(id=policy+':'+seq,status='available',selectable=True,
                   comparison_simulation={'status':'feasible'},metrics={'profit':profit})
              for seq,profit in [('neh',200),('spt.machine1',100)] for policy in ('daily','weekly')]
        output=io.StringIO()
        with patch('builtins.input',side_effect=['2','2']),contextlib.redirect_stdout(output):
            result=Decisions(interactive=True).choose('production.P1',rows,'daily:neh')
        self.assertEqual(result['id'],'weekly:spt.machine1')
        self.assertEqual(output.getvalue().count('[1등]'),1)
        self.assertIn('로트 정책 4개는 내부 비교',output.getvalue())

    def test_hardware_detection_reports_the_running_interpreter(self):
        import sys
        env=inspect()
        self.assertEqual(env['executable'],sys.executable)
        self.assertEqual(env['compute']['device'],'cuda' if env['compute']['cuda_available'] else 'cpu')

    def test_actual_unknown_sequences_are_not_fabricated(self):
        raw=ROOT/'tests/fixtures/status_reference.txt'
        if not raw.exists():
            self.skipTest("status_reference.txt fixture not found")
        before=raw.read_bytes()
        state=load_state(raw)
        self.assertEqual(len(state['production']),4)
        self.assertTrue(all('sequence' not in row for row in state['production']))
        self.assertIn('future_custom_sequences',state['unverified'])
        self.assertEqual(raw.read_bytes(),before)

    def test_preview_separates_nextday_discount_from_future_plan_and_forecast(self):
        rules=load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")
        ctx=build_context(as_of='2026-11-05T11:00:00+09:00',endgame_date=date(2026,11,7))
        cal=MarketCalendar(date(2026,11,5),date(2026,11,7))
        state=dict(date='2026-11-05',inventory=dict(P1=100,P2=100,M1=0,M2=0,M3=0),
                   orders=[dict(id='existing',date='2026-11-02',arrival='2026-11-05',material='M1',mode='normal',quantity=1)],production=[])
        demand={p:{'2026-11-05':1,'2026-11-06':1,'2026-11-07':0} for p in ('P1','P2')}
        discounts={p:{'2026-11-06':0,'2026-11-07':0} for p in ('P1','P2')}
        sim=simulate(state,demand,[],[],rules,cal,discounts=discounts,terminal=True)
        report=dict(status='selected_scenario',live_ready=False,context=ctx.to_dict(),state=state,rules=rules,selected_base_demand=demand,
                    final=dict(production=[],orders=[],discounts=discounts,simulation=sim))
        with tempfile.TemporaryDirectory() as tmp:
            dest=publish(report,Path(tmp),'test')
            self.assertFalse((dest/'manual_instructions.csv').exists())
            with (dest/'scenario_instructions.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
            self.assertEqual({r['input_timing'] for r in rows if r['kind']=='demand_forecast'},{'forecast_reference_only'})
            self.assertEqual({r['input_timing'] for r in rows if r['kind']=='discount' and r['date']=='2026-11-06'},{'today_for_next_day'})
            self.assertEqual({r['input_timing'] for r in rows if r['kind']=='discount' and r['date']=='2026-11-07'},{'future_plan'})
            self.assertEqual({r['input_timing'] for r in rows if r['kind']=='committed_order'},{'existing_record_do_not_resubmit'})
            with (dest/'scenario_daily.csv').open(encoding='utf-8-sig') as f:ledger=list(csv.DictReader(f))
            self.assertEqual(sum(float(r['profit']) for r in ledger),sim['totals']['profit'])

if __name__=='__main__':unittest.main()
