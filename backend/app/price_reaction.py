"""Observed-price research only. This module has no MT5 or execution imports."""
from dataclasses import dataclass, asdict, field
from math import isfinite
from statistics import median
import time
from .analysis_trace import stable_id
from .strategy_zones import TERMINAL, ZonePlanner, SignalZone, ReactionScope, REACTION_BARS

ALLOWED = {
    "WATCHING": {"TESTING", "EXPIRED", "SUPERSEDED", "INTERRUPTED", "INVALIDATED"},
    "TESTING": {"TRIGGERED", "INVALIDATED", "EXPIRED", "SUPERSEDED", "INTERRUPTED"},
    "TRIGGERED": {"CONFIRMED", "INVALIDATED", "EXPIRED", "SUPERSEDED", "INTERRUPTED"},
    "CONFIRMED": {"EXPIRED", "INVALIDATED", "SUPERSEDED", "INTERRUPTED"},
}


@dataclass(frozen=True)
class Observation:
    scope: ReactionScope
    bar_open_msc: int
    tick_msc: int
    received_at_msc: int
    sequence: int
    price: float
    price_basis: str
    verified: bool
    fresh: bool
    forming: dict


@dataclass
class Runtime:
    zone: SignalZone
    status: str = "WATCHING"
    first_touch_msc: int | None = None
    touched_bar_msc: int | None = None
    touch_price: float | None = None
    touch_sequence: int | None = None
    triggered_at_msc: int | None = None
    triggered_bar_msc: int | None = None
    ended_at_msc: int | None = None
    observed_low: float | None = None
    observed_high: float | None = None
    swept: bool = False
    sweep_volume: float | None = None
    sweep_bar_msc: int | None = None
    sweep_volume_confirmed: bool = False
    price_basis: str | None = None
    reason_code: str = "ZONE_CREATED"
    conditions: list = field(default_factory=list)
    age_bars: int = 0
    closed_signal_id: str | None = None

    def public(self):
        return {**self.zone.public(), "status": self.status, "first_touch_msc": self.first_touch_msc,
                "touched_bar_msc": self.touched_bar_msc, "touch_price": self.touch_price,
                "touch_sequence": self.touch_sequence, "triggered_at_msc": self.triggered_at_msc,
                "triggered_bar_msc": self.triggered_bar_msc, "ended_at_msc": self.ended_at_msc,
                "reason_code": self.reason_code, "conditions": self.conditions,
                "closed_signal_id": self.closed_signal_id}


def inside(zone, price):
    return zone.low <= price <= zone.high


def crossed_without_sample(zone, previous, price):
    return (previous < zone.low and price > zone.high) or (previous > zone.high and price < zone.low)


def wyckoff_pending_conditions(direction, price, observed_low, observed_high, level, extreme, median_range):
    distance = .15 * median_range
    return [
        {"id": "extreme_holds", "passed": observed_low >= extreme if direction == 1 else observed_high <= extreme,
         "observed": observed_low if direction == 1 else observed_high, "threshold": extreme},
        {"id": "confirmation_level_crossed", "passed": (price-level)*direction > distance,
         "observed": price, "threshold": level + direction*distance},
    ]


class ReactionEngine:
    def __init__(self, scope, params, point, store, max_gap_msc=10000):
        self.scope, self.planner, self.store = scope, ZonePlanner(scope, params, point), store
        self.max_gap_msc = max_gap_msc
        self.zones, self.ended, self.events = {}, set(), []
        self.sequence = self.revision = 0
        self.previous = None
        self.last_bar = None
        self.preview = None
        self.preview_range = None
        self.feed_state = "WAITING"
        now = int(time.time()*1000)
        store.prune(now - 90*24*60*60*1000)
        # A restarted observer cannot attest to the unobserved interval.
        checkpoints = store.checkpoints(scope.account_key, scope.slot)
        checkpoints = [row for row in checkpoints if
            row.get("scope",{}).get("symbol")==scope.symbol and
            row.get("scope",{}).get("timeframe")==scope.timeframe and
            row.get("scope",{}).get("trading_style","")==scope.trading_style and
            row.get("scope",{}).get("research_namespace","")==scope.research_namespace]
        if checkpoints:
            self.planner.activation = now
        for old in checkpoints:
            z = old.get("zone", {})
            if not z:
                continue
            from .strategy_zones import SignalZone
            old_scope = ReactionScope(**old["scope"])
            rt = Runtime(SignalZone(**z), **old.get("runtime", {"status": old["status"]}))
            self._event(rt, "INTERRUPTED", old_scope, now, rt.triggered_bar_msc or rt.touched_bar_msc or 0, None,
                        "OBSERVER_RESTART", [], force=True)

    def _event(self, rt, phase, scope, at, bar, price, reason, conditions, force=False, basis=None, observed_at=None):
        if not force and phase != "WATCHING" and phase not in ALLOWED.get(rt.status, set()):
            return
        rt.status, rt.reason_code, rt.conditions = phase, reason, conditions
        if phase in TERMINAL:
            rt.ended_at_msc = at
        if phase == "TRIGGERED":
            rt.triggered_at_msc, rt.triggered_bar_msc = at, bar
        eid = (stable_id("early", rt.zone.id, rt.zone.direction, bar, scope.rule_version)
               if phase == "TRIGGERED" else stable_id("reaction", rt.zone.id, phase, bar, at, reason, scope.rule_version))
        event = {"id": eid, "zone_id": rt.zone.id, "direction": rt.zone.direction, "phase": phase,
                 "bar_open_msc": bar, "detected_at_msc": at, "reference_price": price,
                 "reason_code": reason, "conditions": conditions, "price_basis": basis,
                 "observed_at_msc": observed_at,
                 "rule_version": scope.rule_version, "closed_signal_id": rt.closed_signal_id,
                 "zone": rt.public()}
        self.store.append(scope, event, {"scope": asdict(scope), "zone": asdict(rt.zone),
                          "runtime": {k:v for k,v in asdict(rt).items() if k != "zone"},
                          "status": phase, "last_msc": at}, phase in TERMINAL)
        if scope == self.scope:
            self.sequence += 1
            self.events = [*self.events[-99:], event]
            self.revision += 1

    def refresh_zones(self, bars, analysis, at):
        from .strategy_zones import millis
        self._bar_interval = max(1, millis(bars[-1].time)-millis(bars[-2].time))
        self.preview_range = max(self.planner.point, median(b.high-b.low for b in bars[-self.planner.params["period"]:]))
        planned = self.planner.plan(bars, analysis, at)
        ids = {z.id for z in planned}
        for zid, rt in list(self.zones.items()):
            if zid not in ids:
                phase, reason = "SUPERSEDED", "STRUCTURE_CHANGED"
                if self.scope.slot == "smc" and rt.zone.kind in ("FVG", "OB"):
                    for e in reversed(analysis.events):
                        if e.kind in (rt.zone.kind+" invalidated", rt.zone.kind+" mitigated") and (
                                e.zone_low, e.zone_high) == (rt.zone.low, rt.zone.high):
                            phase = "INVALIDATED" if e.kind.endswith("invalidated") else "SUPERSEDED"
                            reason = "ZONE_BREACHED" if phase == "INVALIDATED" else "ZONE_MITIGATED"
                            break
                self._event(rt, phase, self.scope, at, self.last_bar or 0, None, reason, [])
                self.ended.add(zid)
                del self.zones[zid]
        for z in planned:
            if z.id in self.zones or z.id in self.ended:
                continue
            rt = Runtime(z)
            self.zones[z.id] = rt
            self._event(rt, "WATCHING", self.scope, at, 0, None, "ZONE_CREATED", [])
        self.revision += 1

    def suspend(self, at, reason="FEED_UNVERIFIED"):
        self.feed_state = "INTERRUPTED"
        self.previous = None
        if self.preview:
            self.preview = None
            self.revision += 1
        for zid, rt in list(self.zones.items()):
            self._event(rt, "INTERRUPTED", self.scope, at, self.last_bar or 0, None, reason, [])
            self.ended.add(zid)
            del self.zones[zid]
        self.planner.activation = max(self.planner.activation, at)

    def _conditions(self, rt, price):
        z, d = rt.zone, 1 if rt.zone.direction == "BUY" else -1
        mr = z.context["median_range"]
        edge = z.high if d == 1 else z.low
        if z.strategy == "wyckoff" and z.context.get("pending"):
            return wyckoff_pending_conditions(d, price, rt.observed_low, rt.observed_high,
                z.context["confirmation"], z.context["sweep_extreme"], mr)
        if z.strategy == "wyckoff" or "liquidity" in z.kind:
            checks = [{"id": "sweep_observed", "passed": rt.swept,
                     "observed": rt.observed_low if d == 1 else rt.observed_high,
                     "threshold": z.context.get("range_low" if d == 1 else "range_high",
                                                 (z.low+z.high)/2)},
                    {"id": "recovery", "passed": (price-edge)*d > 0,
                     "observed": price, "threshold": edge}]
            if z.strategy == "wyckoff":
                volume = z.context.get("median_tick_volume", 0)
                checks.append({"id": "relative_tick_activity", "passed": bool(volume and
                    rt.sweep_volume is not None and rt.sweep_volume >= .7*volume),
                    "observed": rt.sweep_volume, "threshold": .7*volume})
            return checks
        threshold = edge + d*.15*mr
        return [{"id": "observed_touch", "passed": rt.first_touch_msc is not None,
                 "observed": rt.touch_price, "threshold": [z.low, z.high]},
                {"id": "rejection_distance", "passed": (price-threshold)*d > 0,
                 "observed": price, "threshold": threshold}]

    def observe(self, obs):
        if obs.scope != self.scope:
            self.suspend(obs.received_at_msc, "SCOPE_CHANGED")
            return
        if (not obs.verified or not obs.fresh or obs.price_basis not in ("bid", "last")
                or not isfinite(obs.price) or obs.tick_msc < obs.bar_open_msc):
            self.suspend(obs.received_at_msc)
            return
        prev = self.previous
        if prev and (obs.tick_msc <= prev.tick_msc or obs.sequence <= prev.sequence):
            return  # Duplicate or out of order, including ambiguous same-millisecond prices.
        if prev and (obs.tick_msc-prev.tick_msc > self.max_gap_msc or obs.price_basis != prev.price_basis):
            self.suspend(obs.received_at_msc, "OBSERVATION_GAP")
            return
        self.feed_state, self.previous, self.last_bar = "OBSERVED_REALTIME", obs, obs.bar_open_msc
        for zid, rt in list(self.zones.items()):
            z = rt.zone
            if obs.tick_msc <= z.available_from_msc or rt.status == "CONFIRMED":
                continue
            d = 1 if z.direction == "BUY" else -1
            level = z.invalidation_level
            if level is not None and (obs.price-level)*d < 0:
                self._event(rt, "INVALIDATED", self.scope, obs.tick_msc, obs.bar_open_msc, obs.price,
                            "ZONE_BREACHED", [], basis=obs.price_basis, observed_at=obs.received_at_msc)
                self.ended.add(zid); del self.zones[zid]; continue
            if rt.status == "WATCHING":
                if prev and crossed_without_sample(z, prev.price, obs.price):
                    self._event(rt, "WATCHING", self.scope, obs.tick_msc, obs.bar_open_msc, obs.price,
                                "GAP_OR_CROSSING_UNCERTAIN", [], force=True, basis=obs.price_basis,
                                observed_at=obs.received_at_msc)
                if not inside(z, obs.price):
                    continue
                rt.first_touch_msc, rt.touched_bar_msc = obs.tick_msc, obs.bar_open_msc
                rt.touch_price, rt.touch_sequence = obs.price, obs.sequence
                rt.observed_low = rt.observed_high = obs.price
                rt.price_basis = obs.price_basis
                if z.strategy == "wyckoff" or "liquidity" in z.kind:
                    level = z.context.get("range_low" if z.direction == "BUY" else "range_high", (z.low+z.high)/2)
                    rt.swept = obs.price < level if z.direction == "BUY" else obs.price > level
                    if rt.swept:
                        rt.sweep_volume = obs.forming.get("tick_volume")
                        rt.sweep_bar_msc = obs.bar_open_msc
                self._event(rt, "TESTING", self.scope, obs.tick_msc, obs.bar_open_msc, obs.price,
                            "OBSERVED_ZONE_TOUCH", self._conditions(rt, obs.price) if z.strategy != "hybrid" else [],
                            basis=obs.price_basis, observed_at=obs.received_at_msc)
                continue
            rt.observed_low = min(rt.observed_low, obs.price)
            rt.observed_high = max(rt.observed_high, obs.price)
            if z.strategy == "wyckoff" or "liquidity" in z.kind:
                level = z.context.get("range_low" if d == 1 else "range_high", (z.low+z.high)/2)
                swept_now = obs.price < level if d == 1 else obs.price > level
                if swept_now and not rt.swept:
                    rt.sweep_volume = obs.forming.get("tick_volume")
                    rt.sweep_bar_msc = obs.bar_open_msc
                rt.swept |= swept_now
            conditions = self._conditions(rt, obs.price)
            if z.strategy == "hybrid":
                conditions = self._hybrid(rt)
            if [(c["id"], c["passed"]) for c in conditions] != [(c["id"], c["passed"]) for c in rt.conditions]:
                rt.conditions = conditions
                self.revision += 1
            if rt.status == "TESTING" and conditions and all(c["passed"] for c in conditions):
                self._event(rt, "TRIGGERED", self.scope, obs.tick_msc, obs.bar_open_msc, obs.price,
                            "EXPERIMENTAL_REACTION", conditions, basis=obs.price_basis, observed_at=obs.received_at_msc)
            elif rt.status == "TRIGGERED" and not all(c["passed"] for c in conditions):
                self._event(rt, "INVALIDATED", self.scope, obs.tick_msc, obs.bar_open_msc, obs.price,
                            "REACTION_LOST", conditions, basis=obs.price_basis, observed_at=obs.received_at_msc)
                self.ended.add(zid); del self.zones[zid]

    def _hybrid(self, rt):
        members = set(rt.zone.context.get("members", []))
        recent = [x for x in self.zones.values() if x.status in ("TRIGGERED", "CONFIRMED")
                  and x.triggered_bar_msc is not None and self.last_bar is not None
                  and self.last_bar-x.triggered_bar_msc <= REACTION_BARS*self._bar_interval]
        aligned = {x.zone.strategy for x in recent if x.zone.id in members and x.zone.direction == rt.zone.direction}
        opposed = any(x.zone.direction != rt.zone.direction and x.zone.strategy != "hybrid" for x in recent)
        return [{"id": "independent_methods", "passed": len(aligned)>=2, "observed": sorted(aligned), "threshold": 2},
                {"id": "no_opposition", "passed": not opposed, "observed": opposed, "threshold": False}]

    def reconcile_closed_bar(self, bar, at, analysis=None):
        opening = bar["time"]
        for zid, rt in list(self.zones.items()):
            rt.age_bars += 1
            if rt.sweep_bar_msc == opening:
                rt.sweep_volume = bar.get("volume")
                rt.sweep_volume_confirmed = rt.sweep_volume is not None
            if rt.status == "TRIGGERED" and rt.triggered_bar_msc == opening:
                conditions = self._conditions(rt, bar["close"]) if rt.zone.strategy != "hybrid" else self._hybrid(rt)
                if rt.zone.strategy == "wyckoff" and not rt.zone.context.get("pending") and not rt.sweep_volume_confirmed:
                    conditions.append({"id":"relative_tick_activity","passed":False,
                                       "observed":None,"threshold":"closed tick volume required"})
                if all(c["passed"] for c in conditions):
                    rt.closed_signal_id = self._closed_signal(rt, bar, analysis)
                    self._event(rt, "CONFIRMED", self.scope, at, opening, bar["close"],
                                "REACTION_CLOSE_CONFIRMED", conditions, basis=rt.price_basis)
                else:
                    self._event(rt, "INVALIDATED", self.scope, at, opening, bar["close"],
                                "CLOSE_REACTION_LOST", conditions, basis=rt.price_basis)
                    self.ended.add(zid); del self.zones[zid]; continue
            elif rt.status == "TRIGGERED" and rt.triggered_bar_msc != opening:
                self._event(rt, "INTERRUPTED", self.scope, at, opening, None, "CLOSE_NOT_OBSERVED", [])
                self.ended.add(zid); del self.zones[zid]; continue
            if rt.age_bars >= rt.zone.expires_after_bars:
                self._event(rt, "EXPIRED", self.scope, at, opening, None, "OBSERVATION_WINDOW_ENDED", [])
                self.ended.add(zid); del self.zones[zid]

    def _closed_signal(self, rt, bar, analysis):
        if not analysis or not analysis.decisions or len(analysis.states)<2:
            return None
        d = 1 if rt.zone.direction == "BUY" else -1
        if analysis.states[-1] != d or analysis.states[-2] == d:
            return None
        row = analysis.decisions[-1]
        zone = rt.zone
        linked = self._matches(zone, row, d)
        if zone.strategy == "hybrid":
            members = zone.context.get("members", [])
            votes = {v["strategy"]: v for v in row.get("votes", []) if v.get("target") == d}
            matched = set()
            for member in members:
                child = self.zones.get(member)
                if child and child.zone.strategy in votes:
                    decision = votes[child.zone.strategy].get("decision", {})
                    if self._matches(child.zone, decision, d):
                        matched.add(child.zone.strategy)
            linked = len(matched) >= 2
        if not linked:
            return None
        from .advanced import VERSION
        return stable_id("signal", self.scope.account_key, self.scope.slot, VERSION, self.planner.params,
                         self.scope.symbol, self.scope.timeframe, row["bar_time"], d)

    @staticmethod
    def _matches(zone, row, d):
        evidence = row.get("evidence", [])
        if zone.strategy == "wyckoff" and zone.context.get("pending"):
            return any(e.get("time") == zone.context.get("sweep_time") and
                       e.get("kind") in ("Spring / Phase C", "UT / Phase C") and e.get("direction") == d
                       for e in evidence)
        if zone.strategy == "smc" and zone.kind in ("FVG", "OB"):
            kind = "FVG" if zone.kind == "FVG" else "Order block candidate"
            return any(e.get("time") == zone.known_bar_time and e.get("kind") == kind and
                       e.get("direction") == d and e.get("zone_low") == zone.low and
                       e.get("zone_high") == zone.high for e in evidence)
        if zone.strategy == "elliott":
            anchors, pivots = zone.context.get("anchors", []), row.get("pivots", [])
            return (len(anchors) == 6 and len(pivots) == 9 and
                    row.get("trigger") in ("Zigzag candidate", "Flat candidate") and
                    all(a["price"] == p.get("price") and a["occurred_at"] == p.get("occurred_at")
                        for a,p in zip(anchors,pivots[:6])))
        return False

    def update_preview(self, bars, forming, at):
        """A forming FVG is a display-only candidate and cannot trigger a reaction."""
        candidate = None
        if self.scope.slot == "smc" and len(bars) >= 2 and forming:
            first = bars[-2]
            mr = self.preview_range or self.planner.point
            o, h, l, c = (forming.get(k) for k in ("open", "high", "low", "close"))
            if all(isinstance(x, (float, int)) and isfinite(x) for x in (o, h, l, c)) and abs(c-o)>=.7*mr:
                bounds = (first.high, l) if l > first.high else (h, first.low) if h < first.low else None
                if bounds:
                    direction = "BUY" if l > first.high else "SELL"
                    key = stable_id("forming-fvg", self.scope.identity(), first.time, forming.get("time"), direction)
                    if self.preview and self.preview["id"] == key:
                        candidate = {**self.preview, "low": bounds[0], "high": bounds[1]}
                    else:
                        candidate = {"id": key, "strategy": "smc", "kind": "FVG provisional",
                            "direction": direction, "low": bounds[0], "high": bounds[1],
                            "known_bar_time": first.time, "available_from_msc": at,
                            "status": "WATCHING", "reason_code": "PROVISIONAL_FVG",
                            "conditions": [], "rule_version": self.scope.rule_version,
                            "context": {"provisional": True}}
        if candidate != self.preview:
            self.preview = candidate
            self.revision += 1

    def snapshot(self, revision):
        return {**self.scope.public(), "chart_revision": revision, "zones_revision": self.revision,
                "reaction_sequence": self.sequence, "feed_state": self.feed_state,
                "structure_points": self.planner.structure_points,
                "active_zones": [r.public() for r in self.zones.values() if not r.zone.context.get("hidden")]
                                + ([self.preview] if self.preview else []),
                "recent_events": [e for e in self.events if not e["zone"]["context"].get("hidden")]}
