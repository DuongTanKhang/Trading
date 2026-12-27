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

def eligible_closed_bars(bars, as_of_msc):
    return tuple(b for b in bars if b.closed_at_msc <= as_of_msc and b.available_at_msc <= as_of_msc)

class MarketCache:
    def __init__(self):
        self.scope = None
        self.frames = {}

    def reset(self, scope):
        if scope != self.scope:
            self.scope, self.frames = scope, {}

    def refresh(self, scope, frames, now, read, info):
        """read(tf, start, count) runs only on the session owner. D1 is not executable."""
        self.reset(scope)
        result = {}
        for tf in dict.fromkeys(frames):
            seconds = market.TIMEFRAMES.get(tf)
            if not seconds:
                result[tf] = {"state": "UNVERIFIED_SESSION", "bars": ()}
                continue
            try:
                rows, bad = market.available_rates(read(tf, 0, 2))
                if bad or len(rows) != 2 or rows[-1]["time"] > now:
                    raise ValueError("FRAME_UNAVAILABLE")
                opening = rows[-1]["time"]
                if rows[1]["time"]-rows[0]["time"] != seconds*1000 or not opening <= now < opening+seconds*1000:
                    raise ValueError("FRAME_GAP_OR_CLOCK")
                cached = self.frames.get(tf)
                if not cached or cached["opening"] != opening:
                    raw = read(tf, 1, 300)
                    valid, bad = market.available_rates(raw)
                    if bad or len(valid) < 60 or valid[-1]["time"]+seconds*1000 != opening:
                        raise ValueError("CLOSED_HISTORY_GAP")
                    # Historical session breaks remain visible in source timestamps. Require
                    # a continuous recent window covering every supported entry lookback.
                    recent=valid[-10:]
                    if any(b["time"]-a["time"] != seconds*1000 for a,b in zip(recent,recent[1:])):
                        raise ValueError("CLOSED_HISTORY_GAP")
                    candles = bars_from_rates(raw, info)
                    known = tuple(KnownBar(tf, b["time"], b["time"]+seconds*1000, now, c)
                                  for b,c in zip(valid,candles))
                    cached = {"opening": opening, "bars": known, "revision": now}
                    self.frames[tf] = cached
                result[tf] = {**cached, "forming": rows[-1], "state": "READY"}
            except Exception:
                self.frames.pop(tf, None)
                result[tf] = {"state": "UNAVAILABLE", "bars": ()}
        return result
