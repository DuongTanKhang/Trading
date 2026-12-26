"""Worker adapter. Failures here never change the closed-bar execution path."""
import logging
import time
from collections import deque
from threading import Condition, Thread
from .strategy_zones import millis
from . import demo_state as state, quad_market as market
from .price_reaction import Observation, ReactionEngine
from .reaction_store import ReactionStore
from .strategy_zones import ReactionScope


class ReactionAdapter:
    def __init__(self, real=False):
        self.store = ReactionStore(state.ROOT / ("reactions-real.sqlite" if real else "reactions.sqlite"))
        self.engine = self.scope = self.cached = None
        self.pending = False
        self.published = None

        self.sequence_base = self.revision_base = 0

    def closed(self, scope, params, point, bars, analysis, opening, new_closed):
        if self.scope != scope:
            if self.engine:
                self.engine.suspend(int(time.time()*1000), "SCOPE_CHANGED")
            self.scope, self.engine, self.cached, self.published = scope, None, None, None
            self.sequence_base = self.revision_base = 0
        if self.cached and self.cached[0] == opening and self.cached[1] == params and self.cached[2] == point:
            return
        if self.cached and self.cached[0] != opening and not new_closed and self.engine:
            self.engine.suspend(int(time.time()*1000), "CLOSED_BAR_GAP")
        if self.engine:
            self.engine.planner.params, self.engine.planner.point = dict(params), point
        self.cached = (opening, params, point, bars, analysis, new_closed)
        self.pending = True

    def update(self, payload):
        if not self.scope or not self.cached:
            return
        opening, params, point, bars, analysis, new_closed = self.cached
        s = self.scope
        if any(payload.get(k) != v for k, v in s.public().items()
               if k in ("slot", "symbol", "timeframe", "stream_id", "stream_epoch", "generation")):
            if self.engine:
                self.engine.suspend(payload.get("worker_published_at_ms", 0), "SCOPE_CHANGED")
            return
        tick = payload.get("tick") or {}
        now = payload.get("worker_published_at_ms") or tick.get("received_at_msc") or 0
        basis = payload.get("price_basis")
        price = tick.get(basis) if basis in ("bid", "last") else None
        valid = (payload.get("market_state") == "LIVE" and payload.get("basis_verified") is True
                 and price is not None and price > 0
                 and payload.get("bar_open_time_msc") == opening
                 and tick.get("source_time_msc") is not None)
        if not valid:
            if self.engine:
                self.engine.suspend(now)
                self.pending = True
                self.publish(payload)
            return
        if self.engine is None:
            self.engine = ReactionEngine(s, params, point, self.store)
            self.pending = True
        if self.pending:
            if new_closed and self.engine.zones:
                self.engine.reconcile_closed_bar(
                    {"time": millis(bars[-1].time),
                     "close": bars[-1].close, "volume": bars[-1].volume}, now, analysis)
            self.engine.refresh_zones(bars, analysis, now)
            self.pending = False
            # A suspended engine may refresh more than once on the same closed bar.
            self.cached = (opening, params, point, bars, analysis, False)
        self.engine.observe(Observation(s, opening, tick["source_time_msc"], tick.get("received_at_msc") or now,
            payload.get("sequence", 0), price, basis, True, True, payload.get("forming_bar") or {}))
        self.engine.update_preview(bars, payload.get("forming_bar"), now)
        if self.engine.feed_state == "INTERRUPTED":
            self.pending = True
        self.publish(payload)

    def publish(self, payload):
        snap = self.engine.snapshot(payload.get("chart_revision"))
        snap["zones_revision"] += self.revision_base
        snap["reaction_sequence"] += self.sequence_base
        key = (snap["zones_revision"], snap["reaction_sequence"], snap["feed_state"], snap["chart_revision"])
        if key != self.published:
            market.write(self.scope.slot, "reactions", {**snap, "account_key": self.scope.account_key,
                         "worker_published_at_ms": int(time.time()*1000)})
            self.published = key

    def safe_closed(self, *args):
        try:self.closed(*args)
        except Exception as exc:self.failed(exc)

    def safe_update(self, payload):
        try:self.update(payload)
        except Exception as exc:self.failed(exc)

    def disconnect(self, at):
        try:
            if self.engine:
                self.engine.suspend(at)
                self.pending = True
                self.publish({"chart_revision": None})
        except Exception as exc:self.failed(exc)

    def failed(self, exc):
        logging.getLogger(__name__).warning("Reaction observer unavailable (%s)", type(exc).__name__)
        if self.scope:
            try:
                rev, seq = (self.published[0], self.published[1]) if self.published else (0, 0)
                self.revision_base, self.sequence_base = rev+1, seq+1
                market.write(self.scope.slot, "reactions", {**self.scope.public(),
                    "account_key": self.scope.account_key, "chart_revision": None,
                    "zones_revision": rev+1, "reaction_sequence": seq+1, "feed_state": "INTERRUPTED",
                    "active_zones": [], "recent_events": []})
            except OSError:pass
        self.engine = None
        self.pending = True
        self.published = None


class AsyncReactionAdapter:
    """Keep journal I/O and research planning off the MT5 execution thread."""
    def __init__(self, real=False, capacity=128):
        self.adapter = ReactionAdapter(real)
        self.capacity = capacity
        self.pending = deque()
        self.condition = Condition()
        self.latest_closed = None
        self.stopping = False
        self.thread = Thread(target=self._run, name="reaction-observer", daemon=True)
        self.thread.start()

    def _enqueue(self, kind, args):
        with self.condition:
            if self.stopping:
                return
            if kind == "closed":
                self.latest_closed = args
            if len(self.pending) >= self.capacity:
                # Preserve the latest closed context, and explicitly break observation continuity.
                self.pending.clear()
                self.pending.append(("disconnect", (int(time.time()*1000),)))
                if self.latest_closed:
                    self.pending.append(("closed", self.latest_closed))
            self.pending.append((kind, args))
            self.condition.notify()

    def safe_closed(self, *args):
        self._enqueue("closed", args)

    def safe_update(self, payload):
        self._enqueue("update", (payload,))

    def disconnect(self, at):
        self._enqueue("disconnect", (at,))

    def close(self):
        with self.condition:
            self.stopping = True
            self.pending.clear()
            self.pending.append(("disconnect", (int(time.time()*1000),)))
            self.pending.append(("stop", ()))
            self.condition.notify()
        self.thread.join(timeout=3)

    def _run(self):
        while True:
            with self.condition:
                while not self.pending:
                    self.condition.wait()
                kind, args = self.pending.popleft()
            if kind == "stop":
                return
            if kind == "closed":
                self.adapter.safe_closed(*args)
            elif kind == "disconnect":
                self.adapter.disconnect(*args)
            else:
                payload = args[0]
                published = payload.get("worker_published_at_ms", 0)
                now = int(time.time()*1000)
                source = (payload.get("tick") or {}).get("source_time_msc")
                max_age = payload.get("max_tick_age_sec", 10)*1000
                if (not published or now-published > 2000 or source is None or
                        not 0 <= now-source <= max_age):
                    self.adapter.disconnect(now)
                else:
                    self.adapter.safe_update(payload)
