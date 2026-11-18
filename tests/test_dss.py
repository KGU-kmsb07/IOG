"""Independent numerical cases and full CLI regression tests for the v2 DSS."""
from copy import deepcopy
from datetime import date, datetime
import contextlib
import io
import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
from IOG import Decisions, pipeline, demo_inputs, STAGES
from settings.time import MarketCalendar, build_context, date_range
from result.profit import load_rules, production_cost, MATERIALS
from result.simulation import simulate
from model.production.makespan import makespan, insertion_costs, load_tables
from model.production import neh, spt, local_search, metaheuristics
from model.inventory import mrp, dynamic_lot, eoq_rop, safety_stock
from model.ordering import normal_emergency, ordering_optimization
from model.demand import wma3, technical
from prove import benchmark, prove_simulator, prove_robustness
from prove.prove_validator import load_market, load_state
from model.discount.demend_response import response
from model.discount import discount_optimization
from model.endgame import endgame_optimization


def calendar(start=date(2018, 5, 5), end=date(2027, 1, 1), holidays=()):
    # Explicit deterministic test calendar independent of optional package installation.
    schedule = {'start': str(start), 'end': str(end), 'known_at': '2018-01-01T00:00:00+09:00',
                'source': 'synthetic_test_calendar', 'verified': False,
                'sessions': {str(d): str(d)+'T15:30:00+09:00' for d in date_range(start, end)
                             if d.weekday() < 5 and d not in holidays}}
    return MarketCalendar(start, end, schedule=schedule)


def rules():
    return load_rules(ROOT/"userinput/professor's files/IOG_program_setting.txt")


def state(day='2026-11-02', **stock):
    return {'date': day, 'inventory': dict(P1=0, P2=0, M1=0, M2=0, M3=0) | stock,
            'production': [], 'orders': [], 'balance': 0}


def obs(day, value):
    return {'date': day, 'value': value, 'close_confirmed': True,
            'available_at': day+'T18:00:00+09:00', 'source': 'synthetic'}


class ForecastTests(unittest.TestCase):
    def test_wma_hand_calculation(self):
        self.assertAlmostEqual(wma3.predict([100, 110, 120], 2)[0], 680/6)
        self.assertAlmostEqual(wma3.predict([100, 110, 120], 2)[1], 115)
        self.assertEqual(wma3.predict([100, 110, 120], 2, 'wma3.fixed'), [680/6]*2)
        self.assertEqual(wma3.predict([100, 110, 120], 2, 'naive'), [120]*2)
        self.assertEqual(wma3.predict([100, 110, 120], 2, 'sma3'), [110]*2)

    def test_bridge_forecast_and_future_invariance(self):
        cal = calendar()
        history = [obs('2026-10-29', 100), obs('2026-10-30', 110), obs('2026-10-31', 120)]
        args = ('wma3.recursive', history, 'P2', '2026-10-31T23:59:00+09:00', date(2026,11,2), date(2026,11,3), cal)
        result = benchmark.predict_candidate(*args)
        self.assertAlmostEqual(result['forecast']['2026-11-02'], 115)
        future = obs('2026-11-01', 99999999)
        other = benchmark.predict_candidate(args[0], history+[future], *args[2:])
        self.assertEqual(result['forecast'], other['forecast'])
        self.assertEqual(result['input_hash'], other['input_hash'])

    def test_p1_holiday_zero_does_not_enter_recursion(self):
        cal = calendar(holidays=[date(2026,11,2)])
        history = [obs('2026-10-28', 100), obs('2026-10-29',110),obs('2026-10-30',120)]
        c = benchmark.predict_candidate('wma3.recursive', history, 'P1', '2026-10-31T23:59:00+09:00',
                                        date(2026,11,1), date(2026,11,4), cal)
        self.assertEqual(c['forecast']['2026-11-02'], 0)
        self.assertAlmostEqual(c['forecast']['2026-11-03'], 680/6)
        self.assertAlmostEqual(c['forecast']['2026-11-04'], 115)

    def test_metrics_and_zero_denominator(self):
        m = benchmark.metrics([10,20], [12,16], [10,10])
        self.assertEqual(m['MAE'],3)
        self.assertEqual(m['RMSE'],math.sqrt(10))
        self.assertEqual(m['WAPE'],20)
        self.assertEqual(m['Bias'],-1)
        self.assertEqual(m['direction_accuracy'],50)
        self.assertIsNone(benchmark.metrics([0],[1])['WAPE'])
        with self.assertRaises(ValueError): benchmark.metrics([1],[1,2])

    def test_flat_technical_indicators(self):
        f = technical.indicators([100]*30)
        self.assertEqual(f['rsi14_simple'],50)
        for name in technical.STRATEGIES: self.assertEqual(technical.predict([100]*30,4,name), [100]*4)

    def test_walk_forward_common_cells(self):
        cal=calendar()
        observations=[obs(str(d), 100+(i%11)) for i,d in enumerate(date_range(date(2026,1,1),date(2026,10,31)))]
        r=benchmark.walk_forward(observations,'P2',cal,'2026-11-01T23:59:00+09:00',weeks=4,models=wma3.STRATEGIES)
        self.assertEqual(len(r['origins']),4)
        self.assertEqual({r['models'][m]['overall']['n'] for m in wma3.STRATEGIES},{28})
        self.assertTrue(all(x['as_of'] < x['target'] for x in r['records']))
        self.assertIn(r['recommended'],wma3.STRATEGIES)
        self.assertEqual(r['models']['naive']['test']['n'],14)

    def test_optional_models_do_not_fake_fallback(self):
        for model in ('chronos2','timesfm'):
            opts = {'chronos_checkpoint': '/invalid/path'} if model == 'chronos2' else {'timesfm_checkpoint': '/invalid/path'}
            c=benchmark.predict_candidate(model,[obs('2026-10-29',100),obs('2026-10-30',101),obs('2026-10-31',102)],
                                           'P2','2026-10-31T23:59:00+09:00',date(2026,11,1),date(2026,11,2),calendar(), **opts)
            self.assertFalse(c['selectable']); self.assertNotIn('forecast',c)


class MarketTests(unittest.TestCase):
    def test_yfinance_repair_fills_missing_close_without_overwriting_valid_history(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from prove.market_fetcher import fetch_yfinance_quotes
        from settings.time import parse_as_of
        class Frame:
            empty=False
            def __init__(self,repaired):self.repaired=repaired
            def iterrows(self):return iter([(datetime(2026,11,4),{'Close':218000}),
                (datetime(2026,11,5),{'Close':201500 if self.repaired else float('nan'),'Repaired?':self.repaired})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kw:Frame(kw.get('repair',False))))
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=OSError('offline chart')):
            result=fetch_yfinance_quotes('P1',parse_as_of('2026-11-06T02:00:00+09:00'),calendar=calendar())
        self.assertEqual([r['value'] for r in result['confirmed']],[218000,201500])
        self.assertTrue(result['confirmed'][-1]['provider_repaired'])
        self.assertEqual(result['repaired_quotes'][0]['date'],'2026-11-05')

    def test_stock_today_close_is_used_after_close_but_not_while_market_is_open(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from prove.market_fetcher import fetch_yfinance_quotes,merge_market_observations
        from settings.time import parse_as_of
        class Frame:
            empty=False
            def iterrows(self):return iter([(datetime(2026,11,5),{'Close':201500}),
                                            (datetime(2026,11,6),{'Close':200000})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kw:Frame()))
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=OSError('offline chart')):
            early=fetch_yfinance_quotes('P1',parse_as_of('2026-11-06T14:00:00+09:00'),calendar=calendar())
            late=fetch_yfinance_quotes('P1',parse_as_of('2026-11-06T16:00:00+09:00'),calendar=calendar())
        self.assertEqual(early['confirmed'][-1]['date'],'2026-11-05')
        self.assertEqual(late['confirmed'][-1]['date'],'2026-11-06')
        merged,_=merge_market_observations([],late['confirmed'],'P1',calendar(),parse_as_of('2026-11-06T16:00:00+09:00'))
        self.assertEqual(merged[-1]['date'],'2026-11-06')

    def test_confirmed_api_overrides_reference_csv_and_preserves_discrepancy_notice(self):
        from prove.market_fetcher import merge_market_observations
        from settings.time import parse_as_of
        ref=dict(date='2026-11-04',value=222250,source='reference CSV')
        api=dict(date='2026-11-04',value=200000,source='yfinance:005930.KS',available_at='2026-11-05T00:00:00+09:00')
        merged,audit=merge_market_observations([ref],[api],'P1',calendar(),parse_as_of('2026-11-06T01:00:00+09:00'))
        self.assertEqual(merged[0],api)
        self.assertEqual(audit['matched_count'],1)
        self.assertEqual(len(audit['discrepancies']),1)
        self.assertEqual(ref['value'],222250)

    def test_btc_live_quote_is_separate_from_unfinished_utc_daily_bar(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime
        from settings.time import parse_as_of
        from prove.market_fetcher import fetch_yfinance_quotes
        class Frame:
            empty=False
            def iterrows(self):
                return iter([(datetime(2026,11,4),{'Close':80405}),
                             (datetime(2026,11,5),{'Close':76666})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kwargs:Frame()))
        stamp=int(parse_as_of('2026-11-06T01:00:00+09:00').timestamp())
        payload={'chart':{'result':[{'meta':{'regularMarketPrice':76700,'regularMarketTime':stamp,'currency':'USD'},
                                    'timestamp':[],'indicators':{'quote':[{'close':[]}]}}]}}
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=lambda *a,**kw:io.BytesIO(json.dumps(payload).encode())) as api:
            early=fetch_yfinance_quotes('P2',parse_as_of('2026-11-06T02:00:00+09:00'))
            late=fetch_yfinance_quotes('P2',parse_as_of('2026-11-06T09:00:00+09:00'))
            past=fetch_yfinance_quotes('P2',parse_as_of('2026-11-05T23:00:00+09:00'))
        self.assertEqual(api.call_count,3)  # Metadata is fetched even with valid yfinance history.
        self.assertEqual([r['date'] for r in early['confirmed']],['2026-11-04'])
        self.assertEqual(early['today_live']['price'],76700)
        self.assertFalse(early['today_live']['close_confirmed'])
        self.assertEqual(late['confirmed'][-1]['available_at'],'2026-11-06T09:00:00+09:00')
        self.assertIsNone(past['latest_quote']);self.assertIsNone(past['today_live'])
        class ReceivedTime(datetime):
            @classmethod
            def now(cls,tz=None):return parse_as_of('2026-11-06T01:00:01+09:00')
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=lambda *a,**kw:io.BytesIO(json.dumps(payload).encode())),patch('prove.market_fetcher.datetime',ReceivedTime):
            monitoring=fetch_yfinance_quotes('P2',parse_as_of('2026-11-06T00:59:59+09:00'),allow_current_quote=True)
        self.assertTrue(monitoring['latest_quote']['after_as_of'])
        self.assertEqual(monitoring['latest_quote']['price'],76700)
        self.assertNotIn('2026-11-05',[r['date'] for r in monitoring['confirmed']])
        from prove.market_fetcher import merge_market_observations
        merged,_=merge_market_observations([],late['confirmed'],'P2',calendar(),parse_as_of('2026-11-06T02:00:00+09:00'))
        self.assertNotIn('2026-11-05',[r['date'] for r in merged])

    def test_saturday_stock_keeps_friday_close_and_bitcoin_keeps_live_updates(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime
        from settings.time import parse_as_of
        from prove.market_fetcher import fetch_yfinance_quotes
        class Frame:
            empty=False
            def iterrows(self):return iter([(datetime(2026,11,6),{'Close':200000})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kwargs:Frame()))
        def response(request,**kwargs):
            stock='005930.KS' in request.full_url
            when='2026-11-06T15:30:00+09:00' if stock else '2026-11-07T11:00:00+09:00'
            payload={'chart':{'result':[{'meta':{'regularMarketPrice':200000 if stock else 80000,
                'regularMarketTime':int(parse_as_of(when).timestamp()),'currency':'KRW' if stock else 'USD'},
                'timestamp':[],'indicators':{'quote':[{'close':[]}]}}]}}
            return io.BytesIO(json.dumps(payload).encode())
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=response):
            p1=fetch_yfinance_quotes('P1',parse_as_of('2026-11-07T12:00:00+09:00'),calendar=calendar())
            p2=fetch_yfinance_quotes('P2',parse_as_of('2026-11-07T12:00:00+09:00'))
        self.assertEqual(p1['confirmed'][-1]['date'],'2026-11-06')
        self.assertEqual(p1['latest_quote']['date'],'2026-11-06')
        self.assertIsNone(p1['today_live'])
        self.assertEqual(p2['today_live']['date'],'2026-11-07')
        self.assertEqual(p2['today_live']['price'],80000)

    def test_stock_recent_trade_is_displayed_without_fabricating_missing_close(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime
        from settings.time import parse_as_of
        from prove.market_fetcher import fetch_yfinance_quotes
        class Frame:
            empty=False
            def iterrows(self):return iter([(datetime(2026,11,4),{'Close':218000}),(datetime(2026,11,5),{'Close':float('nan')})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kwargs:Frame()))
        payload={'chart':{'result':[{'meta':{'regularMarketPrice':201500,'regularMarketTime':int(parse_as_of('2026-11-05T15:30:29+09:00').timestamp()),'currency':'KRW'},
                                    'timestamp':[],'indicators':{'quote':[{'close':[]}]}}]}}
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(payload).encode())):
            result=fetch_yfinance_quotes('P1',parse_as_of('2026-11-06T02:00:00+09:00'),calendar=calendar())
        self.assertEqual(result['latest_quote']['price'],201500)
        self.assertEqual([r['date'] for r in result['confirmed']],['2026-11-04'])
        self.assertIsNone(result['today_live'])

    def test_api_nan_close_does_not_poison_other_valid_observations(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime
        from prove.market_fetcher import fetch_yfinance_quotes
        from settings.time import parse_as_of
        class Frame:
            empty=False
            def iterrows(self):
                return iter([(datetime(2026,11,4),{'Close':218000}),
                             (datetime(2026,11,5),{'Close':float('nan')})])
        provider=SimpleNamespace(Ticker=lambda symbol:SimpleNamespace(history=lambda **kwargs:Frame()))
        with patch.dict('sys.modules',{'yfinance':provider}),patch('urllib.request.urlopen',side_effect=OSError('offline test')):
            result=fetch_yfinance_quotes('P1',parse_as_of('2026-11-06T00:18:52+09:00'),calendar=calendar())
        self.assertTrue(result['success'])
        self.assertEqual([(r['date'],r['value']) for r in result['confirmed']],[('2026-11-04',218000)])
        self.assertEqual(result['rejected_quotes'],[dict(date='2026-11-05',reason='non_finite_or_non_positive_close')])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_yesterday_and_same_day_confirmed_are_usable(self):
        data={'metadata':{'P1':{'source':'KRX supplied','role':'game'},'P2':{'source':'supplied','role':'game','game_date_mapping':'confirmed UTC date'}},
              'observations':[dict(obs('2026-11-04',70000),product='P1'),
                              dict(obs('2026-11-03',70000),product='P2',available_at='2026-11-04T09:01:00+09:00',bar_end='2026-11-04T09:00:00+09:00')]}
        path=self.root/'market.json'; path.write_text(json.dumps(data))
        available,_=load_market(path,'2026-11-04T18:00:00+09:00',calendar())
        self.assertEqual([len(available[p]) for p in ('P1','P2')],[1,1])
        self.assertTrue(available['P2'][0]['forecast_usable'])
        early,_=load_market(path,'2026-11-04T08:59:00+09:00',calendar())
        self.assertEqual(early,{'P1':[],'P2':[]})

    def test_duplicate_all_removed_and_release_before_close(self):
        row=dict(obs('2026-11-03',70000),product='P1')
        data={'metadata':{},'observations':[row,row,dict(row,date='2026-11-04',available_at='2026-11-04T12:00:00+09:00')]}
        path=self.root/'market.json';path.write_text(json.dumps(data))
        values,audit=load_market(path,'2026-11-04T18:00:00+09:00',calendar())
        self.assertEqual(values['P1'],[]);self.assertTrue(audit['fatal_duplicates'])

    def test_p2_integer_part_uses_decimal_not_float_rounding(self):
        data={'metadata':{'P2':{'source':'test','game_date_mapping':'UTC test'}},'observations':[
            {'product':'P2','date':'2026-11-03','value':'123.999999999999999999',
             'bar_end':'2026-11-04T09:00:00+09:00','available_at':'2026-11-04T09:01:00+09:00','close_confirmed':True}]}
        path=self.root/'market.json';path.write_text(json.dumps(data))
        values,_=load_market(path,'2026-11-04T18:00:00+09:00',calendar())
        self.assertEqual(values['P2'][0]['value'],123)

    def test_missing_status_vs_explicit_zero(self):
        p=self.root/'state.json';p.write_text('')
        with self.assertRaises(ValueError):load_state(p)
        p.write_text(json.dumps(state()));self.assertEqual(load_state(p)['inventory']['P1'],0)
        bad=state();del bad['inventory']['P1'];p.write_text(json.dumps(bad))
        with self.assertRaises(ValueError):load_state(p)

    def test_special_close_and_calendar_known_at(self):
        schedule={'start':'2026-11-01','end':'2026-11-30','source':'test','known_at':'2026-10-01T00:00:00+09:00',
                  'sessions':{'2026-11-19':'2026-11-19T16:30:00+09:00'}}
        c=MarketCalendar(date(2026,11,1),date(2026,11,30),schedule=schedule,as_of='2026-11-01T00:00:00+09:00')
        self.assertEqual(c.close('2026-11-19').hour,16)
        with self.assertRaises(ValueError):MarketCalendar(date(2026,11,1),date(2026,11,30),schedule=schedule,as_of='2026-09-01T00:00:00+09:00')

    def test_xkrx_leading_holiday_inside_requested_coverage(self):
        c=MarketCalendar(date(2018,5,5),date(2026,11,30))
        if c.exchange is None:self.skipTest('exchange_calendars optional dependency unavailable')
        self.assertFalse(c.is_session(date(2018,5,7)))
        self.assertTrue(c.is_session(date(2018,5,8)))
        self.assertFalse(c.is_session(date(2025,6,3)))


class ProductionTests(unittest.TestCase):
    def test_hand_flow_shop(self):
        table={1:[2,3],2:[4,1]}
        self.assertEqual(makespan(table,[1,2],details=True),{'makespan':7,'completion':[[2,5],[6,7]]})
        self.assertEqual(makespan(table,[]),0)
        with self.assertRaises(ValueError):makespan(table,[1,1])

    def test_accelerated_insertion_matches_exhaustive(self):
        rng=random.Random(91)
        for n in range(1,9):
            table={j:[rng.randrange(1,20) for _ in range(4)] for j in range(1,n+2)}
            order=list(range(1,n+1));rng.shuffle(order)
            self.assertEqual(insertion_costs(table,order,n+1),[makespan(table,order[:k]+[n+1]+order[k:]) for k in range(n+1)])

    def test_neh_matches_slow_definition(self):
        table={1:[3,1,5],2:[1,4,2],3:[4,2,1],4:[2,5,3]}
        seq=[]
        for j in sorted(table,key=lambda j:(-sum(table[j]),j)):
            choices=[seq[:k]+[j]+seq[k:] for k in range(len(seq)+1)]
            seq=min(enumerate(choices),key=lambda pair:(makespan(table,pair[1]),pair[0]))[1]
        self.assertEqual(neh.sequence(table),seq)

    def test_search_nonworsening_and_seeded(self):
        rng=random.Random(7);table={j:[rng.randrange(1,99) for _ in range(5)] for j in range(1,15)}
        initial=neh.sequence(table)
        for r in (local_search.improve(table,initial),metaheuristics.anneal(table,initial)):
            self.assertEqual(sorted(r['sequence']),sorted(initial))
            self.assertLessEqual(r['makespan'],makespan(table,initial))
        self.assertEqual(metaheuristics.anneal(table,initial),metaheuristics.anneal(table,initial))

    def test_supplied_tables_real_examples(self):
        tables,_=load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        self.assertEqual(makespan(tables['P1']['mon'],[1,2,3,4,5]),1649)
        order=spt.sequence(tables['P1']['mon'],range(1,6),machine=0)
        self.assertEqual(order,[3,5,4,2,1]);self.assertEqual(makespan(tables['P1']['mon'],order),1474)
        self.assertEqual(makespan(tables['P2']['mon'],[1,2,3,4,5]),2171)

    def test_labor_pdf_cases(self):
        r=rules()
        for c,expected in [(6680,6600000),(8850,10600000),(9466,11800000),(9363,11600000)]:
            self.assertEqual(production_cost('P1',c,r)['labor'],expected)
        self.assertEqual(production_cost('P1',0,r,active=False),{'setup':0,'labor':0})


class InventoryTests(unittest.TestCase):
    def test_bom_no_double_1000(self):
        r=rules();s=state(M1=1000,M2=6000,M3=1000)
        prod=[{'product':'P1','date':s['date'],'jobs':1},{'product':'P2','date':s['date'],'jobs':2}]
        req=mrp.requirements(prod,s,[date(2026,11,2)],r)
        self.assertEqual({m:req['gross'][m][s['date']] for m in MATERIALS},{'M1':1000,'M2':6000,'M3':2000})
        self.assertEqual(req['net']['M3'][s['date']],1000)

    def test_committed_receipt_netting(self):
        s=state();s['orders']=[{'material':'M1','arrival':'2026-11-02','quantity':1000}]
        r=rules();prod=[{'product':'P1','date':'2026-11-02','jobs':1}]
        req=mrp.requirements(prod,s,[date(2026,11,2)],r)
        self.assertEqual(req['net']['M1']['2026-11-02'],0)
        r['receipt_before_production']=False
        self.assertEqual(mrp.requirements(prod,s,[date(2026,11,2)],r)['net']['M1']['2026-11-02'],1000)

    def test_ww_matches_exhaustive_partitions(self):
        net={'2026-11-02':10,'2026-11-03':20,'2026-11-05':10}
        lots=dynamic_lot.lots(net,15,1)
        days=list(net); needs=list(net.values())
        feasible=[]
        for mask in range(4):
            starts=[0]+[i for i in range(1,3) if mask&(1<<(i-1))]+[3]
            cost=0
            for a,b in zip(starts[:-1],starts[1:]):
                cost+=15+sum(needs[k]*(date.fromisoformat(days[k])-date.fromisoformat(days[a])).days for k in range(a,b))
            feasible.append(cost)
        inventory=0;cost=0
        for d in date_range(date(2026,11,2),date(2026,11,5)):
            arrivals=[l for l in lots if l['date']==str(d)]
            inventory+=sum(l['quantity'] for l in arrivals)-net.get(str(d),0)
            cost+=15*len(arrivals)+inventory
        self.assertEqual(cost,min(feasible))

    def test_eoq_units_and_safety_ratio(self):
        self.assertEqual(eoq_rop.parameters(100,100,2,3)['EOQ'],100)
        self.assertEqual(eoq_rop.parameters(100,100,2,3)['ROP'],300)
        self.assertEqual(safety_stock.compute(100,method='ratio',ratio=.05),5)
        with self.assertRaises(ValueError):safety_stock.compute(100,method='normal',errors=[1,2])

    def test_no_retroactive_order_urgent_feasible(self):
        receipts={m:[] for m in MATERIALS};receipts['M2']=[{'date':'2026-11-05','quantity':2000}]
        normal=normal_emergency.plan(receipts,state(),rules(),allow_urgent=False)
        mixed=normal_emergency.plan(receipts,state(),rules())
        self.assertEqual(normal['status'],'infeasible')
        self.assertEqual(mixed['orders'][0]['mode'],'urgent')
        self.assertEqual(mixed['orders'][0]['date'],'2026-11-03')

    def test_milp_available_or_explicit_unavailable(self):
        net={m:{} for m in MATERIALS};net['M2']={'2026-11-05':100}
        r=ordering_optimization.optimize(net,state(),rules(),'2026-11-05')
        if r['status']=='unavailable':self.assertFalse(r['optimal'])
        else:
            self.assertEqual(r['status'],'feasible');self.assertTrue(r['optimal'])
            self.assertEqual(sum(o['quantity'] for o in r['orders']),100)
            self.assertTrue(all(o['mode']=='urgent' for o in r['orders']))


class SimulationTests(unittest.TestCase):
    def test_large_profit_discrepancy_is_not_hidden_by_relative_tolerance(self):
        s=state(P1=10000000)
        sim=simulate(s,{'P1':{s['date']:10000000},'P2':{s['date']:0}},[],[],rules(),calendar())
        self.assertTrue(prove_simulator.verify(sim)['passed'])
        sim['totals']['profit']+=1
        result=prove_simulator.verify(sim)
        self.assertFalse(result['passed'])
        self.assertIn('total_profit',[e['code'] for e in result['errors']])

    def test_ledger_subtotals_checked_independently_of_profit(self):
        s=state();sim=simulate(s,{'P1':{s['date']:0},'P2':{s['date']:0}},[],[],rules(),calendar())
        for key in ('purchase','total_cost','closing_balance'):
            corrupted=deepcopy(sim);corrupted['totals'][key]+=12345
            with self.subTest(field=key):self.assertFalse(prove_simulator.verify(corrupted)['passed'])

    def test_rule_resolution_requires_text_evidence(self):
        path=ROOT/"userinput/professor's files/IOG_program_setting.txt"
        for value in (False,True,None,0,[],{}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                load_rules(path,{'resolution_evidence':{'p2_setup':value}})
        self.assertIn('p2_setup',load_rules(path,{'resolution_evidence':{'p2_setup':'  '}})['unresolved'])
        self.assertNotIn('p2_setup',load_rules(path,{'resolution_evidence':{'p2_setup':'synthetic test evidence'}})['unresolved'])

    def test_unknown_product_is_not_silently_ignored(self):
        s=state();prod=[{'date':s['date'],'product':'P3','jobs':1,'sequence':[1],'makespan':100}]
        sim=simulate(s,{'P1':{s['date']:0},'P2':{s['date']:0}},prod,[],rules(),calendar())
        self.assertEqual(sim['status'],'infeasible')
        self.assertIn('invalid_product',[x['code'] for x in sim['issues']])

    def test_new_order_outside_horizon_rejected(self):
        s=state();order={'date':'2026-11-04','arrival':'2026-11-07','material':'M1','mode':'normal','quantity':100}
        sim=simulate(s,{'P1':{s['date']:0},'P2':{s['date']:0}},[],[order],rules(),calendar())
        self.assertEqual(sim['status'],'infeasible')
        self.assertIn('invalid_order',[x['code'] for x in sim['issues']])

    def test_receipts_bom_sales_and_cost_identity(self):
        s=state(M2=2000)
        s['orders']=[{'id':'old','material':'M1','mode':'normal','quantity':1000,'date':'2026-10-30','arrival':'2026-11-02','paid':True}]
        prod=[{'date':s['date'],'product':'P1','jobs':1,'sequence':[1],'makespan':100}]
        demand={'P1':{s['date']:800},'P2':{s['date']:0}}
        before=deepcopy(s)
        sim=simulate(s,demand,prod,[],rules(),calendar())
        self.assertEqual(s,before)
        self.assertEqual(sim['closing_inventory'],{'P1':200,'P2':0,'M1':0,'M2':0,'M3':0})
        self.assertEqual(sim['totals']['purchase'],0)
        self.assertEqual(sim['totals']['revenue'],200000)
        self.assertEqual(sim['totals']['profit'],200000-5000000-100000-6000)
        self.assertTrue(prove_simulator.verify(sim)['passed'])

    def test_material_shortage_not_negative_or_fabricated(self):
        s=state();prod=[{'date':s['date'],'product':'P1','jobs':1,'sequence':[1],'makespan':100}]
        sim=simulate(s,{'P1':{s['date']:1000},'P2':{s['date']:0}},prod,[],rules(),calendar())
        self.assertEqual(sim['status'],'infeasible');self.assertEqual(sim['daily'][0]['production']['P1'],0)
        self.assertEqual(sim['daily'][0]['lost_sales']['P1'],1000)
        self.assertTrue(all(v>=0 for v in sim['closing_inventory'].values()))

    def test_empty_ledger_does_not_validate_actual_profit(self):
        s=state();sim=simulate(s,{'P1':{s['date']:0},'P2':{s['date']:0}},[],[],rules(),calendar())
        self.assertFalse(prove_simulator.verify(sim,[])['actual_profit_validated'])
        self.assertTrue(prove_simulator.verify(sim,sim['ledger'])['actual_profit_validated'])

    def test_intraday_capacity_checked_before_sales(self):
        r=rules();r['max_stock']=900
        s=state(M1=1000,M2=2000)
        prod=[{'date':s['date'],'product':'P1','jobs':1,'sequence':[1],'makespan':100}]
        sim=simulate(s,{'P1':{s['date']:1000},'P2':{s['date']:0}},prod,[],r,calendar())
        self.assertIn('production_max_stock_exceeded',[x['code'] for x in sim['issues']])

    def test_missing_demand_is_not_zero(self):
        sim=simulate(state(),{'P1':{},'P2':{'2026-11-02':0}},[],[],rules(),calendar())
        self.assertEqual(sim['status'],'infeasible')
        self.assertIn('missing_or_invalid_demand',[x['code'] for x in sim['issues']])

    def test_invalid_lead_is_rejected(self):
        order={'date':'2026-11-02','arrival':'2026-11-03','material':'M1','mode':'normal','quantity':100}
        sim=simulate(state(),{'P1':{'2026-11-02':0},'P2':{'2026-11-02':0}},[],[order],rules(),calendar())
        self.assertIn('invalid_order',[x['code'] for x in sim['issues']])

    def test_discount_price_and_quantity_separate(self):
        self.assertEqual(response(100,.1,1),110)
        s=state(P1=1000)
        sim=simulate(s,{'P1':{s['date']:110},'P2':{s['date']:0}},[],[],rules(),calendar(),discounts={'P1':{s['date']:.1}})
        self.assertEqual(sim['totals']['revenue'],24750)

    def test_discount_replan_actually_calls_callback(self):
        r=rules();r['discount_rates']=[0,.1];r['discount_elasticities']=[1]
        s=state(P1=1000,P2=1000);d={'P1':{s['date']:100},'P2':{s['date']:100}}
        called=[]
        def replan(changed):called.append(changed);return {'production':[],'orders':[]}
        rows=discount_optimization.compare(s,d,[],[],r,calendar(),None,replan=replan)
        self.assertEqual(len(called),3)
        self.assertEqual(next(x for x in rows if x['id']=='none')['metrics']['profit_delta_vs_no_discount'],0)
        self.assertTrue(any(x.get('replanned') for x in rows))

    def test_endgame_no_receipt_after_end_and_no_forced_zero(self):
        s=state(P1=1000);d={'P1':{'2026-11-02':100,'2026-11-03':100},'P2':{'2026-11-02':0,'2026-11-03':0}}
        order={'id':'new','date':'2026-11-02','arrival':'2026-11-05','material':'M1','mode':'normal','quantity':100}
        rows=endgame_optimization.compare(s,d,[],[order],rules(),calendar(),None,date(2026,11,3))
        keep=rows[0]
        self.assertEqual(keep['simulation']['closing_inventory']['M1'],0)
        self.assertEqual(keep['simulation']['closing_inventory']['P1'],800)
        self.assertEqual(len(keep['simulation']['outstanding_orders']),1)

    def test_failed_endgame_replan_preserves_other_candidates(self):
        s=state(P1=1000);d={'P1':{s['date']:100},'P2':{s['date']:0}}
        def fail(_):raise ValueError('unreachable')
        rows=endgame_optimization.compare(s,d,[],[],rules(),calendar(),None,date(2026,11,2),replan=fail)
        self.assertEqual(rows[-1]['status'],'failed')
        self.assertTrue(rows[0]['selectable'])

    def test_stress_is_reproducible_not_probability_claim(self):
        s=state(P1=1000,P2=1000);d={'P1':{s['date']:100},'P2':{s['date']:100}}
        a=prove_robustness.assess(s,d,[],[],rules(),calendar(),None)
        b=prove_robustness.assess(s,d,[],[],rules(),calendar(),None)
        self.assertEqual(a,b);self.assertEqual(len(a['scenarios']),10)


class DecisionsTests(unittest.TestCase):
    def test_upstream_change_invalidates_descendants_only(self):
        d=Decisions()
        choices=dict(zip(('demand.P1','demand.P2','production.P1','production.P2','inventory','ordering','discount','endgame'),
                         ('sma3','sma3','daily:neh','daily:neh','lfl.none','mixed','none','keep')))
        for stage in STAGES:d.change(stage,choices[stage])
        d.change('production.P1','weekly:neh')
        self.assertEqual(set(d.selected),{'demand.P1','demand.P2','inventory','ordering','production.P1'})
        self.assertEqual(set(d.history[-1]['invalidated']),{'production.P2','discount','endgame'})
        d.change('demand.P1','wma3.fixed')
        self.assertEqual(set(d.selected),{'demand.P1','demand.P2'})

    def test_recommendation_is_not_selection(self):
        d=Decisions()
        with contextlib.redirect_stdout(io.StringIO()):
            c=d.choose('demand.P1',[{'id':'sma3','status':'available','selectable':True}], 'sma3')
        self.assertEqual(c['id'],'sma3');self.assertEqual(d.selected,{})
        self.assertEqual(d.preview['demand.P1']['selection'],'comparison_preview')

    def test_invalid_strategy_not_substituted(self):
        d=Decisions();d.change('demand.P1','invented')
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):
            d.choose('demand.P1',[{'id':'naive','status':'available','selectable':True}], 'naive')

    def test_recalculation_reuses_unaffected_stages(self):
        from unittest.mock import patch
        ctx=build_context(as_of='2026-11-04T18:00:00+09:00',endgame_date=date(2026,11,7))
        cal=calendar();s,observations=demo_inputs(ctx,cal)
        tables,_=load_tables(ROOT/"userinput/professor's files/ProcessingTimeTable_P1_P2.zip")
        d=Decisions();cache={}
        choices={'demand.P1':'sma3','demand.P2':'sma3','production.P1':'daily:neh','production.P2':'daily:neh',
                 'inventory':'lfl.none','ordering':'supply_replan','discount':'none','endgame':'keep'}
        for stage in STAGES:d.change(stage,choices[stage])
        with patch('prove.benchmark.DEMAND_IDS',('naive','sma3','wma3.recursive')),contextlib.redirect_stdout(io.StringIO()):
            first=pipeline(observations,s,rules(),ctx,cal,tables,.05,d,cache=cache)
            d.change('demand.P1','wma3.recursive')
            second=pipeline(observations,s,rules(),ctx,cal,tables,.05,d,cache=cache)
        self.assertTrue(second['recalculation']['demand.P1']['reused'])
        self.assertTrue(second['recalculation']['demand.P2']['reused'])
        self.assertFalse(second['recalculation']['production.P2']['reused'])
        self.assertFalse(second['recalculation']['production.P1']['reused'])
        self.assertFalse(second['recalculation']['inventory']['reused'])


class CliTests(unittest.TestCase):
    def test_demo_pipeline_and_resume_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'end').write_text('2026-11-10')
            args=[sys.executable,'-B',str(ROOT/'IOG.py'),'--mode','run','--demo','--as-of','2026-11-04T18:00:00+09:00',
                  '--endgame-file',str(root/'end'),'--backtest-weeks','2','--model-timeout','.05','--output-root',str(root/'outputs')]
            first=subprocess.run(args+['--demo-select'],text=True,capture_output=True,timeout=120)
            self.assertEqual(first.returncode,0,first.stderr)
            path=next((root/'outputs').glob('*/result.json'));r=json.loads(path.read_text())
            self.assertTrue(r['all_stages_selected']);self.assertFalse(r['live_ready']);self.assertTrue(r['prove']['passed'])
            self.assertFalse((path.parent/'manual_instructions.csv').exists())
            changed=subprocess.run(args+['--resume',str(path),'--select','demand.P1=sma3'],text=True,capture_output=True,timeout=120)
            self.assertEqual(changed.returncode,0,changed.stderr)
            path2=next(p for p in (root/'outputs').glob('*/result.json') if p!=path)
            rr=json.loads(path2.read_text())
            self.assertEqual(set(rr['decisions']['selected']),{'demand.P1','demand.P2'})
            self.assertEqual(rr['status'],'comparison_only')
            self.assertNotEqual(r['selected_base_demand']['P1'],rr['selected_base_demand']['P1'])

    def test_missing_live_inputs_produces_insufficient_data(self):
        try:
            import urllib.request
            urllib.request.urlopen("https://query1.finance.yahoo.com", timeout=2)
        except Exception:
            self.skipTest("오프라인/샌드박스 환경에서는 라이브 네트워크 테스트를 건너뜁니다.")
        with tempfile.TemporaryDirectory() as tmp:
            run=subprocess.run([sys.executable,'-B',str(ROOT/'IOG.py'),'--mode','run','--as-of','2026-11-06T18:00:00+09:00',
                               '--status-file',str(Path(tmp)/'missing-status.txt'),
                               '--output-root',tmp,'--backtest-weeks','2','--model-timeout','.05'],text=True,capture_output=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            r=json.loads(next(Path(tmp).glob('*/result.json')).read_text())
            self.assertIsNone(r['state']);self.assertFalse(r['live_ready']);self.assertIsNone(r['final'])
            self.assertEqual(len(r['comparisons']['demand.P1']),9)


if __name__=='__main__':unittest.main()
