"""Versioned research entry rules. Closed lower bars and observed setup reactions only."""
from dataclasses import dataclass, asdict, field
from statistics import median
from .analysis_trace import stable_id
from .strategy_zones import millis
from .mtf_market import ENTRY_TFS, eligible_closed_bars

ENTRY_VERSION = "mtf-entry-1.0"

@dataclass(frozen=True)
class EntryCandidate:
    id: str
    setup_id: str
    zone_id: str
    strategy: str
    strategy_version: str
    entry_rule_version: str
    symbol: str
    direction: str
    context_timeframe: str
    setup_timeframe: str
    entry_timeframe: str
    known_at_msc: int
    entry_bar_msc: int
    expires_at_msc: int
    reference_price: float
    structural_invalidation: float
    proposed_sl: float
    proposed_tp: float | None
    source_evidence_ids: tuple
    conditions: tuple
    reaction_id: str | None
    closed_signal_id: str | None
    reason: str
    trading_style: str = ""
    style_version: str = ""
    scalp_variant: str = ""
    entry_confirmation_id: str | None = None
    confirmation_policy_version: str = ""
    entry_evidence: dict = field(default_factory=dict)

    def public(self):
        return asdict(self)

def eligible_candidate(c, now, setup_active):
    from math import isfinite
    required = [x for x in c.conditions if x.get("required", True)]
    from .trading_styles import get_style_policy
    try: allowed = get_style_policy(c.trading_style).entry_tfs if c.trading_style else ENTRY_TFS
    except ValueError:return False
    return (setup_active and c.direction in ("BUY","SELL") and c.entry_timeframe in allowed
        and c.known_at_msc <= now < c.expires_at_msc and bool(c.source_evidence_ids)
        and bool(c.strategy_version and c.entry_rule_version and c.reaction_id)
        and all(isfinite(x) and x > 0 for x in (c.reference_price,c.structural_invalidation,c.proposed_sl))
        and (c.reference_price-c.proposed_sl)*(1 if c.direction=="BUY" else -1)>0
        and bool(required) and all(x.get("passed") is True for x in required))

def scan(*, slot, symbol, zone, reaction, frames, config, now, bid, ask):
    """Return one row per entry timeframe, including rejected/waiting decisions."""
    rows = []
    d = 1 if zone and zone.direction == "BUY" else -1
    style = config.get("_style", "")
    for tf in config.get("entry_timeframes", ENTRY_TFS) if style else ENTRY_TFS:
        frame = frames.get(tf, {})
        reason, checks, candidate = "WAIT_SETUP_REACTION", [], None
        if not zone or not reaction or reaction.get("status") not in ("TRIGGERED","CONFIRMED"):
            pass
        elif frame.get("state") != "READY":
            reason = "FRAME_UNAVAILABLE"
        else:
            bars = eligible_closed_bars(frame.get("bars", ()), now)
            lookback = int(config.get("_lookback", 3))
            if len(bars) < lookback+2:
                reason = "INSUFFICIENT_CLOSED_BARS"
            else:
                last = bars[-1]
                c = last.candle
                prior = [b.candle for b in bars[-lookback-1:-1]]
                mr = median(b.high-b.low for b in prior)
                edge = max(b.high for b in prior) if d==1 else min(b.low for b in prior)
                reaction_at = reaction.get("triggered_at_msc") or 0
                after = last.closed_at_msc >= reaction_at and last.available_at_msc <= now
                structural = (c.close-edge)*d > 0
                checks = [{"id":"reaction_known","passed":bool(reaction_at and after),
                           "observed":last.closed_at_msc,"threshold":reaction_at},
                          {"id":"lower_structure_break","passed":structural,"observed":c.close,"threshold":edge}]
                if not style and slot == "wyckoff":
                    phase="SOS / Phase D" if d==1 else "SOW / Phase D"
                    confirmed=any(e.get("kind")==phase and e.get("confirmed_at","")>=zone.known_bar_time
                                  for e in zone.context.get("structure",[]))
                    if config.get("_auto_v2"):
                        checks.append({"id":"confirmed_phase","passed":confirmed,"observed":phase})
                    else:
                        checks.append({"id":"range_recovery","passed":bool(zone.context.get("range_low") or
                                       zone.context.get("pending")),"observed":zone.kind})
                    checks.append({"id":"tick_activity","passed":c.volume >= .7*median(b.volume for b in prior),
                                   "observed":c.volume,"threshold":.7*median(b.volume for b in prior)})
                elif not style and slot == "smc":
                    checks.append({"id":"confirmed_zone","passed":zone.kind in ("FVG","OB") and
                                   not zone.context.get("provisional",False),"observed":zone.kind})
                    checks.append({"id":"displacement","passed":(c.close-c.open)*d >= .7*mr,
                                   "observed":(c.close-c.open)*d,"threshold":.7*mr})
                elif not style and slot == "elliott":
                    from .advanced import confirmed_pivot
                    candles=[b.candle for b in bars[-12:]]
                    pivots=[confirmed_pivot(candles,i,2) for i in range(len(candles))]
                    checks.append({"id":"confirmed_pivot","passed":any(p and p.kind == -d for p in pivots),
                                   "observed":sum(p is not None for p in pivots)})
                    checks.append({"id":"projection_anchors","passed":len(zone.context.get("anchors",[]))==6})
                elif not style and slot == "hybrid":
                    checks.append({"id":"independent_methods","passed":len(set(zone.context.get("methods",[])))>=2,
                                   "observed":zone.context.get("methods",[])})
                if style:
                    confirmation=None
                    if config.get("scalp_variant"):
                        from .scalp_confirmation import confirm_scalp_entry
                        from .scalp_policy import context_allows
                        context_valid=context_allows(config["scalp_variant"],d,
                            config.get("_scalp_context_evidence") or {},zone,frames,now,slot)
                        confirmation=confirm_scalp_entry(scope=config.get("_scope",""),slot=slot,
                            variant=config["scalp_variant"],policy=config["scalp_policy_version"],
                            confirmation=config["scalp_confirmation"],zone=zone,reaction=reaction,
                            frames=frames,entry_tf=tf,setup_tf=config["setup_timeframe"],now=now,
                            direction=zone.direction,context_valid=context_valid,
                            fresh=config.get("_feed_verified") is True)
                        checks.extend(confirmation.checks)
                        checks.append({"id":"scalp_confirmation","passed":confirmation.state=="ANALYSIS_READY",
                                       "observed":confirmation.reason})
                    else:
                        from .style_rules import style_checks
                        checks.extend(style_checks(style,slot,zone,frames,config["setup_timeframe"],tf,now,d,config["_params"]))
                    from .trading_styles import get_style_policy
                    reaction_deadline=reaction_at+get_style_policy(style).reaction_max_age_seconds*1000
                    checks.append({"id":"reaction_latency","passed":bool(reaction_at and reaction_at<=now<reaction_deadline),
                                   "observed":now-reaction_at,"threshold":reaction_deadline-reaction_at})
                entry = ask if d==1 else bid
                sl = zone.invalidation_level
                if config.get("_auto_v2"):
                    # A confirmed pivot after the zone reaction and before the break
                    # invalidates this lower-timeframe hypothesis if breached.
                    from .advanced import confirmed_pivot
                    candles=[b.candle for b in bars]
                    pivots=[p for i in range(4,len(bars)-1) if (p:=confirmed_pivot(candles,i,2))
                            and p.kind==-d and bars[p.index].opened_at_msc>=reaction_at]
                    if pivots:
                        anchor=pivots[-1]
                        buffer=max(float(config.get("_tick_size") or 0),ask-bid)
                        anchored=anchor.price-d*buffer
                        if sl is not None and entry and (anchored-sl)*d>0 and (entry-anchored)*d>0:
                            sl=anchored
                            checks.append({"id":"confirmed_entry_invalidation","passed":True,"observed":sl,
                                           "threshold":anchor.price,"buffer":buffer,
                                           "evidence_id":stable_id("entry-pivot",tf,bars[anchor.index].opened_at_msc)})
                valid_stop = sl is not None and (entry-sl)*d > 0
                checks.append({"id":"structural_stop","passed":valid_stop,"observed":sl})
                reason = "CONDITIONS_PENDING"
                if style and config.get("scalp_variant") and confirmation and confirmation.state!="ANALYSIS_READY":
                    reason=confirmation.reason
                if all(x["passed"] for x in checks) and entry and valid_stop:
                    evidence = tuple(zone.source_event_ids)
                    rid = reaction.get("reaction_id") or reaction.get("id")
                    setup_id = stable_id("style-setup",zone.setup_id,style,config["version"],config["_style_version"]) if style else zone.setup_id
                    if config.get("scalp_variant"):
                        setup_id=stable_id(setup_id,config["scalp_variant"],config["scalp_confirmation"],config["scalp_policy_version"])
                    cid = stable_id("entry",slot,setup_id,zone.id,tf,last.opened_at_msc,config["version"])
                    expires=last.closed_at_msc+__import__(__package__+".quad_market",fromlist=["TIMEFRAMES"]).TIMEFRAMES[tf]*1000
                    if style:expires=min(expires,reaction_deadline)
                    candidate = EntryCandidate(cid,setup_id,zone.id,slot,config["version"],
                        "multi-style-entry-3.0" if style else "mtf-entry-2.0" if config.get("_auto_v2") else ENTRY_VERSION,symbol,zone.direction,config["context_timeframes"][0],
                        config["setup_timeframe"],tf,now,last.opened_at_msc,
                        expires,
                        entry,sl,sl,None,evidence,tuple(checks),rid,reaction.get("closed_signal_id"),"CANDIDATE",
                        style,config.get("_style_version",""),config.get("scalp_variant") or "",
                        confirmation.id if style and config.get("scalp_variant") and confirmation else None,
                        config.get("scalp_policy_version") or "",
                        ({"candidate_id":cid,"setup_id":setup_id,"zone_id":zone.id,"reaction_id":rid,
                          "entry_timeframe":tf,"opened_at_msc":confirmation.bar_times[0],
                          "closed_at_msc":confirmation.bar_times[1],"available_at_msc":confirmation.bar_times[2],
                          "strategy_version":config["version"],"variant":config["scalp_variant"],
                          "policy_version":config["scalp_policy_version"],"confirmation":config["scalp_confirmation"],
                          "setup_signal_id":reaction.get("closed_signal_id"),"triggered_at_msc":reaction_at,
                          "checks":list(confirmation.checks),
                          "source_evidence_ids":list(confirmation.evidence_ids)}
                         if style and config.get("scalp_variant") and confirmation and confirmation.id else {}))
                    reason = "CANDIDATE" if eligible_candidate(candidate,now,True) else "INVALID_CANDIDATE"
                    if reason != "CANDIDATE":
                        candidate = None
        rows.append({"timeframe":tf,"state":("ANALYSIS_READY" if candidate.scalp_variant else "CANDIDATE") if candidate else "WAITING",
                     "reason":reason,"conditions":checks,"candidate":candidate})
    return rows

def select(rows):
    """Prefer the most recently available confirmed break, then M5/M3/M1 as fixed tie-break."""
    candidates=[r["candidate"] for r in rows if r.get("candidate")]
    if candidates and candidates[0].scalp_variant:
        return max(candidates,key=lambda c:(c.entry_evidence.get("closed_at_msc",0),
                   -ENTRY_TFS.index(c.entry_timeframe),c.id))
    if candidates and candidates[0].trading_style:
        from .trading_styles import get_style_policy
        order=get_style_policy(candidates[0].trading_style).entry_tfs
        return min(candidates,key=lambda c:(order.index(c.entry_timeframe),-c.entry_bar_msc))
    return max(candidates,key=lambda c:(c.entry_bar_msc,ENTRY_TFS.index(c.entry_timeframe)),default=None)
