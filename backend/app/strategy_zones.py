"""Causal research zones derived from closed strategy structures."""
from dataclasses import dataclass, field, asdict, replace
from datetime import datetime
from itertools import combinations
from math import isfinite
from statistics import median
from typing import Literal

from .advanced import VERSION, analyze_with_insight, confirmed_pivot, update_pivots, impulse
from .analysis_trace import stable_id

RULE_VERSION = "reaction-1.0"
PROJECTION_VERSION = "fib-research-1.0"
RATIOS = (.382, .618)
BAND_FACTOR = .15
REACTION_BARS = 3
Direction = Literal["BUY", "SELL"]
TERMINAL = frozenset(("INVALIDATED", "EXPIRED", "SUPERSEDED", "INTERRUPTED"))


def millis(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


@dataclass(frozen=True)
class ReactionScope:
    slot: str
    account_key: str
    symbol: str
    timeframe: str
    stream_id: str
    stream_epoch: int
    generation: int
    rule_version: str = RULE_VERSION
    trading_style: str = ""
    research_namespace: str = ""

    def identity(self):
        base = (self.slot, self.account_key, self.symbol, self.timeframe,
                self.stream_id, self.stream_epoch, self.generation, self.rule_version)
        if self.research_namespace:return (*base,self.trading_style,self.research_namespace)
        return (*base, self.trading_style) if self.trading_style else base

    def public(self):
        return {k: v for k, v in asdict(self).items() if k != "account_key"}


@dataclass(frozen=True)
class SignalZone:
    id: str
    strategy: str
    kind: str
    direction: Direction
    low: float
    high: float
    known_bar_time: str
    available_from_msc: int
    source_event_ids: tuple[str, ...]
    setup_id: str
    expires_after_bars: int
    invalidation_level: float | None
    confirmation_level: float | None
    strategy_version: str
    rule_version: str
    params: dict
    context: dict = field(default_factory=dict)
    revision: int = 1

    def __post_init__(self):
        if self.direction not in ("BUY", "SELL") or not all(isfinite(x) for x in (self.low, self.high)):
            raise ValueError("Invalid zone")
        if self.low > self.high or self.expires_after_bars < 1:
            raise ValueError("Invalid zone bounds or expiry")
        if any(x is not None and not isfinite(x) for x in (self.invalidation_level, self.confirmation_level)):
            raise ValueError("Invalid level")

    def public(self):
        return asdict(self)


def retracement_band(start, end, ratios=RATIOS):
    if not all(isfinite(v) for v in (start, end, *ratios)) or not ratios:
        raise ValueError("Invalid projection")
    if start == end:
        return None
    values = [end - (end-start)*r for r in ratios]
    return min(values), max(values)


def intersect_zones(zones):
    if len({z.strategy for z in zones}) < 2 or len({z.direction for z in zones}) != 1:
        return None
    low, high = max(z.low for z in zones), min(z.high for z in zones)
    return (low, high) if low <= high else None


class ZonePlanner:
    """Called on closed-history changes only. Availability is the worker's observation time."""
    def __init__(self, scope, params, point):
        self.scope, self.params, self.point = scope, dict(params), point
        self.activation = 0
        self.structure_points = []

    def plan(self, bars, analysis, observed_msc):
        if len(bars) <= self.params["period"] or not self.point or self.point <= 0:
            return []
        if self.scope.slot == "hybrid":
            # All child analyses use this slot's own bars and parameters.
            children = []
            for strategy in ("wyckoff", "smc", "elliott"):
                child = analyze_with_insight(bars, strategy, self.params)
                children.extend(self._method(strategy, bars, child, observed_msc))
            result = [replace(z, context={**z.context, "hidden": True}) for z in children]
            for a, b in combinations(children, 2):
                overlap = intersect_zones((a, b))
                if not overlap:
                    continue
                zone=self._zone("hybrid", "Method overlap", a.direction, overlap,
                    max(a.known_bar_time, b.known_bar_time), observed_msc, (a.id, b.id), {
                        "members": [a.id, b.id], "methods": [a.strategy, b.strategy],
                        "window_bars": REACTION_BARS, "median_range": max(self.point, a.context["median_range"])
                    })
                # Zone IDs include stream provenance. Setup identity must survive reconnects.
                result.append(replace(zone,setup_id=stable_id("hybrid-setup",sorted((a.setup_id,b.setup_id)))))
            return result
        if self.scope.slot == "elliott":
            self.structure_points = self._wave_structure(analysis)
        return self._method(self.scope.slot, bars, analysis, observed_msc)

    @staticmethod
    def _wave_structure(analysis):
        points, impulse_time = [], None
        for e in analysis.events:
            if e.kind == "Wave 1":
                points, impulse_time = [], e.time
                row = next((r for r in analysis.decisions if r["bar_time"] == e.time), {})
                pivots = row.get("pivots", [])
                if pivots:
                    p = pivots[0]
                    points.append({"label":"Origin","price":p["price"],"occurred_at":p["occurred_at"],
                                   "confirmed_at":p["confirmed_bar_time"]})
            if impulse_time and e.kind in ("Wave 1","Wave 2","Wave 3","Wave 4","Wave 5","Wave A","Wave B","Wave C"):
                points.append({"label":e.kind.replace("Wave ","W") if e.kind[-1].isdigit() else e.kind[-1],
                               "price":e.price,"occurred_at":e.occurred_at,"confirmed_at":e.time})
        return points

    def _zone(self, strategy, kind, direction, bounds, known, at, sources, context):
        low, high = bounds
        setup = stable_id("setup", strategy, sources)
        zid = stable_id("zone", self.scope.identity(), self.activation, strategy, VERSION, self.params,
                        kind, direction, low, high, known, sources, RULE_VERSION)
        invalid = context.get("origin", context.get("sweep_extreme",
                  low if direction == "BUY" else high))
        if "range_low" in context or "liquidity" in kind:
            invalid = (low-.5*context["median_range"] if direction == "BUY" else high+.5*context["median_range"])
        return SignalZone(zid, strategy, kind, direction, low, high, known, at,
            tuple(sources), setup, max(2, self.params["period"]),
            invalid,
            high if direction == "BUY" else low, VERSION, RULE_VERSION,
            dict(self.params), context)

    def _method(self, strategy, bars, analysis, at):
        period = self.params["period"]
        prior = bars[-period:]
        mr = max(self.point, median(b.high-b.low for b in prior))
        lo, hi = min(b.low for b in prior), max(b.high for b in prior)
        width = max(self.point, BAND_FACTOR*mr)
        ctx = {"median_range": mr, "median_tick_volume": median(b.volume for b in prior),
               "band_factor": BAND_FACTOR, "research": True}
        kinds = ({"SC / Phase A","BC / Phase A","AR / Phase B","ST","Spring / Phase C","UT / Phase C",
                  "SOS / Phase D","SOW / Phase D","Phase E breakout","LPS / LPSY candidate"}
                 if strategy == "wyckoff" else {"BOS","CHoCH","EQH","EQL","Liquidity sweep"}
                 if strategy == "smc" else set())
        evidence = [e for e in analysis.events if e.kind in kinds]
        ctx["structure"] = [{"kind":e.kind,"price":e.price,"confirmed_at":e.time,
                             "occurred_at":e.occurred_at} for e in evidence[-4:]]
        last = bars[-1].time
        if strategy == "wyckoff":
            result = []
            for kind, direction, bounds in (
                ("Spring Watch Zone / Lower Trading Range", "BUY", (lo-width, lo+width)),
                ("Upthrust Watch Zone / Upper Trading Range", "SELL", (hi-width, hi+width))):
                low_time=next(b.time for b in prior if b.low==lo)
                high_time=next(b.time for b in prior if b.high==hi)
                source = stable_id("range", low_time, high_time, lo, hi)
                result.append(self._zone(strategy, kind, direction, bounds, last, at, (source,),
                    {**ctx, "range_low": lo, "range_high": hi}))
            pending = None
            for e in analysis.events:
                if e.kind in ("Spring / Phase C", "UT / Phase C"):
                    pending = e
                elif e.kind in ("SOS / Phase D", "SOW / Phase D", "Count invalidated"):
                    pending = None
            if pending and millis(last)-millis(pending.time) <= self.params["confirm"] * self._interval(bars):
                b = next((b for b in reversed(bars) if b.time == pending.time), None)
                later = [x for x in bars if x.time > pending.time]
                if b and not any((x.low < b.low if pending.direction == 1 else x.high > b.high) for x in later):
                    d = pending.direction
                    level, extreme = (b.high, b.low) if d == 1 else (b.low, b.high)
                    result.append(self._zone(strategy, "Pending Spring / UT confirmation",
                        "BUY" if d == 1 else "SELL", (level-width, level+width), pending.time, at,
                        (stable_id("wyckoff-sweep", pending.time, d, extreme),),
                        {**ctx, "range_low":lo,"range_high":hi,"confirmation": level, "sweep_extreme": extreme, "pending": True,
                         "sweep_time": pending.time}))
            return result
        if strategy == "smc":
            active = {}
            swings = {}
            for e in analysis.events:
                if e.kind in ("FVG", "Order block candidate") and e.zone_low is not None:
                    kind = "FVG" if e.kind == "FVG" else "OB"
                    key = (kind, e.direction, e.zone_low, e.zone_high)
                    active[key] = e
                elif e.kind in ("FVG invalidated", "FVG mitigated", "OB invalidated", "OB mitigated"):
                    key = (e.kind.split()[0], e.direction, e.zone_low, e.zone_high)
                    active.pop(key, None)
                elif e.kind in ("Swing high", "Swing low", "EQH", "EQL"):
                    swings[e.kind] = e
            times = {b.time: i for i, b in enumerate(bars)}
            result = []
            for (kind, d, low, high), e in active.items():
                if e.time not in times or len(bars)-1-times[e.time] >= period:
                    continue
                eid = stable_id("smc", e.time, kind, d, low, high, e.occurred_at)
                result.append(self._zone(strategy, kind, "BUY" if d == 1 else "SELL",
                    (low, high), e.time, at, (eid,), {**ctx, "experimental_zone_reaction": "1.0",
                        "occurred_at": e.occurred_at, "provisional": False}))
            for kind, e in swings.items():
                if e.time not in times or len(bars)-1-times[e.time] >= period:
                    continue
                d = "SELL" if kind in ("Swing high", "EQH") else "BUY"
                result.append(self._zone(strategy, kind + " liquidity", d,
                    (e.price-width, e.price+width), e.time, at,
                    (stable_id("swing", kind, e.time, e.occurred_at, e.price),), ctx))
            return result
        if strategy == "elliott":
            # Use the same confirmed pivots and strict impulse predicate as the closed engine.
            pivots, valid = [], None
            for i in range(len(bars)):
                p = confirmed_pivot(bars, i, self.params["confirm"])
                added = update_pivots(pivots, p)
                if valid and (i-valid[2] > period*2 or (bars[i].close-valid[0][0].price)*valid[1] <= 0):
                    valid = None
                if added and len(pivots) >= 6:
                    q = pivots[-6:]
                    d = impulse(q)
                    if d:
                        valid = (list(q), d, i)
            if not valid:
                return []
            q, d, i = valid
            if any(e.kind in ("Zigzag candidate", "Flat candidate", "Count invalidated") and
                   e.time > bars[i].time for e in analysis.events):
                return []
            band = retracement_band(q[0].price, q[-1].price)
            if not band:
                return []
            anchors = [{"price": p.price, "occurred_at": bars[p.index].time,
                        "confirmed_at": bars[p.known].time} for p in q]
            return [self._zone(strategy, "Impulse correction projection", "BUY" if d == 1 else "SELL",
                band, bars[i].time, at, (stable_id("impulse", anchors),),
                {**ctx, "anchors": anchors, "ratios": RATIOS, "projection_version": PROJECTION_VERSION,
                 "origin": q[0].price})]
        return []

    @staticmethod
    def _interval(bars):
        return max(1, millis(bars[-1].time)-millis(bars[-2].time))
