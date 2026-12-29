"""Causal multi-timeframe cache. The owning worker supplies the only MT5 reader."""
from dataclasses import dataclass
from . import quad_market as market
from .worker_common import bars_from_rates

ENTRY_TFS = ("M1", "M3", "M5")

@dataclass(frozen=True)
class KnownBar:
    timeframe: str
    opened_at_msc: int
    closed_at_msc: int
    available_at_msc: int
    candle: object
    raw_time_msc: int | None = None
    normalized_time_msc: int | None = None
    source_session: str | None = None
    verification_status: str = "UNVERIFIED"

    def __post_init__(self):
        if self.normalized_time_msc is None:
            object.__setattr__(self,"normalized_time_msc",self.opened_at_msc)


def source_session(calendar, opened):
    if not calendar:return None
    session=calendar.session_containing(opened)
    return f"{session.trading_day}:{session.start_msc}" if session else None

def eligible_closed_bars(bars, as_of_msc):
    return tuple(b for b in bars if b.closed_at_msc <= as_of_msc and b.available_at_msc <= as_of_msc)

class MarketCache:
    def __init__(self):
        self.scope = None
        self.frames = {}

    def reset(self, scope):
        if scope != self.scope:
            self.scope, self.frames = scope, {}

    def refresh(self, scope, frames, now, read, info, calendar=..., time_offset_ms=None,
                allow_unverified_history_gaps=False):
        """read(tf, start, count) runs only on the session owner. D1 is not executable."""
        self.reset((scope,time_offset_ms,allow_unverified_history_gaps))
        result = {}
        def adjacent(a,b,seconds):
            end=a+seconds*1000
            return b==end or bool(b>end and calendar is not ... and calendar and calendar.closed_between(end,b))
        for tf in dict.fromkeys(frames):
            seconds = market.TIMEFRAMES.get(tf)
            if tf in ("D1", "W1"):
                result[tf] = ({"state":"UNVERIFIED_SESSION","bars":()} if calendar is ... else
                              self.calendar_frame(tf, now, read, info, calendar,time_offset_ms))
                continue
            if not seconds:
                result[tf] = {"state": "UNVERIFIED_SESSION", "bars": ()}
                continue
            try:
                rows, bad = market.available_rates(read(tf, 0, 2))
                if bad or len(rows) != 2 or rows[-1]["time"] > now:
                    raise ValueError("FRAME_UNAVAILABLE")
                opening = rows[-1]["time"]
                def usable_pair(a,b):
                    return adjacent(a,b,seconds) or (allow_unverified_history_gaps and b>=a+seconds*1000)
                if not usable_pair(rows[0]["time"],opening) or not opening <= now < opening+seconds*1000:
                    raise ValueError("FRAME_GAP_OR_CLOCK")
                cached = self.frames.get(tf)
                if not cached or cached["opening"] != opening:
                    raw = read(tf, 1, 300)
                    valid, bad = market.available_rates(raw)
                    if bad or len(valid) < 60 or not usable_pair(valid[-1]["time"],opening):
                        raise ValueError("CLOSED_HISTORY_GAP")
                    # Historical session breaks remain visible in source timestamps. Require
                    # a continuous recent window covering every supported entry lookback.
                    recent=valid[-10:]
                    if any(not usable_pair(a["time"],b["time"]) for a,b in zip(recent,recent[1:])):
                        raise ValueError("CLOSED_HISTORY_GAP")
                    gaps=0
                    if allow_unverified_history_gaps:
                        gaps=sum(not adjacent(a["time"],b["time"],seconds) for a,b in zip(valid,valid[1:]))
                        gaps+=int(not adjacent(valid[-1]["time"],opening,seconds))
                    candles = bars_from_rates(raw, info)
                    previous = {b.opened_at_msc:b for b in cached["bars"]} if cached else {}
                    def observed_at(row,candle):
                        old=previous.get(row["time"])
                        return old.available_at_msc if old and old.candle==candle else now
                    known = tuple(KnownBar(tf, b["time"], b["time"]+seconds*1000, observed_at(b,c), c,
                                  b["time"]+time_offset_ms if time_offset_ms is not None else None,
                                  source_session=source_session(calendar,b["time"]) if calendar is not ... else None,
                                  verification_status="OBSERVED_WITH_GAPS" if gaps else
                                  "NATIVE_INTERVAL_VERIFIED" if time_offset_ms is not None else "UNVERIFIED")
                                  for b,c in zip(valid,candles))
                    cached = {"opening": opening, "bars": known, "revision": now,"history_gaps":gaps}
                    self.frames[tf] = cached
                result[tf] = {**cached, "forming": rows[-1], "state": "READY"}
            except Exception as exc:
                self.frames.pop(tf, None)
                code=str(exc) if isinstance(exc,ValueError) else "FRAME_READ_FAILED"
                if code not in ("FRAME_UNAVAILABLE","FRAME_GAP_OR_CLOCK","CLOSED_HISTORY_GAP"):
                    code="FRAME_READ_FAILED"
                result[tf] = {"state": "UNAVAILABLE", "reason":code, "bars": ()}
        return result

    def calendar_frame(self, tf, now, read, info, calendar,time_offset_ms=None):
        """Native daily/weekly bars require explicit dated boundaries, including DST."""
        if not calendar or not calendar.covers(now):
            return {"state": "CALENDAR_UNVERIFIED", "bars": ()}
        try:
            rows, bad = market.available_rates(read(tf, 0, 2))
            if bad or len(rows) != 2:
                raise ValueError()
            opening = rows[-1]["time"]
            if (not any(s <= now < e for (name, s), e in calendar.native_bars.items()
                        if name == tf and s == opening) or opening > now):
                raise ValueError()
            calendar_key=(calendar.source,calendar.known_at_msc,calendar.coverage_end_msc)
            cached=self.frames.get(tf)
            if cached and cached["opening"]==opening and cached.get("calendar_key")==calendar_key:
                return {**cached,"forming":rows[-1],"state":"READY"}
            raw = read(tf, 1, 300)
            valid, bad = market.available_rates(raw)
            if bad or not valid:
                raise ValueError()
            pairs = [(r, calendar.bar_close(tf, r["time"], now)) for r in valid]
            # Only the contiguous suffix with verified boundaries may be used.
            suffix = []
            for row, close in reversed(pairs):
                if not close or (suffix and close > suffix[-1][0]["time"]):
                    break
                suffix.append((row, close))
            suffix.reverse()
            if len(suffix) < 60 or suffix[-1][1] > opening:
                raise ValueError()
            start = len(valid)-len(suffix)
            candles = bars_from_rates(raw, info)[start:]
            bars = tuple(KnownBar(tf, r["time"], close, now, c,
                         r["time"]+time_offset_ms if time_offset_ms is not None else None,
                         source_session=source_session(calendar,r["time"]),
                         verification_status="NATIVE_CALENDAR_VERIFIED" if time_offset_ms is not None else "UNVERIFIED")
                         for (r, close), c in zip(suffix, candles))
            cached={"opening":opening,"bars":bars,"calendar_key":calendar_key}
            self.frames[tf]=cached
            return {**cached,"state":"READY","forming":rows[-1]}
        except (ValueError, TypeError, RuntimeError, KeyError, AttributeError):
            return {"state": "HISTORY_UNVERIFIED", "bars": ()}
