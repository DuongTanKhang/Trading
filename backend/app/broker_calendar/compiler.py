"""Compile only explicitly published dates against native weekly sessions."""
from datetime import date, datetime, time, timedelta, timezone
import calendar
from .models import Window
from .providers.hfm import RULE

DAY = 86400


def intersect(a, b):
    lo, hi = max(a.start, b.start), min(a.end, b.end)
    return Window(lo, hi) if lo < hi else None


def subtract(a, b):
    overlap = intersect(a, b)
    if not overlap:
        return [a]
    return ([Window(a.start, overlap.start)] if a.start < overlap.start else []) + (
        [Window(overlap.end, a.end)] if overlap.end < a.end else [])


def mt5_weekday(day):
    return (day.weekday() + 1) % 7


def last_sunday(year, month):
    d = date(year, month, calendar.monthrange(year, month)[1])
    return d - timedelta(days=(d.weekday() + 1) % 7)


def server_offset(day):
    """HFM publishes transition Sundays, without an exact transition instant."""
    march, october = last_sunday(day.year, 3), last_sunday(day.year, 10)
    if day in (march, october):
        return None
    return 3*3600 if march < day < october else 2*3600


def wall_ms(day, seconds, offset):
    if type(seconds) is not int or not 0 <= seconds <= 2*DAY or abs(offset) > 14*3600:
        raise ValueError("INVALID_SESSION_SECONDS")
    midnight = datetime.combine(day, time.min, timezone.utc)
    return int(midnight.timestamp()*1000) + (seconds-offset)*1000


def weekly_rows(rows):
    result = []
    for row in rows:
        day, start, end = (row[k] for k in ("weekday", "from_raw", "to_raw"))
        if (any(type(v) is not int for v in (day, start, end)) or not 0 <= day < 7
                or not 0 <= start < DAY or not 0 <= end <= 2*DAY or start == end):
            raise ValueError("AMBIGUOUS_NATIVE_SESSION")
        if end < start:
            end += DAY
        if end <= start or end-start > DAY:
            raise ValueError("INVALID_NATIVE_SESSION")
        result.append((day, start, end))
    return sorted(set(result))


def windows_for_day(rows, day):
    out = []
    for origin in (day-timedelta(days=1), day, day+timedelta(days=1)):
        offset = server_offset(origin)
        if offset is None:
            continue
        for weekday, start, end in rows:
            if weekday == mt5_weekday(origin):
                out.append(Window(wall_ms(origin, start, offset), wall_ms(origin, end, offset)))
    return out


def split_server_days(window):
    """Label UTC pieces by server wall date without treating it as the account risk day."""
    cursor = window.start
    while cursor < window.end:
        utc_day = datetime.fromtimestamp(cursor/1000, timezone.utc).date()
        offset = server_offset(utc_day)
        if offset is None:
            raise ValueError("DST_TRANSITION_UNVERIFIED")
        day = datetime.fromtimestamp(cursor/1000+offset, timezone.utc).date()
        end = min(window.end, wall_ms(day+timedelta(days=1), 0, offset))
        if end <= cursor:
            raise ValueError("INVALID_SERVER_DAY")
        yield day.isoformat(), Window(cursor, end)
        cursor = end


def compile_calendar(template, overrides, published_offset, maintenance):
    """No inferred coverage between published dates. Quote and trade remain separate."""
    trade, quote = weekly_rows(template["trade"]), weekly_rows(template["quote"])
    if not trade or not quote or not overrides:
        raise ValueError("COVERAGE_INCOMPLETE")
    sessions, quotes, coverage, restrictions, skipped = [], [], [], [], []
    for override in sorted(overrides, key=lambda o: o.day):
        day = date.fromisoformat(override.day)
        start = wall_ms(day, 0, published_offset)
        end = wall_ms(day, DAY, published_offset)
        # A transition in either the published or adjoining server day needs new evidence.
        if any(server_offset(day+timedelta(days=i)) is None for i in (-1, 0, 1)):
            skipped.append(day.isoformat())
            continue
        window = Window(start, end)
        if override.action == "CLOSED":
            coverage.append([start, end])
            continue
        if override.action not in ("NO_CHANGE", "EARLY_CLOSE", "LATE_OPEN"):
            raise ValueError("UNSUPPORTED_OVERRIDE")
        lo, hi = start, end
        if override.action == "EARLY_CLOSE":
            hi = wall_ms(day, override.wall_seconds, published_offset)
        if override.action == "LATE_OPEN":
            lo = wall_ms(day, override.wall_seconds, published_offset)
        if not start <= lo < hi <= end:
            raise ValueError("INVALID_OVERRIDE")
        allowed = Window(lo, hi)
        def clipped(rows):
            parts = [p for w in windows_for_day(rows, day)
                     if (p := intersect(w, allowed)) is not None]
            return sorted(parts)
        trade_parts, quote_parts = clipped(trade), clipped(quote)
        # Maintenance descriptions are uncertainty, not a confirmed market closure.
        if maintenance:
            for delta in (-1, 0, 1):
                server_day = day+timedelta(days=delta)
                offset = server_offset(server_day)
                if offset is None or mt5_weekday(server_day) != 0:
                    continue
                for a, b in maintenance:
                    block = intersect(Window(wall_ms(server_day, a, offset),
                                             wall_ms(server_day, b, offset)), window)
                    if block:
                        restrictions.append([block.start, block.end, "MAINTENANCE_RESTRICTED"])
                        trade_parts = [p for w in trade_parts for p in subtract(w, block)]
        for parts, target in ((trade_parts, sessions), (quote_parts, quotes)):
            merged = []
            for w in sorted(parts):
                if merged and w.start <= merged[-1].end:
                    merged[-1] = Window(merged[-1].start, max(merged[-1].end, w.end))
                else:
                    merged.append(w)
            for w in merged:
                target.extend({"trading_day": server_day, "start_msc": part.start, "end_msc": part.end}
                              for server_day, part in split_server_days(w))
        coverage.append([start, end])
    def merge_adjacent(rows):
        result = []
        for row in sorted(rows, key=lambda r:r["start_msc"]):
            if (result and result[-1]["trading_day"] == row["trading_day"] and
                    result[-1]["end_msc"] == row["start_msc"]):
                result[-1]["end_msc"] = row["end_msc"]
            else:
                result.append(dict(row))
        return result
    return {"sessions": merge_adjacent(sessions), "quote_sessions": merge_adjacent(quotes), "coverage": coverage,
            "restrictions": restrictions, "uncovered_transition_dates": skipped,
            "timezone_rule": RULE, "native_bars": []}


def regular_research(template, overrides, published_offset, maintenance, now, sources, standing):
    """Provisional display only. Never returned as execution coverage."""
    from .models import HolidayOverride
    if not standing:
        return []
    utc_day=datetime.fromtimestamp(now/1000,timezone.utc).date()
    offset=server_offset(utc_day)
    if offset is None:return []
    first=datetime.fromtimestamp(now/1000+offset,timezone.utc).date()
    explicit={o.day:o for o in overrides}
    result=[]
    for delta in range(7):
        day=first+timedelta(days=delta)
        off=server_offset(day)
        if off is None:continue
        row=explicit.get(day.isoformat())
        # Published overrides retain their published timezone and are compiled separately.
        if row and off!=published_offset:continue
        candidate=row or HolidayOverride(day.isoformat(),"NO_CHANGE")
        compiled=compile_calendar(template,[candidate],off,maintenance)
        result.append({"day":day.isoformat(),"grade":"DATED_OVERRIDE_EVIDENCE" if row else
            "REGULAR_SESSION_PROPOSAL","execution_qualified":False,
            "reason":None if row else "INCOMPLETE_EXCEPTION_COVERAGE",
            "sessions":compiled["sessions"],"quote_sessions":compiled["quote_sessions"],
            "restrictions":compiled["restrictions"],"source_hashes":list(sources)})
    return result
