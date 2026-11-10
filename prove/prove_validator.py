"""Read-only market input audit. This module does not certify data for forecasting."""

from collections import Counter
import csv
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import io
from pathlib import Path
import re

from settings.time import parse_as_of, parse_date


P1_START = date(2018, 5, 5)
P1_EXCLUDED_DATES = frozenset({date(2024, 3, 17), date(2025, 10, 6)})
REQUIRED_COLUMNS = ("Date", "Price", "Open", "High", "Low", "Vol.", "Change %")
NUMBER = r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?"
PRICE_FIELDS = ("Price", "Open", "High", "Low")


def parse_number(value: str, *, positive: bool = False, signed: bool = False) -> Decimal:
    text = value.strip()
    pattern = (r"[+-]?" if signed else "") + NUMBER
    if not re.fullmatch(pattern, text):
        raise ValueError(f"잘못된 숫자 형식: {value!r}")
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"잘못된 숫자: {value!r}") from exc
    if not number.is_finite() or (positive and number <= 0):
        raise ValueError(f"유한한 {'양수' if positive else '숫자'}가 필요합니다: {value!r}")
    return number


def parse_volume(value: str) -> Decimal | None:
    text = value.strip()
    if not text:
        return None
    match = re.fullmatch(f"({NUMBER})([KMB]?)", text)
    if not match:
        raise ValueError(f"잘못된 거래량 형식: {value!r}")
    multiplier = {"": 1, "K": 1000, "M": 1000000, "B": 1000000000}[match[2]]
    return parse_number(match[1]) * multiplier


def read_holidays(path: Path | None) -> tuple[frozenset[date], dict]:
    """An explicit date list is evidence for those dates, not a complete KRX calendar."""
    if path is None:
        return frozenset(), {"status": "not_provided", "dates": []}
    raw = path.read_bytes()
    days = set()
    for line_number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        try:
            days.add(parse_date(value))
        except ValueError as exc:
            raise ValueError(f"휴장일 목록 {path}:{line_number}: {exc}") from exc
    return frozenset(days), {
        "status": "provided_dates_only; coverage_and_announcement_times_unverified",
        "path": str(path.resolve()),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "dates": [day.isoformat() for day in sorted(days)],
    }


@dataclass
class MarketAudit:
    product: str
    source: dict
    as_of: str
    calendar_status: str
    observations: list[dict] = field(default_factory=list)
    exclusions: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    rows_read: int = 0
    date_policy_retained_rows: int = 0
    read_complete: bool = False
    missing_candidate_dates: list[str] = field(default_factory=list)

    def issue(self, code: str, message: str, *, severity: str = "warning", **details) -> None:
        self.issues.append({"code": code, "severity": severity, "message": message, **details})

    @property
    def has_errors(self) -> bool:
        return any(issue["severity"] == "error" for issue in self.issues)

    def to_dict(self) -> dict:
        reason_counts = Counter(reason for row in self.exclusions for reason in row["reasons"])
        preview = self.observations if len(self.observations) <= 6 else self.observations[:3] + self.observations[-3:]
        return {
            "product": self.product,
            "source": self.source,
            "as_of": self.as_of,
            "status": "failed" if self.has_errors else "needs_review",
            "read_complete": self.read_complete,
            "forecast_ready": False,
            "policy": {
                "version": "step1-market-audit-v1",
                "start_date": P1_START.isoformat() if self.product == "P1" else None,
                "exclude_weekends": self.product == "P1",
                "explicit_excluded_dates": sorted(day.isoformat() for day in P1_EXCLUDED_DATES) if self.product == "P1" else [],
                "calendar_status": self.calendar_status,
                "same_as_of_date": "excluded; close availability is unknown",
                "historical_availability": "unverified; date is not a publication timestamp",
                "ohlc_inconsistency": "retain and flag unless explicitly excluded",
                "currency_and_source_units": "unverified",
            },
            "counts": {
                "rows_read": self.rows_read,
                "date_policy_retained_rows": self.date_policy_retained_rows,
                "retained_rows": len(self.observations),
                "excluded_rows": len(self.exclusions),
                "exclusion_reason_counts": dict(sorted(reason_counts.items())),
                "reason_counts_overlap": True,
                "errors": sum(issue["severity"] == "error" for issue in self.issues),
                "warnings": sum(issue["severity"] == "warning" for issue in self.issues),
            },
            "retained_date_range": [self.observations[0]["date"], self.observations[-1]["date"]] if self.observations else None,
            "missing_candidate_dates": self.missing_candidate_dates,
            "missing_dates_interpretation": "calendar-day gaps" if self.product == "P2" else "weekday candidates; unlisted holidays may explain gaps",
            "issues": self.issues,
            "normalized_preview": preview,
        }


def audit_market_csv(
    path: Path,
    product: str,
    *,
    as_of: str | datetime,
    p1_holidays: frozenset[date] | None = None,
) -> MarketAudit:
    if product not in {"P1", "P2"}:
        raise ValueError(f"지원하지 않는 제품: {product!r}")
    timestamp = parse_as_of(as_of)
    holidays = p1_holidays or frozenset()
    calendar_status = "not_applicable; daily_market" if product == "P2" else (
        "not_provided" if p1_holidays is None else "provided_dates_only; coverage_unverified"
    )
    audit = MarketAudit(product, {"path": str(path.resolve())}, timestamp.isoformat(), calendar_status)
    audit.issue("availability_unverified", "CSV에 정보 가용 시각·종가 확정 근거가 없습니다. 보관 후보는 검증된 예측 입력이 아닙니다.")
    audit.issue("source_units_unverified", "가격 단위·통화·공급처 정합성은 별도 검증이 필요합니다.")
    if product == "P1":
        audit.issue("calendar_coverage_unverified", "주말·지정 날짜만으로 KRX 휴장일 전체를 검증할 수 없습니다.")
    else:
        audit.issue("candle_alignment_unverified", "비트코인 캔들 마감 시간대와 게임 적용일은 미확정입니다.")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        audit.issue("source_read_error", str(exc), severity="error")
        return audit
    audit.source.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        audit.issue("source_encoding_error", str(exc), severity="error")
        return audit

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
    except csv.Error as exc:
        audit.issue("csv_format_error", str(exc), severity="error", source_line=1)
        return audit
    if not header or len(set(header)) != len(header) or not set(REQUIRED_COLUMNS).issubset(header):
        audit.issue("invalid_schema", "중복 없는 필수 열이 필요합니다.", severity="error", expected=list(REQUIRED_COLUMNS), actual=header)
        return audit
    audit.source["columns"] = header
    records = []
    try:
        while True:
            source_line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                audit.read_complete = True
                break
            audit.rows_read += 1
            record = {"source_line": source_line, "raw_date": "", "date": None, "reasons": [], "raw": {}}
            records.append(record)
            if len(row) != len(header):
                record["reasons"].append("invalid_row_width")
                audit.issue("invalid_row_width", "헤더와 행의 열 수가 다릅니다.", severity="error", source_line=source_line)
                continue
            record["raw"] = dict(zip(header, row))
            record["raw_date"] = record["raw"]["Date"]
            try:
                day = datetime.strptime(record["raw_date"].strip(), "%m/%d/%Y").date()
            except ValueError:
                record["reasons"].append("invalid_date")
                audit.issue("invalid_date", "MM/DD/YYYY 관측일을 읽을 수 없습니다.", severity="error", source_line=source_line)
                continue
            record["date"] = day
            if product == "P1":
                if day < P1_START:
                    record["reasons"].append("before_p1_start")
                if day.weekday() > 4:
                    record["reasons"].append("p1_weekend")
                if day in P1_EXCLUDED_DATES:
                    record["reasons"].append("p1_explicit_exclusion")
                if day in holidays:
                    record["reasons"].append("p1_provided_holiday")
            if not record["reasons"]:
                audit.date_policy_retained_rows += 1
            if day > timestamp.date():
                record["reasons"].append("after_as_of_date")
            elif day == timestamp.date():
                record["reasons"].append("as_of_date_close_unconfirmed")
    except csv.Error as exc:
        audit.issue("csv_format_error", str(exc), severity="error", source_line=reader.line_num)

    # Reject every eligible copy; choosing a duplicate silently would change the history.
    dates = Counter(record["date"] for record in records if not record["reasons"])
    for record in records:
        day = record["date"]
        if not record["reasons"] and dates[day] > 1:
            record["reasons"].append("duplicate_date")
            audit.issue("duplicate_date", "같은 날짜의 관측을 임의 선택하지 않습니다.", severity="error", source_line=record["source_line"], date=day.isoformat())
        if not record["reasons"]:
            values = {}
            for column in PRICE_FIELDS:
                try:
                    values[column] = parse_number(record["raw"][column], positive=True)
                except ValueError as exc:
                    record["reasons"].append("invalid_price")
                    audit.issue("invalid_price", str(exc), severity="error", source_line=record["source_line"], column=column)
            if not record["reasons"]:
                flags = []
                if values["High"] < max(values.values()) or values["Low"] > min(values.values()):
                    flags.append("ohlc_inconsistent")
                    audit.issue("ohlc_inconsistent", "OHLC 범위 불일치. 승인된 제외 날짜가 아니므로 보존하고 표시합니다.", source_line=record["source_line"], date=day.isoformat())
                try:
                    volume = parse_volume(record["raw"]["Vol."])
                    if volume is None:
                        flags.append("missing_volume")
                        audit.issue("missing_volume", "거래량 공란을 0으로 바꾸지 않습니다.", source_line=record["source_line"])
                except ValueError as exc:
                    volume = None
                    flags.append("invalid_volume")
                    audit.issue("invalid_volume", str(exc), source_line=record["source_line"])
                change = record["raw"]["Change %"].strip()
                try:
                    if not change.endswith("%"):
                        raise ValueError("등락률은 % 접미사가 필요합니다.")
                    change_value = str(parse_number(change[:-1], signed=True))
                except ValueError as exc:
                    change_value = None
                    flags.append("invalid_change_percent")
                    audit.issue("invalid_change_percent", str(exc), source_line=record["source_line"])
                audit.observations.append({
                    "source_line": record["source_line"],
                    "date": day.isoformat(),
                    "price": str(values["Price"]),
                    "open": str(values["Open"]),
                    "high": str(values["High"]),
                    "low": str(values["Low"]),
                    "volume": str(volume) if volume is not None else None,
                    "change_percent": change_value,
                    "available_at": None,
                    "close_confirmed": None,
                    "forecast_usable": False,
                    "quality_flags": flags,
                })
        if record["reasons"]:
            audit.exclusions.append({
                "product": product,
                "source_path": audit.source["path"],
                "source_line": record["source_line"],
                "raw_date": record["raw_date"],
                "date": day.isoformat() if day is not None else None,
                "reasons": list(dict.fromkeys(record["reasons"])),
            })

    audit.observations.sort(key=lambda row: row["date"])
    if not audit.observations:
        audit.issue("no_retained_observations", "조건에 맞는 보관 후보 관측이 없습니다.", severity="error")
    else:
        present = {row["date"] for row in audit.observations}
        day = date.fromisoformat(audit.observations[0]["date"])
        end = date.fromisoformat(audit.observations[-1]["date"])
        while day <= end:
            expected = product == "P2" or (day.weekday() < 5 and day not in holidays and day not in P1_EXCLUDED_DATES)
            if expected and day.isoformat() not in present:
                audit.missing_candidate_dates.append(day.isoformat())
            day += timedelta(days=1)
        if audit.missing_candidate_dates:
            audit.issue("missing_candidate_dates", "관측 공백이 있습니다. P1은 미등록 휴장일일 수 있으므로 0이나 보간값으로 채우지 않습니다.", count=len(audit.missing_candidate_dates))
    return audit


def load_state(path):
    """JSON opening state or sectioned game crawl; missing inventory never means zero."""
    import json
    import math
    from result.profit import PRODUCTS, MATERIALS
    raw_bytes = Path(path).read_bytes()
    raw = raw_bytes.decode('utf-8-sig')
    if not raw.strip():
        raise ValueError('STATUS 미입력: 실제 재고 0과 다릅니다')
    if raw.lstrip().startswith('['):
        document = parse_game_status(raw, path)
        document['source']['sha256'] = hashlib.sha256(raw_bytes).hexdigest()
        state = game_state(document)
    else:
        state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError('STATUS는 JSON 객체여야 합니다')
    parse_date(state['date'])
    for key in (*PRODUCTS, *MATERIALS):
        value = state['inventory'].get(key)
        if type(value) is not int or value < 0:
            raise ValueError(f'STATUS.inventory.{key}: 비음수 정수 필수')
    if set(state['inventory']) != set((*PRODUCTS, *MATERIALS)):
        raise ValueError('STATUS 재고 키는 P1/P2/M1/M2/M3')
    for key in ('orders', 'production'):
        if key not in state or not isinstance(state[key], list):
            raise ValueError(f'STATUS.{key}: 명시적 목록 필요, 없으면 []')
    if not math.isfinite(state.get('balance', 0)):
        raise ValueError('잔액은 유한 숫자')
    if 'snapshot_at' in state:
        parse_as_of(state['snapshot_at'])
    state['source'] = {'path': str(path), 'sha256': hashlib.sha256(raw_bytes).hexdigest()}
    return state


def parse_game_status(raw, path='<memory>'):
    """Preserve every section, raw cell and source line; normalize only at use sites."""
    sections, current = {}, None
    for line_number, line in enumerate(raw.splitlines(), 1):
        text = line.strip()
        if not text: continue
        if re.fullmatch(r'\[[A-Z_]+\]', text):
            name = text[1:-1]
            if name in sections: raise ValueError(f'중복 STATUS 섹션: {name}')
            current = sections[name] = {'values': {}, 'columns': [], 'rows': [], 'source_lines': []}
        elif current is None:
            raise ValueError(f'STATUS {line_number}행: 섹션 밖 데이터')
        elif '|' in text:
            cells = [c.strip() for c in text.split('|')]
            if not current['columns']:
                if len(set(cells)) != len(cells): raise ValueError('중복 STATUS 열')
                current['columns'] = cells
            else:
                if len(cells) != len(current['columns']): raise ValueError(f'STATUS {line_number}행 열 수 불일치')
                current['rows'].append(dict(zip(current['columns'], cells)))
                current['source_lines'].append(line_number)
        elif '=' in text:
            key, value = map(str.strip, text.split('=', 1))
            if key in current['values']: raise ValueError(f'중복 STATUS 키: {key}')
            current['values'][key] = value
        else:
            raise ValueError(f'STATUS {line_number}행 형식 불명')
    required = {'META', 'MATERIAL_STOCK_SUMMARY', 'MATERIAL_ORDERS', 'MATERIAL_MOVEMENTS',
                'PRODUCTION_PLANS', 'PRODUCTION_PERFORMANCE', 'SALES_STOCK_SUMMARY', 'SALES_MOVEMENTS',
                'SALES_PROMOTIONS', 'LEDGER_SUMMARY', 'LEDGER_ENTRIES', 'DEMAND_METRICS'}
    if not required <= sections.keys(): raise ValueError(f'STATUS 필수 섹션 누락: {sorted(required-sections.keys())}')
    return {'sections': sections, 'source': {'path': str(path), 'sha256': hashlib.sha256(raw.encode('utf-8')).hexdigest()}}


def game_rows(document, name):
    return document['sections'][name]['rows']


def game_integer(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d+', value):
        raise ValueError(f'게임 비음수 정수 필요: {value!r}')
    return int(value)


def game_signed_integer(value):
    if not isinstance(value, str) or not re.fullmatch(r'-?\d+', value):
        raise ValueError(f'게임 정수 필요: {value!r}')
    return int(value)


def game_orders(document, *, pending_only=False):
    orders = []
    for i, row in enumerate(game_rows(document, 'MATERIAL_ORDERS')):
        delivered = row['delivered_date'] not in ('NULL', 'None', '')
        if pending_only and delivered: continue
        placed, scheduled = parse_date(row['order_date']), parse_date(row['scheduled_arrival_date'])
        arrival = parse_date(row['delivered_date']) if delivered else scheduled
        basis = 'actual_delivered_date' if delivered else 'scheduled_arrival_date'
        confirmed = row.get('confirmed_arrival_date', '')
        if not delivered and confirmed not in ('', 'NULL', 'None'):
            arrival = parse_date(confirmed)
            basis = 'confirmed_arrival_date'
        if arrival < scheduled:
            raise ValueError('원래 납기보다 빠른 입고는 별도 근거 확인이 필요합니다')
        orders.append({'id': f'observed-order-{i}', 'material': row['material'], 'mode': row['order_type'].lower(),
                       'date': str(placed), 'arrival': str(arrival), 'quantity': game_integer(row['qty']),
                       'delivered_date': row['delivered_date'] if delivered else None,
                       'scheduled_arrival': str(scheduled), 'arrival_basis': basis,
                       'delay_confirmed': arrival > scheduled,
                       'source_mode': row.get('in_type', row.get('algo', row.get('source', row.get('order_mode', 'observed')))),
                       'payment_status': 'unknown_not_inferred_from_order_presence'})
    return orders


def game_state(document):
    """Use the last executed ledger day, not the dashboard clock, as the closing boundary."""
    from result.profit import PRODUCTS, MATERIALS
    meta = document['sections']['META']['values']
    today = parse_date(meta['sys_today'])
    ledger_days=[parse_date(row['date']) for row in game_rows(document,'LEDGER_ENTRIES')]
    snapshot_day=max(ledger_days) if ledger_days else today
    if snapshot_day>today:raise ValueError('장부 실적일이 게임 시스템 날짜 이후입니다')
    planning_day=max(today,snapshot_day+timedelta(days=1))
    inventory = {}
    for name, key, expected in [('MATERIAL_STOCK_SUMMARY', 'material', MATERIALS), ('SALES_STOCK_SUMMARY', 'product', PRODUCTS)]:
        for row in game_rows(document, name):
            entity = row[key]
            if entity not in expected or entity in inventory: raise ValueError('재고 대상 누락/중복/미등록')
            inventory[entity] = game_integer(row['current'])
    if set(inventory) != set((*PRODUCTS, *MATERIALS)): raise ValueError('실제 재고 누락')
    production = []
    for row in game_rows(document, 'PRODUCTION_PLANS'):
        if row['status'] == 'Planned' and game_integer(row['planned_jobs']):
            if parse_date(row['date']) < planning_day: raise ValueError('과거 미실행 계획: 상태 시점 확인 필요')
            production.append({'date': row['date'], 'product': row['product'], 'jobs': game_integer(row['planned_jobs']),
                               'algorithm': row['algo'], 'sequence_available': False,
                               'status': 'Planned', 'editable': True})
    orders = game_orders(document, pending_only=True)
    for order in orders:
        if order['arrival'] < str(planning_day):
            raise ValueError('미입고 발주의 예정일이 지났습니다. 확정된 새 입고일이 필요합니다: '+order['id'])
    return {'date': str(planning_day), 'snapshot_date': str(snapshot_day),'system_date':str(today), 'inventory': inventory,
            'inventory_basis': 'opening_of_state_date', 'orders': orders,
            'production': production, 'observed_game': document,
            'unverified': ['intraday_snapshot_time', 'pending_order_payment_status']+(['future_custom_sequences'] if production else []),
            'operating_mode': 'manual'}


def load_market(path, as_of, calendar):
    """Canonical point-in-time observations; explicit final/release metadata required."""
    import json
    import math
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    as_of = parse_as_of(as_of)
    accepted, excluded, seen = {'P1': [], 'P2': []}, [], set()
    metadata = data.get('metadata', {})
    for item in data['observations']:
        row = dict(item)
        reason = None
        try:
            p, day = row['product'], parse_date(row['date'])
            if p not in accepted:
                raise ValueError('알 수 없는 제품')
            key = p, day
            if key in seen:
                raise ValueError('duplicate_product_date')
            seen.add(key)
            exact_price = Decimal(str(row['value']))
            price = float(exact_price)
            if isinstance(row['value'], bool) or not math.isfinite(price) or price <= 0:
                raise ValueError('종가는 유한 양수 필요')
            if not row.get('source', metadata.get(p, {}).get('source')):
                raise ValueError('시세 출처 필요')
            available = parse_as_of(row['available_at'])
            if row.get('close_confirmed') is not True:
                raise ValueError('close_unconfirmed')
            if p == 'P1':
                if day < P1_START or day in P1_EXCLUDED_DATES or not calendar.is_session(day):
                    raise ValueError('p1_date_policy')
                closed = calendar.close(day)
            else:
                closed = parse_as_of(row['bar_end'])
                # game date may differ from the UTC bar label; must be explicitly mapped.
                if not metadata.get(p, {}).get('game_date_mapping'):
                    raise ValueError('P2 game_date_mapping 필요')
            if available < closed:
                raise ValueError('release_before_close')
            if available > as_of or day > as_of.date():
                raise ValueError('not_available_as_of')
            row.update(value=int(exact_price) if p == 'P2' else price,
                       available_at=available.isoformat(), close_confirmed=True,
                       forecast_usable=True, source=row.get('source', metadata.get(p, {}).get('source')))
            accepted[p].append(row)
        except (KeyError, TypeError, ValueError, OverflowError, InvalidOperation) as exc:
            reason = str(exc)
        if reason:
            excluded.append({'row': item, 'reason': reason})
    # Never keep the first of duplicate observations while silently discarding the second.
    duplicate_keys = {(x['row'].get('product'), x['row'].get('date')) for x in excluded if x['reason'] == 'duplicate_product_date'}
    for p in accepted:
        accepted[p] = sorted([r for r in accepted[p] if (p, r['date']) not in duplicate_keys], key=lambda r: r['date'])
    return accepted, {'metadata': metadata, 'exclusions': excluded, 'source': str(path),
                      'sha256': hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                      'role': 'game' if all(metadata.get(p, {}).get('role') == 'game' for p in accepted) else 'proxy',
                      'fatal_duplicates': bool(duplicate_keys)}


def reference_observations(audits, calendar):
    """Explicit research-only conversion; never upgrades Investing to game truth."""
    from settings.time import KST
    result = {'P1': [], 'P2': []}
    for audit in audits:
        for row in audit.observations:
            day = parse_date(row['date'])
            if audit.product == 'P1' and not calendar.is_session(day):
                continue
            # Unknown CSV clock: one full next-day KST boundary, labelled assumed.
            available = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=KST)
            result[audit.product].append({'product': audit.product, 'date': row['date'],
                'value': float(row['price']) if audit.product == 'P1' else int(Decimal(row['price'])),
                'available_at': available.isoformat(), 'close_confirmed': True,
                'availability_basis': 'research_assumption_not_verified_release',
                'source': audit.source['path'], 'quality_flags': row['quality_flags'], 'forecast_usable': True})
    return result


def fetch_coinbase(start, end, *, timeout=15):
    """Public BTC-USD reference candles, <=300 buckets/request; no game-source promotion."""
    import json
    from urllib.request import Request, urlopen
    from urllib.parse import urlencode
    from datetime import timezone
    start = parse_date(start) if isinstance(start, str) else start
    end = parse_date(end) if isinstance(end, str) else end
    if start > end:
        raise ValueError('조회 시작일/종료일 오류')
    records, current = {}, start
    while current <= end:
        stop = min(end + timedelta(days=1), current + timedelta(days=299))
        query = urlencode({'start': current.isoformat()+'T00:00:00Z', 'end': stop.isoformat()+'T00:00:00Z', 'granularity': 86400})
        request = Request('https://api.exchange.coinbase.com/products/BTC-USD/candles?'+query,
                          headers={'User-Agent': 'IOG-research/2.0'})
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
        for timestamp, low, high, op, close, volume in payload:
            stamp = datetime.fromtimestamp(timestamp, timezone.utc)
            if start <= stamp.date() <= end:
                closed = stamp + timedelta(days=1)
                records[str(stamp.date())] = {'product': 'P2', 'date': str(stamp.date()), 'value': close,
                    'bar_end': closed.isoformat(), 'available_at': (closed+timedelta(minutes=5)).isoformat(),
                    'close_confirmed': closed <= datetime.now(timezone.utc), 'source': 'coinbase/BTC-USD',
                    'availability_basis': 'bar_end_plus_5min_assumption', 'open': op, 'high': high, 'low': low, 'volume': volume}
        current = stop
    return {'metadata': {'P2': {'source': 'coinbase/BTC-USD', 'role': 'proxy', 'currency': 'USD',
            'game_date_mapping': 'UTC bucket date; research assumption, game mapping unverified'}},
            'observations': [records[k] for k in sorted(records)]}
