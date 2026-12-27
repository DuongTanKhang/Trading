"""Immutable research plans with tick-size-aware protective prices."""
from dataclasses import dataclass, asdict
from decimal import ROUND_FLOOR, ROUND_CEILING
from .position_sizing import D
from .analysis_trace import stable_id
from .entry_engine import eligible_candidate

@dataclass(frozen=True)
class TradePlan:
    id: str
    candidate_id: str
    setup_id: str
    account_scope: str
    slot: str
    symbol: str
    direction: str
    context_timeframe: str
    entry_timeframe: str
    strategy_version: str
    risk_policy_version: str
    created_at_msc: int
    valid_until_msc: int
    expected_entry: float
    stop_loss: float
    take_profit: float
    invalidation_level: float
    price_basis: str
    evidence_ids: tuple
    zone_id: str = ""
    reaction_id: str | None = None
    entry_rule_version: str = ""
    setup_timeframe: str = ""
    entry_bar_msc: int = 0
    exit_policy: str = "legacy-r-1"
    exit_source: str = "FALLBACK_R_POLICY"
    exit_evidence_ids: tuple = ()
    exit_candidates: tuple = ()
    invalidation_source: str = "SETUP_STRUCTURE"
    invalidation_evidence_ids: tuple = ()
    exit_selection_reason: str = "LEGACY_R_POLICY"

    def public(self):
        return {k:v for k,v in asdict(self).items() if k!="account_scope"}

def grid(price, tick, up):
    p,t=D(price),D(tick)
    if t<=0:raise ValueError("INVALID_TICK_SIZE")
    return (p/t).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*t

def build_plan(c, *, scope, slot, now, info, bid, ask, target_r=None, setup_active, zone=None, frames=None):
    if not eligible_candidate(c,now,setup_active):raise ValueError("INVALID_CANDIDATE")
    d=1 if c.direction=="BUY" else -1
    tick=D(info.trade_tick_size)
    entry=D(ask if d==1 else bid)
    if D(bid)<=0 or D(ask)<D(bid):raise ValueError("INVALID_QUOTE")
    # A market quote must be on the broker's price grid.
    if grid(entry,tick,True)!=entry:raise ValueError("QUOTE_OFF_GRID")
    stop=grid(c.structural_invalidation,tick,up=d==-1)
    distance=(entry-stop)*d
    if distance<=0:raise ValueError("INVALID_STOP")
    exit_policy="legacy-r-1";exit_source="FALLBACK_R_POLICY";exit_ids=();targets=()
    if zone is not None and frames is not None:
        from .exit_planner import plan_exit, EXIT_POLICY
        target,targets=plan_exit(c,zone,frames,now)
        if not target:raise ValueError("STRUCTURAL_EXIT_TARGET_UNAVAILABLE")
        tp=grid(target.price,tick,up=d==1)
        exit_policy=EXIT_POLICY;exit_source=target.source;exit_ids=(target.evidence_id,)
    else:
        if target_r is None or D(target_r)<=0:raise ValueError("EXIT_POLICY_REQUIRED")
        tp=grid(entry+d*distance*D(target_r),tick,up=d==1)
    min_dist=max(D(info.trade_stops_level),D(getattr(info,"trade_freeze_level",0)))*D(info.point)
    # Stops are checked against the side used to close the position.
    close_side=D(bid if d==1 else ask)
    if (close_side-stop)*d < min_dist or (tp-close_side)*d < min_dist:
        raise ValueError("INVALID_STOP")
    uid=stable_id("plan",scope,slot,c.id,str(entry),str(stop),str(tp),"dynamic-risk-1")
    anchor=next((x for x in c.conditions if x.get("id")=="confirmed_entry_invalidation"),None)
    return TradePlan(uid,c.id,c.setup_id,scope,slot,c.symbol,c.direction,c.context_timeframe,
        c.entry_timeframe,c.strategy_version,"dynamic-risk-1",now,c.expires_at_msc,float(entry),
        float(stop),float(tp),c.structural_invalidation,"ask" if d==1 else "bid",c.source_evidence_ids,
        c.zone_id,c.reaction_id,c.entry_rule_version,c.setup_timeframe,c.entry_bar_msc,
        exit_policy,exit_source,exit_ids,tuple(targets),
        "CONFIRMED_ENTRY_PIVOT_WITH_BUFFER" if anchor else "SETUP_STRUCTURE",
        (anchor["evidence_id"],) if anchor else c.source_evidence_ids,
        "NEAREST_CAUSAL_STRUCTURAL_TARGET" if zone is not None else "LEGACY_R_POLICY")
