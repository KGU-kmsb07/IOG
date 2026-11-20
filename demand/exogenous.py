"""외생변수(Exogenous Variables) 실시간 수집, 네트워크 필수 검증 및 모멘텀 감사 모듈."""

from bisect import bisect_right
import csv
from datetime import date, datetime, timedelta
import hashlib
import io
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from settings.time import KST, parse_as_of, parse_date


def verify_network_connection(timeout: float = 3.0) -> dict:
    """실시간 데이터 수집 전 인터넷 연결 상태를 엄격히 확인한다 (오프라인 폴백 금지)."""
    import socket
    # 1차 초고속 DNS 소켓 핑 (0.05초 이내)
    for host, port in (('8.8.8.8', 53), ('1.1.1.1', 53)):
        try:
            sock = socket.create_connection((host, port), timeout=min(timeout, 1.2))
            sock.close()
            return {
                'connected': True,
                'verified_endpoint': f'{host}:{port}',
                'checked_at': datetime.now(KST).isoformat(),
            }
        except Exception:
            continue

    # 2차 HTTP 프로브
    probe_urls = (
        'https://query1.finance.yahoo.com/v8/finance/chart/BTC-USD?interval=1d&range=5d',
        'https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400',
        'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXKOUS',
    )
    last_error = None
    for url in probe_urls:
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (IOG-Whitebox/2.0)'})
            with urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    return {
                        'connected': True,
                        'verified_endpoint': url,
                        'checked_at': datetime.now(KST).isoformat(),
                    }
        except Exception as exc:
            last_error = f'{type(exc).__name__}: {exc}'
    raise ConnectionError(
        '[네트워크 오류] 인터넷 연결이 확인되지 않습니다. '
        '인터넷 연결이 필요합니다. 네트워크 연결을 확인한 후 다시 실행하세요. '
        f'(상세 원인: {last_error})'
    )


def _fetch_yahoo_series(symbol: str, delay_days: int = 1, timeout: float = 10.0) -> list[dict]:
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=10y'
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0 (IOG-Whitebox/2.0)'})
    with urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode('utf-8'))
    result = payload['chart']['result'][0]
    timestamps = result.get('timestamp', [])
    closes = result['indicators']['quote'][0].get('close', [])
    observations = []
    for ts, val in zip(timestamps, closes):
        if val is None or not math.isfinite(float(val)) or float(val) <= 0:
            continue
        day = datetime.fromtimestamp(ts, tz=KST).date()
        stamp = datetime.combine(day + timedelta(days=delay_days), datetime.min.time(), tzinfo=KST).replace(hour=9)
        observations.append({
            'date': day.isoformat(),
            'value': float(val),
            'available_at': stamp.isoformat(),
        })
    return observations


def fetch_sources(path, start='2020-01-01', end=None):
    """공식 외부 API에서 P1(환율·나스닥·반도체) 및 P2(펀딩비·VIX) 시계열을 수집한다."""
    if end is None:
        end = str(date.today())
    sources = {}

    def get(url):
        with urlopen(Request(url, headers={'User-Agent': 'IOG-beta-research/2.0'}), timeout=20) as response:
            return response.read()

    # 1. FRED 거시·변동성 지표: 환율(DEXKOUS), 나스닥(NASDAQCOM), VIX(VIXCLS)
    for series, delay in [('DEXKOUS', 12), ('NASDAQCOM', 2), ('VIXCLS', 2)]:
        url = 'https://fred.stlouisfed.org/graph/fredgraph.csv?' + urlencode({'id': series, 'cosd': start, 'coed': end})
        try:
            raw = get(url)
            observations, missing = [], 0
            for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
                day = row.get('observation_date', row.get('DATE'))
                if row[series] in ('', '.'):
                    missing += 1
                    continue
                stamp = datetime.combine(parse_date(day) + timedelta(days=delay), datetime.min.time(), tzinfo=KST).replace(hour=12)
                observations.append({'date': day, 'value': float(row[series]), 'available_at': stamp.isoformat()})
            sources[series] = {
                'status': 'downloaded',
                'endpoint': url,
                'observations': observations,
                'raw_sha256': hashlib.sha256(raw).hexdigest(),
                'missing_rows': missing,
                'availability_basis': f'observation_date + {delay} calendar days at 12:00 KST',
                'vintage_verified': False,
            }
        except Exception as exc:
            sources[series] = {'status': 'unavailable', 'endpoint': url, 'error': str(exc), 'observations': []}

    # 2. 필라델피아 반도체 지수(SOX) 및 Yahoo 환율/나스닥/VIX 실시간 수신
    for ticker, series, basis in [
        ('%5ESOX', 'SOX', 'US market close + 1 day 09:00 KST'),
        ('KRW=X', 'KRW=X', 'FX market close + 1 day 09:00 KST'),
        ('%5EIXIC', 'NASDAQCOM', 'US market close + 1 day 09:00 KST'),
        ('%5EVIX', 'VIXCLS', 'US market close + 1 day 09:00 KST'),
    ]:
        if series in sources and sources[series].get('status') == 'downloaded' and sources[series].get('observations'):
            continue
        try:
            obs = _fetch_yahoo_series(ticker, delay_days=1)
            if obs:
                sources[series] = {
                    'status': 'downloaded',
                    'endpoint': f'https://query1.finance.yahoo.com/v8/finance/chart/{ticker}',
                    'observations': obs,
                    'availability_basis': basis,
                    'vintage_verified': False,
                }
                if series == 'KRW=X':
                    sources['DEXKOUS'] = sources['KRW=X']
        except Exception as exc:
            if series not in sources:
                sources[series] = {'status': 'unavailable', 'error': str(exc), 'observations': []}

    # 3. 바이낸스 BTC 무기한 선물 펀딩비(Funding Rate)
    url = 'https://fapi.binance.com/fapi/v1/fundingRate'
    try:
        current = int(parse_as_of(start + 'T00:00:00+00:00').timestamp() * 1000)
        stop = int(parse_as_of(end + 'T23:59:59+00:00').timestamp() * 1000)
        observations = []
        while current <= stop:
            batch = json.loads(get(url + '?' + urlencode({'symbol': 'BTCUSDT', 'startTime': current, 'endTime': stop, 'limit': 1000})))
            if not isinstance(batch, list):
                raise ValueError('funding API did not return rows')
            if not batch:
                break
            for row in batch:
                stamp = datetime.fromtimestamp(row['fundingTime'] / 1000, KST)
                observations.append({
                    'date': str(stamp.date()),
                    'value': float(row['fundingRate']),
                    'available_at': (stamp + timedelta(minutes=5)).isoformat(),
                })
            next_time = int(batch[-1]['fundingTime']) + 1
            if next_time <= current:
                raise ValueError('funding pagination did not advance')
            current = next_time
        sources['funding'] = {
            'status': 'downloaded',
            'endpoint': url,
            'observations': observations,
            'availability_basis': 'fundingTime + 5 minutes research lag',
            'vintage_verified': False,
        }
    except Exception as exc:
        sources['funding'] = {'status': 'unavailable', 'endpoint': url, 'error': str(exc), 'observations': []}

    result = {'role': 'research_covariates', 'sources': sources, 'start': start, 'end': end}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    return result


class Covariates:
    """시점 정합성(Point-in-Time)을 준수하는 외생변수 변환기."""

    def __init__(self, data):
        self.data = data
        self.rows, self.times = {}, {}
        for name, source in data.get('sources', {}).items():
            rows = sorted(source.get('observations', []), key=lambda r: parse_as_of(r['available_at']))
            if any(not math.isfinite(r['value']) for r in rows):
                raise ValueError('nonfinite external observation')
            self.rows[name] = rows
            self.times[name] = [parse_as_of(r['available_at']) for r in rows]

    def value(self, name, cutoff):
        cutoff = parse_as_of(cutoff)
        count = bisect_right(self.times.get(name, []), cutoff)
        if not count:
            raise ValueError(f'{name}: no observation available as of {cutoff}')
        rows = self.rows[name][:count]
        if (cutoff - parse_as_of(rows[-1]['available_at'])).days > 30:
            raise ValueError(f'{name}: stale observation')
        if name == 'funding':
            return rows[-1]['value'] * 10000
        if len(rows) < 6 or rows[-6]['value'] <= 0 or rows[-1]['value'] <= 0:
            raise ValueError(f'{name}: insufficient return window')
        return math.log(rows[-1]['value'] / rows[-6]['value']) * 100


def build(training, future_dates, as_of, groups, source=None, *, lag_external=False):
    """과거 학습 구간은 각 시점 가용치를 사용하고 미래 구간은 기준시각 가용치를 고정한다."""
    source = source or Covariates({'sources': {}})
    past, future = {}, {}
    history_dates = [parse_date(r['date']) for r in training]
    cutoffs = [min(parse_as_of(r['available_at']), parse_as_of(as_of)) for r in training]
    if lag_external:
        cutoffs = [cutoffs[max(0, i - 1)] for i in range(len(cutoffs))]
    if 'calendar' in groups:
        for suffix, period, component in [
            ('dow_sin', 7, math.sin),
            ('dow_cos', 7, math.cos),
            ('month_sin', 12, math.sin),
            ('month_cos', 12, math.cos),
        ]:
            fn = lambda d, p=period, c=component: c(2 * math.pi * ((d.weekday() if p == 7 else d.month - 1) / p))
            past[suffix] = [fn(d) for d in history_dates]
            future[suffix] = [fn(d) for d in future_dates]
    series_map = {
        'fx': ['DEXKOUS'],
        'nasdaq': ['NASDAQCOM'],
        'semiconductor': ['SOX'],
        'funding': ['funding'],
        'vix': ['VIXCLS'],
    }
    for group in groups:
        if group == 'calendar':
            continue
        for name in series_map[group]:
            past[name] = [source.value(name, c) for c in cutoffs]
            future[name] = [source.value(name, as_of)] * len(future_dates)
    return {
        'past': past,
        'future': future,
        'future_unknown_policy': 'persistence_at_origin; no future realizations',
        'groups': list(groups),
        'as_of': parse_as_of(as_of).isoformat(),
    }

