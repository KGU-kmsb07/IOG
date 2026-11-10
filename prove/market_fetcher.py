"""
Market data auto-discovery, yfinance integration, reconciliation, and live/confirmed separation.
Follows IOG 3.2 principles:
- Auto-discovers local market CSVs.
- Queries yfinance (with fallback to direct API and offline graceful handling).
- Separates today's unconfirmed price from historical confirmed closes.
- Performs integrity checks between CSV and API quotes.
- Distinguishes external financial market prices from IOG game raw demand.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from settings.time import KST, MarketCalendar, parse_as_of, parse_date
from prove.prove_validator import (
    audit_market_csv,
    reference_observations,
    parse_number,
    P1_START,
)

logger = logging.getLogger("iog.market_fetcher")

TICKER_MAP = {
    "P1": "005930.KS",  # Samsung Electronics
    "P2": "BTC-USD",    # Bitcoin USD
}


def find_market_csvs(project_root: Path, p1_hint: Path | None = None, p2_hint: Path | None = None) -> dict[str, Path]:
    """Auto-discover market CSV files in the project."""
    discovered: dict[str, Path] = {}

    # Check hints first
    if p1_hint and p1_hint.exists():
        discovered["P1"] = p1_hint
    if p2_hint and p2_hint.exists():
        discovered["P2"] = p2_hint

    # Check default paths if not already found
    default_p1 = project_root / "userinput" / "investing" / "Samsung Electronics Stock Price History.csv"
    default_p2 = project_root / "userinput" / "investing" / "Bitcoin Historical Data.csv"

    if "P1" not in discovered and default_p1.exists():
        discovered["P1"] = default_p1
    if "P2" not in discovered and default_p2.exists():
        discovered["P2"] = default_p2

    # If still not found, search userinput directory
    userinput_dir = project_root / "userinput"
    if userinput_dir.exists():
        for csv_file in userinput_dir.rglob("*.csv"):
            name = csv_file.name.lower()
            if "P1" not in discovered and ("samsung" in name or "005930" in name or "p1" in name):
                discovered["P1"] = csv_file
            if "P2" not in discovered and ("bitcoin" in name or "btc" in name or "p2" in name):
                discovered["P2"] = csv_file

    return discovered


def extract_today_unconfirmed_from_csv(csv_path: Path, target_date: date) -> dict[str, Any] | None:
    """Extract today's unconfirmed bar from the CSV if present."""
    if not csv_path.exists():
        return None
    try:
        text = csv_path.read_bytes().decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""))
        header = next(reader, None)
        if not header:
            return None
        date_idx = header.index("Date") if "Date" in header else 0
        price_idx = header.index("Price") if "Price" in header else 1
        for row in reader:
            if not row or len(row) <= max(date_idx, price_idx):
                continue
            try:
                row_date = datetime.strptime(row[date_idx].strip(), "%m/%d/%Y").date()
                if row_date == target_date:
                    price_val = float(parse_number(row[price_idx], positive=True))
                    return {
                        "date": target_date.isoformat(),
                        "price": price_val,
                        "close_confirmed": False,
                        "source": f"csv_today_unconfirmed:{csv_path.name}",
                        "note": "당일 관측치: 장 마감 전 미확정 시세로 분리 보관됨 (종가 훈련셋 미포함)",
                    }
            except (ValueError, IndexError):
                continue
    except Exception:
        pass
    return None


def fetch_yfinance_quotes(product: str, as_of: datetime, timeout: float = 3.0, *, allow_current_quote=False, calendar=None) -> dict[str, Any]:
    """Fetch latest market quotes using yfinance or direct HTTP fallback.
    
    Guarantees:
    - Never throws uncaught network or import exceptions.
    - Strictly separates confirmed past closes from today's live/intraday quote.
    """
    symbol = TICKER_MAP.get(product)
    if not symbol:
        return {"success": False, "error": f"알 수 없는 티커: {product}", "confirmed": [], "today_live": None}

    as_of_date = as_of.date()
    confirmed: list[dict[str, Any]] = []
    today_live: dict[str, Any] | None = None
    records: list[tuple[date, float]] = []
    engine_used = "none"
    errors=[]
    latest_quote=None
    record_engines={}

    # Attempt 1: yfinance package
    try:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        df = ticker.history(period="3mo", auto_adjust=False, timeout=timeout)
        if df is not None and not df.empty:
            engine_used = "yfinance"
            for idx, row in df.iterrows():
                row_date = idx.date() if hasattr(idx, "date") else parse_date(str(idx)[:10])
                close_p = float(row["Close"])
                records.append((row_date, close_p))
    except Exception as exc:
        logger.debug("yfinance import/fetch failed: %s", exc)
        errors.append('yfinance: '+type(exc).__name__+': '+str(exc))

    # The quote metadata may be valid even when the latest daily close is null.
    # Query it independently; it must never masquerade as a confirmed daily bar.
    try:
        import urllib.request
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=3mo"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (IOG-Research/2.0)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        result = data["chart"]["result"][0]
        timestamps = result.get("timestamp", [])
        closes = result["indicators"]["quote"][0].get("close", [])
        meta=result.get('meta',{})
        price=meta.get('regularMarketPrice');stamp=meta.get('regularMarketTime')
        if price is not None and stamp is not None and math.isfinite(float(price)) and float(price)>0:
            quoted_at=datetime.fromtimestamp(float(stamp),tz=KST)
            received_at=datetime.now(KST)
            if quoted_at<=as_of or (allow_current_quote and quoted_at<=received_at):
                latest_quote=dict(product=product,symbol=symbol,date=quoted_at.date().isoformat(),price=float(price),
                                  quoted_at=quoted_at.isoformat(),close_confirmed=False,source='yahoo_chart_quote',
                                  received_at=received_at.isoformat(),after_as_of=quoted_at>as_of,
                                  currency=meta.get('currency'),note='최근 거래가격 표시용; 확정 일봉 대체 금지')
                if engine_used=='none':engine_used='yahoo_chart_api'
        existing={d for d,v in records if math.isfinite(v) and v>0}
        for ts, close_val in zip(timestamps, closes):
            if close_val is not None and math.isfinite(float(close_val)) and float(close_val)>0:
                row_date = datetime.fromtimestamp(ts, tz=KST).date()
                if row_date not in existing:
                    records=[(d,v) for d,v in records if d!=row_date]
                    records.append((row_date, float(close_val)))
                    record_engines[row_date]='yahoo_chart_api';existing.add(row_date)
        if engine_used=='none' and records:engine_used='yahoo_chart_api'
    except Exception as exc:
        logger.debug("Direct Yahoo Finance API failed: %s", exc)
        errors.append('yahoo_chart_api: '+type(exc).__name__+': '+str(exc))

    repaired_quotes=[]
    if product=='P1':
        valid_days={d for d,v in records if math.isfinite(v) and v>0}
        missing=any(not math.isfinite(v) or v<=0 for _,v in records)
        if latest_quote:
            quote_day=parse_date(latest_quote['date'])
            missing=missing or (quote_day<as_of_date and quote_day not in valid_days)
        if missing:
            try:
                import yfinance as yf
                repaired=yf.Ticker(symbol).history(period='5d',auto_adjust=False,repair=True,timeout=timeout)
                for idx,row in repaired.iterrows():
                    day=idx.date() if hasattr(idx,'date') else parse_date(str(idx)[:10])
                    value=float(row['Close'])
                    if day not in valid_days and math.isfinite(value) and value>0:
                        records=[(d,v) for d,v in records if d!=day]+[(day,value)]
                        valid_days.add(day);record_engines[day]='yfinance_repair'
                        repaired_quotes.append({'date':str(day),'value':value,'method':'yfinance history repair=True'})
            except Exception as exc:
                errors.append('yfinance_repair: '+type(exc).__name__+': '+str(exc))

    if not records:
        return {
            "success": latest_quote is not None,
            "error": None if latest_quote else ('; '.join(errors) or 'API가 이용 가능한 가격을 반환하지 않음'),
            "product": product,
            "symbol": symbol,
            "engine": engine_used,
            "confirmed": [],
            "today_live": latest_quote if latest_quote and latest_quote['date']==as_of_date.isoformat() else None,
            "latest_quote":latest_quote,"errors":errors,
        }

    # Sort records by date
    records.sort(key=lambda x: x[0])

    rejected_quotes=[];pending_bars=[]
    stock_calendar=(calendar or MarketCalendar(P1_START,date(as_of_date.year+1,12,31))) if product=='P1' else None
    for row_date, close_p in records:
        if not math.isfinite(close_p) or close_p<=0:
            rejected_quotes.append({'date':row_date.isoformat(),'reason':'non_finite_or_non_positive_close'})
            continue
        available=datetime.combine(row_date+timedelta(days=1),datetime.min.time(),tzinfo=KST)
        if product=='P1':
            available=stock_calendar.close(row_date)
            if available is None:continue
        else:available=available.replace(hour=9)  # BTC-USD daily bars end at UTC midnight.
        row_engine=record_engines.get(row_date,engine_used)
        if row_date <= as_of_date and available<=as_of:
            # Confirmed past close
            val = round(close_p, 4) if product == "P1" else int(Decimal(str(close_p)))
            avail = available.isoformat()
            confirmed.append({
                "product": product,
                "date": row_date.isoformat(),
                "value": val,
                "available_at": avail,
                "close_confirmed": True,
                "availability_basis": f"{row_engine}_confirmed_close",
                "source": f"{row_engine}:{symbol}",
                "quality_flags": ['yfinance_repair'] if row_engine=='yfinance_repair' else [],
                "forecast_usable": True,
                "provider_repaired":row_engine=='yfinance_repair',
                "bar_end":available.isoformat(),
            })
        elif product=='P2' and available-timedelta(days=1)<=as_of<available:
            pending_bars.append({'date':str(row_date),'bar_start':(available-timedelta(days=1)).isoformat(),
                                 'bar_end':available.isoformat(),'close_confirmed':False})
        # Live values require their own timestamp; a daily date alone does not
        # establish when an unfinished/revised bar's latest value was available.

    if latest_quote and latest_quote['date']==as_of_date.isoformat():today_live=latest_quote
    return {
        "success": bool(confirmed or today_live or latest_quote),
        "error": None if confirmed or today_live or latest_quote else ('; '.join(errors) or '이용 가능한 유한 양수 종가 없음'),
        "product": product,
        "symbol": symbol,
        "engine": engine_used,
        "confirmed": confirmed,
        "today_live": today_live,
        "rejected_quotes": rejected_quotes,
        "latest_quote":latest_quote,"errors":errors,
        "repaired_quotes":repaired_quotes,"pending_bars":pending_bars,
    }


def merge_market_observations(
    csv_obs: list[dict[str, Any]],
    api_confirmed: list[dict[str, Any]],
    product: str,
    calendar: MarketCalendar,
    as_of: datetime,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge historical CSV observations with API confirmed observations, running integrity checks."""
    as_of_date = as_of.date()
    reconciliation = {
        "matched_count": 0,
        "csv_only_count": 0,
        "api_only_count": 0,
        "discrepancies": [],
    }

    # Map existing CSV observations by date
    by_date: dict[str, dict[str, Any]] = {}
    for obs in csv_obs:
        d_str = obs["date"]
        d = parse_date(d_str)
        if d >= as_of_date:
            continue  # Ensure no today/future data enters confirmed set
        by_date[d_str] = dict(obs)

    # Reconcile with API confirmed observations
    for api_row in api_confirmed:
        d_str = api_row["date"]
        d = parse_date(d_str)
        if d > as_of_date:
            continue
        if api_row.get('available_at') and parse_as_of(api_row['available_at'])>as_of:
            continue
        if product == "P1" and not calendar.is_session(d):
            continue

        if d_str in by_date:
            reconciliation["matched_count"] += 1
            csv_val = float(by_date[d_str]["value"])
            api_val = float(api_row["value"])
            rel_diff = abs(csv_val - api_val) / max(csv_val, 1.0)
            if rel_diff > 0.05:  # more than 5% discrepancy
                reconciliation["discrepancies"].append({
                    "date": d_str,
                    "csv_value": csv_val,
                    "api_value": api_val,
                    "relative_diff": rel_diff,
                })
        else:
            # New date not present in CSV
            reconciliation["api_only_count"] += 1
        # CSV is historical reference. A valid, available confirmed API bar is
        # authoritative for this feed; keep discrepancy diagnostics above.
        by_date[d_str] = dict(api_row)

    reconciliation["csv_only_count"] = max(0, len(by_date) - reconciliation["matched_count"] - reconciliation["api_only_count"])

    # Final sorted list
    merged = sorted(by_date.values(), key=lambda r: r["date"])
    return merged, reconciliation


def load_auto_market(
    args: Any,
    context: Any,
    calendar: MarketCalendar,
    holidays: frozenset[date] | None,
    *, quote_as_of: datetime | str | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Automatically discover, audit, fetch, reconcile, and load market data."""
    discovered = find_market_csvs(
        args.output_root.parent,
        p1_hint=getattr(args, "p1_csv", None),
        p2_hint=getattr(args, "p2_csv", None),
    )

    p1_path = discovered.get("P1")
    p2_path = discovered.get("P2")

    if not p1_path or not p1_path.exists():
        raise FileNotFoundError("P1 시장 데이터 CSV 파일을 찾을 수 없습니다.")
    if not p2_path or not p2_path.exists():
        raise FileNotFoundError("P2 시장 데이터 CSV 파일을 찾을 수 없습니다.")

    # Audit CSVs
    audits = [
        audit_market_csv(p1_path, "P1", as_of=context.as_of, p1_holidays=holidays),
        audit_market_csv(p2_path, "P2", as_of=context.as_of),
    ]

    # Convert CSV retained rows to reference observations
    csv_observations = reference_observations(audits, calendar)

    # Extract today's unconfirmed price from CSV if present
    today_date = context.as_of.date()
    csv_today = {
        "P1": extract_today_unconfirmed_from_csv(p1_path, today_date),
        "P2": extract_today_unconfirmed_from_csv(p2_path, today_date),
    }

    # Attempt yfinance API fetch for both products
    quote_cutoff=parse_as_of(quote_as_of or context.as_of)
    monitor_current=abs((datetime.now(KST)-quote_cutoff).total_seconds())<=60
    api_results = {
        "P1": fetch_yfinance_quotes("P1", quote_cutoff,allow_current_quote=monitor_current,calendar=calendar),
        "P2": fetch_yfinance_quotes("P2", quote_cutoff,allow_current_quote=monitor_current),
    }

    final_observations: dict[str, list[dict[str, Any]]] = {}
    today_live_prices: dict[str, Any] = {}
    reconciliations: dict[str, Any] = {}

    # Merge confirmed closes and compute recent 7-trading-day discrepancy anchored at CSV last date
    discrepancy_7d: dict[str, Any] = {}
    for p in ("P1", "P2"):
        api_res = api_results[p]
        # Determine today's live/unconfirmed price (prefer API live price, fallback to CSV unconfirmed)
        today_live = api_res.get("today_live") or csv_today.get(p)
        today_live_prices[p] = today_live

        # Merge confirmed closes
        merged_obs, recon = merge_market_observations(
            csv_observations[p],
            api_res.get("confirmed", []),
            p,
            calendar,
            context.as_of,
        )
        final_observations[p] = merged_obs
        reconciliations[p] = recon

        # Investing CSV 마지막 날짜 기준 최근 7일(P1은 주말·공휴일 제외 7영업일) 시세 차이(%) 계산
        valid_csv = [
            r for r in sorted(csv_observations[p], key=lambda x: x["date"])
            if p == "P2" or calendar.is_session(parse_date(r["date"]))
        ]
        recent_7 = valid_csv[-7:]
        api_map = {r["date"]: float(r["value"]) for r in api_res.get("confirmed", [])}
        pct_diffs = []
        for row in recent_7:
            d_str = row["date"]
            c_val = float(row["value"])
            if d_str in api_map and c_val > 0:
                a_val = api_map[d_str]
                pct_diffs.append(((a_val - c_val) / c_val) * 100.0)
        if recent_7:
            s_ymd = recent_7[0]["date"].replace("-", "")[2:]
            e_ymd = recent_7[-1]["date"].replace("-", "")[2:]
            mean_pct = sum(pct_diffs) / len(pct_diffs) if pct_diffs else 0.0
            discrepancy_7d[p] = {
                "start_date": recent_7[0]["date"],
                "end_date": recent_7[-1]["date"],
                "range_tag": f"{s_ymd}-{e_ymd}",
                "matched_days": len(pct_diffs),
                "target_days": len(recent_7),
                "mean_diff_pct": round(mean_pct, 2),
                "summary": f"({s_ymd}-{e_ymd}기준:{mean_pct:+.2f}%)" if pct_diffs else f"({s_ymd}-{e_ymd}기준:비교대기)",
            }
        else:
            discrepancy_7d[p] = {"range_tag": "미확보", "mean_diff_pct": 0.0, "summary": "(데이터 미확보)"}

    # Determine freshness
    latest_dates = {
        p: (final_observations[p][-1]["date"] if final_observations[p] else "none")
        for p in ("P1", "P2")
    }

    api_any_success = any(res.get("success") for res in api_results.values())
    role = "reference_market_hybrid" if api_any_success else "reference_csv"

    source = {
        "role": role,
        "forecast_as_of":context.as_of.isoformat(),"quote_as_of":quote_cutoff.isoformat(),
        "audit": {a.product: a.to_dict() for a in audits},
        "exclusions": [r for a in audits for r in a.exclusions],
        "api_results": {p: {"success": r["success"], "error": r.get("error"), "engine": r.get("engine"),
                            "rejected_quotes": r.get("rejected_quotes",[]),"latest_quote":r.get('latest_quote'),
                            "errors":r.get('errors',[]),"repaired_quotes":r.get('repaired_quotes',[]),
                            "pending_bars":r.get('pending_bars',[])} for p, r in api_results.items()},
        "today_live_prices": today_live_prices,
        "reconciliations": reconciliations,
        "investing_yfinance_discrepancy": discrepancy_7d,
        "latest_confirmed_dates": latest_dates,
        "data_freshness_notice": (
            f"최신 확정 종가: P1={latest_dates['P1']}, P2={latest_dates['P2']}"
        ),
        "market_vs_game_distinction": (
            "yfinance/Investing 시세는 금융시장 관측치(KRX 주가 005930.KS / BTC-USD)이며, "
            "IOG 게임의 원본 수요(status_raw.txt)와 출처 및 수요 단위(원화/달러) 차이가 있습니다."
        ),
    }

    # Print informative user notices
    print("-" * 70)
    print("【시장 데이터 자동 탐색 및 로드】")
    print(f"  • 과거 참고 CSV: P1={p1_path.name} / P2={p2_path.name}")
    print(f"  • 조회 기준시각: {quote_cutoff.isoformat()}")
    if api_any_success:
        print("  • 시세 API 연결됨: 확정 일봉과 최근 거래가격의 수신 상태를 아래에 구분 표시")
    else:
        print("  • API 최신 시세 수신 실패 — 과거 참고 CSV만 사용합니다. 실패 원인은 아래에 표시합니다.")
    
    # Notice for today's price separation
    for p in ("P1", "P2"):
        last=final_observations[p][-1] if final_observations[p] else None
        if last:
            period=('UTC 시작일 '+last['date']+' · 한국시간 종료 '+last.get('bar_end',last['available_at']) if p=='P2' else last['date'])
            print(f"  • {p} 최근 확정 일봉: {period} / {float(last['value']):,.4f} "
                  f"({'원' if p=='P1' else 'USD'}) / 출처 {last.get('source','미제공')}")
        for pending in api_results[p].get('pending_bars',[]):
            print(f"  • {p} 진행 중인 일봉: {pending['bar_start']} ~ {pending['bar_end']} (종료 전; 현재 가격은 별도 표시)")
        quote=api_results[p].get('latest_quote')
        if quote:
            print(f"  • {p} API 최근 거래가격: {quote['price']:,.4f} {quote.get('currency') or ''} "
                  f"/ {quote['quoted_at']} (확정 일봉과 별도)")
            if parse_as_of(quote['quoted_at'])>context.as_of:
                print('    표시용 최근 가격: 예측 기준시각 이후의 값이므로 예측 입력에 사용하지 않습니다.')
        elif api_results[p].get('errors'):
            print('  • '+p+' 최근 거래가격 조회 진단: '+'; '.join(api_results[p]['errors']))
        if not api_results[p].get('success'):
            print(f"  • {p} API 실패: {api_results[p].get('error','원인 미제공')}")
        rejected=api_results[p].get('rejected_quotes',[])
        if rejected:
            print(f"  • {p} API 결측/비정상 종가 제외: {', '.join(r['date'] for r in rejected)} (임의 보간 없음; 최신 유효 종가 사용)")
        for repaired in api_results[p].get('repaired_quotes',[]):
            print(f"  • {p} 공급처 일봉 복구: {repaired['date']} / {repaired['value']:,.4f} / {repaired['method']}")
        t_price = today_live_prices.get(p)
        if t_price:
            price_display = f"{t_price['price']:,.1f}" if isinstance(t_price['price'], (int, float)) else str(t_price['price'])
            print(f"  • {p} 관측일({t_price['date']}) 최근 가격: {price_display} (※ 미확정 가격; 확정 종가와 분리)")
        elif p=='P1' and not calendar.is_session(quote_cutoff.date()):
            print('  • P1 휴장일: 토·일요일/휴일의 새 종가 대신 직전 거래일 자료를 유지합니다.')
        elif not quote:
            print(f"  • {p} 조회일({quote_cutoff.date()}) 장중 값 없음 — 위의 마지막 일봉/최근 거래가격과 구분")

    print("  • 데이터 출처 구분:")
    print("    - IOG 원본 게임 수요: status_raw.txt (게임 내 실제 확정 주문)")
    print("    - 시장 시세: 외부 금융시장 데이터 (수요예측 참고용 관측치)")
    p1_disc = discrepancy_7d.get("P1", {}).get("summary", "")
    p2_disc = discrepancy_7d.get("P2", {}).get("summary", "")
    print(f"    - Investing 대비 표준 시세 차이(최근 7영업일): P1 {p1_disc} / P2 {p2_disc}")
    print("-" * 70)

    return final_observations, source

