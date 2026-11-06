"""KST clock and Sunday-to-Saturday planning context; no market calendar assumptions."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo


KST = ZoneInfo("Asia/Seoul")


def parse_date(value: str) -> date:
    """Read an explicit YYYY-MM-DD date, rather than guessing a locale."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"YYYY-MM-DD 날짜가 필요합니다: {value!r}")
    return date.fromisoformat(value)


def parse_as_of(value: str | datetime | None = None) -> datetime:
    """Normalize an ISO timestamp to KST; an omitted offset explicitly means KST."""
    if value is None:
        return datetime.now(KST)
    if isinstance(value, str):
        if "T" not in value and " " not in value:
            raise ValueError("기준시각은 날짜와 시간을 포함해야 합니다 (예: 2026-11-04T18:00:00+09:00).")
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValueError("기준시각은 ISO 날짜·시간이어야 합니다.")
    if value.tzinfo is None:
        value = value.replace(tzinfo=KST)
    return value.astimezone(KST)


def week_bounds(reference: date, *, next_week: bool = False) -> tuple[date, date]:
    """Return calendar week boundaries without inferring trading or production days."""
    start = reference - timedelta(days=(reference.weekday() + 1) % 7)
    if next_week:
        start += timedelta(days=7)
    return start, start + timedelta(days=6)


@dataclass(frozen=True)
class RunContext:
    as_of: datetime
    game_date: date
    plan_start: date
    plan_end: date
    endgame_date: date

    def to_dict(self) -> dict:
        return {
            "timezone": "Asia/Seoul",
            "as_of": self.as_of.isoformat(),
            "game_date": self.game_date.isoformat(),
            "plan_start": self.plan_start.isoformat(),
            "plan_end": self.plan_end.isoformat(),
            "endgame_date": self.endgame_date.isoformat(),
            "plan_exceeds_endgame": self.plan_end > self.endgame_date,
            "endgame_inclusion_and_settlement": "unverified",
            "planning_calendar": "sunday_to_saturday; not clipped to unverified endgame rules",
        }


def build_context(
    *,
    as_of: str | datetime | None = None,
    game_date: date | None = None,
    endgame_date: date,
    next_week: bool = True,
) -> RunContext:
    timestamp = parse_as_of(as_of)
    reference = game_date if game_date is not None else timestamp.date()
    start, end = week_bounds(reference, next_week=next_week)
    return RunContext(timestamp, reference, start, end, endgame_date)


class MarketCalendar:
    """XKRX helper with explicit source/coverage; weekday fallback is scenario-only."""
    def __init__(self, start, end, *, holidays=(), schedule=None, as_of=None):
        self.start, self.end = start, end
        self.holidays = set(holidays)
        self.schedule = schedule
        self.exchange = None
        self.verified = False
        self.reason = None
        self.source = 'weekday_fallback'
        if schedule is not None:
            if parse_date(schedule['start']) > start or parse_date(schedule['end']) < end:
                raise ValueError('명시적 달력의 범위가 부족합니다')
            if not schedule.get('source') or 'known_at' not in schedule:
                raise ValueError('달력 source/known_at 필요')
            if as_of is not None and parse_as_of(schedule['known_at']) > parse_as_of(as_of):
                raise ValueError('as-of 이후 알려진 달력')
            self.sessions = {parse_date(k): parse_as_of(v) for k, v in schedule['sessions'].items()}
            for day, close in self.sessions.items():
                if close.date() != day or day.weekday() >= 5:
                    raise ValueError('잘못된 KRX 세션/종가 시각')
            self.source = schedule['source']
            if type(schedule.get('verified', False)) is not bool:
                raise ValueError('달력 verified는 불리언이어야 합니다')
            self.verified = schedule.get('verified', False)
            return
        try:
            import exchange_calendars as xc
            self.exchange = xc.get_calendar('XKRX', start=start.isoformat(), end=end.isoformat())
            self.session_dates = frozenset(stamp.date() for stamp in self.exchange.sessions)
            self.source = f'exchange_calendars/{xc.__version__}/XKRX'
            self.reason = '최신 달력; 과거 공지 vintage/공식 게임 대조는 미검증'
        except (ImportError, ValueError, OverflowError) as exc:
            self.reason = f'XKRX 사용 불가: {exc}; 평일 가정 시나리오'

    def is_session(self, day):
        day = parse_date(day) if isinstance(day, str) else day
        if day < self.start or day > self.end:
            raise ValueError(f'달력 범위 밖: {day}')
        if day in self.holidays:
            return False
        if self.schedule is not None:
            return day in self.sessions
        if self.exchange is not None:
            # Requested coverage can begin/end on a holiday outside the first/last session.
            return day in self.session_dates
        return day.weekday() < 5

    def close(self, day):
        day = parse_date(day) if isinstance(day, str) else day
        if not self.is_session(day):
            return None
        if self.schedule is not None:
            return self.sessions[day]
        if self.exchange is not None:
            return self.exchange.session_close(day.isoformat()).to_pydatetime().astimezone(KST)
        return datetime(day.year, day.month, day.day, 15, 30, tzinfo=KST)

    def to_dict(self):
        return {'source': self.source, 'verified': self.verified, 'reason': self.reason,
                'start': str(self.start), 'end': str(self.end), 'additional_holidays': sorted(map(str, self.holidays))}


def date_range(start, end):
    return [start + timedelta(days=i) for i in range(max(0, (end-start).days+1))]
