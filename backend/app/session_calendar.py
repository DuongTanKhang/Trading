"""Dated, account-bound broker calendars. Weekly templates cannot prove holidays or DST."""
from dataclasses import dataclass
from bisect import bisect_right
from functools import cached_property
from pathlib import Path
import json
from . import demo_state as state


@dataclass(frozen=True)
class Session:
    trading_day: str
    start_msc: int
    end_msc: int


@dataclass(frozen=True)
class BrokerCalendar:
    source: str
    known_at_msc: int
    coverage_start_msc: int
    coverage_end_msc: int
    sessions: tuple[Session, ...]
    native_bars: dict

    @cached_property
    def session_starts(self):
        return tuple(s.start_msc for s in self.sessions)

    def session_containing(self, stamp):
        i=bisect_right(self.session_starts,stamp)-1
        return self.sessions[i] if i>=0 and stamp<self.sessions[i].end_msc else None

    def covers(self, now):
        return self.known_at_msc <= now and self.coverage_start_msc <= now < self.coverage_end_msc

    def session_at(self, now):
        if not self.covers(now):
            return None
        return self.session_containing(now)

    def cutoff(self, now):
        current = self.session_at(now)
        if not current:
            return None
        return max(s.end_msc for s in self.sessions if s.trading_day == current.trading_day)

    def closed_between(self, start, end):
        if not (self.known_at_msc <= start and self.coverage_start_msc <= start < end <= self.coverage_end_msc):
            return False
        i=bisect_right(self.session_starts,start)-1
        if i>=0 and self.sessions[i].end_msc>start:return False
        return i+1>=len(self.sessions) or self.sessions[i+1].start_msc>=end

    def bar_close(self, timeframe, opened, as_of):
        if not self.covers(as_of):
            return None
        end = self.native_bars.get((timeframe, opened))
        return end if end and opened < end <= as_of else None


def parse_calendar(row, scope, symbol, now):
    """Accept a dated broker schedule with explicit native D1/W1 boundaries and provenance."""
    try:
        if (row["account_key"] != scope or row["symbol"] != symbol or row["verified"] is not True
                or not isinstance(row["source"], str) or not row["source"].strip()):
            return None
        def stamp(x):
            if type(x) is not int or x <= 0:
                raise ValueError()
            return x
        known, start, end = map(stamp, (row["known_at_msc"], row["coverage_start_msc"], row["coverage_end_msc"]))
        if not start < end or known > now:
            return None
        sessions = tuple(sorted((Session(str(s["trading_day"]), stamp(s["start_msc"]), stamp(s["end_msc"]))
                                 for s in row["sessions"]), key=lambda s: s.start_msc))
        if not sessions or any(not s.trading_day or not start <= s.start_msc < s.end_msc <= end for s in sessions):
            return None
        if any(a.end_msc > b.start_msc for a, b in zip(sessions, sessions[1:])):
            return None
        # A trading day cannot reappear after another day, including across midnight.
        days = [s.trading_day for s in sessions]
        if any(days[i] in days[:i-1] and days[i] != days[i-1] for i in range(1, len(days))):
            return None
        native = {}
        for b in row.get("native_bars", []):
            tf, opened, closed = b["timeframe"], stamp(b["open_msc"]), stamp(b["close_msc"])
            if tf not in ("D1", "W1") or not start <= opened < closed <= end or (tf, opened) in native:
                return None
            native[(tf, opened)] = closed
        return BrokerCalendar(row["source"], known, start, end, sessions, native)
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def load_calendar(scope, symbol, now, path=None):
    """Read a local verified, dated broker export. Missing/expired evidence blocks execution."""
    try:
        p = Path(path or state.ROOT / "broker-calendars.json")
        if p.stat().st_size > 32_000_000:
            return None
        rows = json.loads(p.read_text(encoding="utf-8-sig"))
        matches = [parse_calendar(r, scope, symbol, now) for r in rows]
        return next((c for c in matches if c and c.covers(now)), None)
    except (OSError, ValueError, TypeError):
        return None
