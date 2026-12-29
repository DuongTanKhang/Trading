"""Immutable research plans with tick-size-aware protective prices."""
from dataclasses import dataclass, asdict, field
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
    trading_style: str = ""
    style_version: str = ""
    management_policy_version: str = ""
    management_timeframes: tuple = ()
    max_hold_seconds: int = 0
    session_cutoff_msc: int | None = None
    setup_invalidation: float | None = None
    cost_model_id: str = ""
    scalp_variant: str = ""
    entry_confirmation_id: str | None = None
    confirmation_policy_version: str = ""
    original_entry: float | None = None
    revision_of: str | None = None
    revision_no: int = 0
    revision_reason: str = ""
    entry_evidence: dict = field(default_factory=dict)
    daily_target_state: dict = field(default_factory=dict)
    risk_profile_binding: str = ""
    spread_policy_id: str = ""

    def public(self):
        return {k:v for k,v in asdict(self).items() if k!="account_scope"}

def grid(price, tick, up):
    p,t=D(price),D(tick)
    if t<=0:raise ValueError("INVALID_TICK_SIZE")
    return (p/t).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*t

def build_plan(c, *, scope, slot, now, info, bid, ask, target_r=None, setup_active, zone=None, frames=None,
               calendar=None,cost_model_id="",risk_profile_binding="",spread_policy_id=""):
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
    style_fields={}
    if c.trading_style:
        from .trading_styles import get_style_policy, MANAGEMENT_VERSION
        p=get_style_policy(c.trading_style)
        if not calendar or not calendar.session_at(now):raise ValueError("CALENDAR_UNVERIFIED_OR_CLOSED")
        end=calendar.cutoff(now) if not p.overnight_allowed else None
        cutoff=end-60_000 if end else None
        if not p.overnight_allowed and (not cutoff or cutoff<=now):
            raise ValueError("SESSION_CUTOFF_TOO_CLOSE")
        style_fields=dict(trading_style=c.trading_style,style_version=c.style_version,
                          management_policy_version=MANAGEMENT_VERSION,management_timeframes=p.management_tfs,
                          max_hold_seconds=p.max_hold_seconds,session_cutoff_msc=cutoff,
                          setup_invalidation=zone.invalidation_level if zone else c.structural_invalidation,
                          cost_model_id=cost_model_id)
        if c.scalp_variant or c.entry_confirmation_id or c.entry_evidence:
            style_fields.update(scalp_variant=c.scalp_variant,entry_confirmation_id=c.entry_confirmation_id,
                                confirmation_policy_version=c.confirmation_policy_version,
                                original_entry=c.reference_price,entry_evidence=c.entry_evidence)
    parts=("plan",scope,slot,c.id,str(entry),str(stop),str(tp),"dynamic-risk-1")
    if spread_policy_id:parts+=("spread-policy",spread_policy_id,risk_profile_binding)
    uid=stable_id(*parts)
    anchor=next((x for x in c.conditions if x.get("id")=="confirmed_entry_invalidation"),None)
    return TradePlan(uid,c.id,c.setup_id,scope,slot,c.symbol,c.direction,c.context_timeframe,
        c.entry_timeframe,c.strategy_version,"dynamic-risk-1",now,c.expires_at_msc,float(entry),
        float(stop),float(tp),c.structural_invalidation,"ask" if d==1 else "bid",c.source_evidence_ids,
        c.zone_id,c.reaction_id,c.entry_rule_version,c.setup_timeframe,c.entry_bar_msc,
        exit_policy,exit_source,exit_ids,tuple(targets),
        "CONFIRMED_ENTRY_PIVOT_WITH_BUFFER" if anchor else "SETUP_STRUCTURE",
        (anchor["evidence_id"],) if anchor else c.source_evidence_ids,
        "NEAREST_CAUSAL_STRUCTURAL_TARGET" if zone is not None else "LEGACY_R_POLICY",
        risk_profile_binding=risk_profile_binding,spread_policy_id=spread_policy_id,**style_fields)
