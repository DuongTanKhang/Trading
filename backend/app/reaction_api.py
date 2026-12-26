"""Account-scoped, read-only reaction snapshots and journal."""
from fastapi import APIRouter, Query, HTTPException
from . import quad_market as market
from .signal_api import scope, signal_path
from .reaction_store import ReactionStore

router = APIRouter()


def current(slot, view=None, key=None):
    if view is None:
        key, view = scope(slot)
    if not key or not view.get("connected"):
        return None
    raw = market.read(slot, "reactions", {}) or {}
    if raw.get("account_key") != key or any(raw.get(k) != view.get(k) for k in
            ("symbol", "timeframe", "stream_id", "stream_epoch", "generation")):
        return None
    from .main import selection_stable
    if not selection_stable(slot, view.get("generation")):
        return None
    return {k: v for k, v in raw.items() if k != "account_key"}


def update(old, new):
    if not new:
        return None if old is None else {"type": "reaction_update", "data": None}
    fence = ("slot", "symbol", "timeframe", "stream_id", "stream_epoch", "generation")
    if not old or any(old.get(k) != new.get(k) for k in fence):
        return {"type": "reaction_update", "snapshot": True, "data": new}
    if old == new:
        return None
    before = {z["id"]: z for z in old["active_zones"]}
    after = {z["id"]: z for z in new["active_zones"]}
    seen = {e["id"] for e in old["recent_events"]}
    return {"type": "reaction_update", "snapshot": False, "data": {
        **{k: new.get(k) for k in (*fence, "chart_revision", "zones_revision", "reaction_sequence", "feed_state",
                                  "worker_published_at_ms")},
        "base_sequence": old["reaction_sequence"], "base_revision": old["zones_revision"],
        "structure_points": new.get("structure_points", []),
        "zones": [z for k, z in after.items() if before.get(k) != z],
        "removed": [k for k in before if k not in after],
        "events": [e for e in new["recent_events"] if e["id"] not in seen]}}


@router.get("/api/demo/{slot}/reactions")
def reactions(slot: str):
    return current(slot)


@router.get("/api/demo/{slot}/reactions/history")
def history(slot: str, limit: int = Query(50, ge=1, le=200), cursor: int = Query(0, ge=0),
            symbol: str = Query("", max_length=128), timeframe: str = Query("", max_length=8)):
    key, view = scope(slot)
    symbol, timeframe = symbol or view.get("symbol"), timeframe or view.get("timeframe")
    if timeframe and timeframe not in market.TIMEFRAMES:
        raise HTTPException(422, "Unsupported timeframe")
    if not key or not symbol or not timeframe:
        return {"rows": [], "next_cursor": None}
    base = signal_path(slot)
    path = base.with_name("reactions-real.sqlite" if base.name == "signals-real.sqlite" else "reactions.sqlite")
    if not path.exists():
        return {"rows": [], "next_cursor": None}
    return ReactionStore(path).page(key, slot, symbol, timeframe, limit, cursor)
