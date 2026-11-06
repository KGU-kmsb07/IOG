"""Beta point-in-time covariates. External observations remain research-only."""
from bisect import bisect_right
from datetime import datetime, timedelta
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from settings.time import KST, parse_as_of, parse_date


def fetch_sources(path, start='2020-01-01', end='2026-11-04'):
    """Explicit public GETs; cache successes and failures without inventing missing data."""
    sources = {}
    def get(url):
        with urlopen(Request(url, headers={'User-Agent':'IOG-beta-research/2.0'}), timeout=20) as response:
            return response.read()
    for series, delay in [('DEXKOUS',12), ('NASDAQCOM',2)]:
        url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?'+urlencode({'id':series,'cosd':start,'coed':end})
        try:
            raw = get(url)
            observations, missing = [], 0
            for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
                day = row.get('observation_date', row.get('DATE'))
                if row[series] in ('','.'): missing += 1; continue
                stamp = datetime.combine(parse_date(day)+timedelta(days=delay), datetime.min.time(), tzinfo=KST).replace(hour=12)
                observations.append({'date':day,'value':float(row[series]),'available_at':stamp.isoformat()})
            sources[series] = {'status':'downloaded','endpoint':url,'observations':observations,
                'raw_sha256':hashlib.sha256(raw).hexdigest(),'missing_rows':missing,
                'availability_basis':f'observation_date + {delay} calendar days at 12:00 KST; conservative research lag, not vintage proof',
                'vintage_verified':False,'license':'Federal Reserve public domain/citation' if series=='DEXKOUS' else 'Nasdaq copyrighted; local research, redistribution not approved'}
        except Exception as exc: sources[series] = {'status':'unavailable','endpoint':url,'error':str(exc),'observations':[]}
    url = 'https://fapi.binance.com/fapi/v1/fundingRate'
    try:
        current = int(parse_as_of(start+'T00:00:00+00:00').timestamp()*1000)
        stop = int(parse_as_of(end+'T23:59:59+00:00').timestamp()*1000)
        observations = []
        while current <= stop:
            batch = json.loads(get(url+'?'+urlencode({'symbol':'BTCUSDT','startTime':current,'endTime':stop,'limit':1000})))
            if not isinstance(batch,list): raise ValueError('funding API did not return rows')
            if not batch: break
            for row in batch:
                stamp = datetime.fromtimestamp(row['fundingTime']/1000,KST)
                observations.append({'date':str(stamp.date()),'value':float(row['fundingRate']),
                                     'available_at':(stamp+timedelta(minutes=5)).isoformat()})
            next_time = int(batch[-1]['fundingTime'])+1
            if next_time <= current: raise ValueError('funding pagination did not advance')
            current = next_time
        sources['funding'] = {'status':'downloaded','endpoint':url,'observations':observations,
            'availability_basis':'fundingTime + 5 minutes research lag','vintage_verified':False,
            'license':'Binance API terms; quota not measured, historical missingness not certified'}
    except Exception as exc: sources['funding'] = {'status':'unavailable','endpoint':url,'error':str(exc),'observations':[]}
    try:
        from prove.prove_validator import fetch_coinbase
        data = fetch_coinbase(start,end)
        sources['btc_volume'] = {'status':'downloaded','endpoint':'https://api.exchange.coinbase.com/products/BTC-USD/candles',
            'observations':[{'date':r['date'],'value':r['volume'],'available_at':r['available_at']} for r in data['observations']],
            'availability_basis':'UTC daily bucket end + 5 minutes research lag','vintage_verified':False,
            'license':'Coinbase public API terms; exchange-specific volume, not game demand'}
    except Exception as exc: sources['btc_volume'] = {'status':'unavailable','error':str(exc),'observations':[]}
    result = {'role':'research_covariates','sources':sources,'start':start,'end':end}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return result


class Covariates:
    def __init__(self, data):
        self.data = data
        self.rows, self.times = {}, {}
        for name, source in data.get('sources',{}).items():
            rows = sorted(source['observations'],key=lambda r:parse_as_of(r['available_at']))
            if any(not math.isfinite(r['value']) for r in rows): raise ValueError('nonfinite external observation')
            self.rows[name] = rows
            self.times[name] = [parse_as_of(r['available_at']) for r in rows]

    def value(self, name, cutoff):
        cutoff = parse_as_of(cutoff)
        count = bisect_right(self.times.get(name,[]),cutoff)
        if not count: raise ValueError(f'{name}: no observation available as of {cutoff}')
        rows = self.rows[name][:count]
        if (cutoff-parse_as_of(rows[-1]['available_at'])).days > 30: raise ValueError(f'{name}: stale observation')
        if name == 'funding': return rows[-1]['value']*10000  # basis points
        if name == 'btc_volume': return math.log1p(rows[-1]['value'])
        # Return over five releases; level scaling is avoided across different units.
        if len(rows)<6 or rows[-6]['value']<=0 or rows[-1]['value']<=0: raise ValueError(f'{name}: insufficient return window')
        return math.log(rows[-1]['value']/rows[-6]['value'])*100

    def audit_lookup(self, name, cutoff):
        """Trace the configured lag gate; it cannot certify a historical publication vintage."""
        cutoff = parse_as_of(cutoff)
        value = self.value(name, cutoff)
        count = bisect_right(self.times.get(name, []), cutoff)
        width = 1 if name in ('funding', 'btc_volume') else 6
        used = self.rows[name][count-width:count]
        source = self.data['sources'][name]
        return {'source': name, 'cutoff': cutoff.isoformat(), 'feature_value': value,
                'used_observations': [dict(row) for row in used],
                'configured_time_gate_passed': all(parse_as_of(r['available_at']) <= cutoff for r in used),
                'availability_basis': source.get('availability_basis', 'not_recorded'),
                'publication_time_verified': source.get('publication_time_verified') is True,
                'vintage_verified': source.get('vintage_verified') is True,
                'strict_point_in_time_verified': source.get('publication_time_verified') is True and source.get('vintage_verified') is True}


def build(training, future_dates, as_of, groups, source=None, *, lag_external=False):
    """Historical rows use their own availability cutoff; unknown future covariates persist."""
    source = source or Covariates({'sources':{}})
    past, future = {}, {}
    history_dates = [parse_date(r['date']) for r in training]
    cutoffs = [min(parse_as_of(r['available_at']),parse_as_of(as_of)) for r in training]
    if lag_external: cutoffs = [cutoffs[max(0,i-1)] for i in range(len(cutoffs))]
    if 'calendar' in groups:
        for suffix, period, component in [('dow_sin',7,math.sin),('dow_cos',7,math.cos),('month_sin',12,math.sin),('month_cos',12,math.cos)]:
            fn = lambda d: component(2*math.pi*((d.weekday() if period==7 else d.month-1)/period))
            past[suffix] = [fn(d) for d in history_dates]
            future[suffix] = [fn(d) for d in future_dates]
    for group in groups:
        if group == 'calendar': continue
        names = {'fx':['DEXKOUS'],'nasdaq':['NASDAQCOM'],'funding':['funding'],'volume':['btc_volume']}[group]
        for name in names:
            past[name] = [source.value(name,c) for c in cutoffs]
            future[name] = [source.value(name,as_of)]*len(future_dates)
    return {'past':past,'future':future,'future_unknown_policy':'persistence_at_origin; no future realizations',
            'groups':list(groups),'as_of':parse_as_of(as_of).isoformat()}
