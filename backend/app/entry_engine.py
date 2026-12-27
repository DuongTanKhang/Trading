"""Versioned research entry rules. Closed lower bars and observed setup reactions only."""
from dataclasses import dataclass, asdict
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

    def public(self):
        return asdict(self)

def eligible_candidate(c, now, setup_active):
    from math import isfinite
    required = [x for x in c.conditions if x.get("required", True)]
    return (setup_active and c.direction in ("BUY","SELL") and c.entry_timeframe in ENTRY_TFS
        and c.known_at_msc <= now < c.expires_at_msc and bool(c.source_evidence_ids)
        and bool(c.strategy_version and c.entry_rule_version and c.reaction_id)
        and all(isfinite(x) and x > 0 for x in (c.reference_price,c.structural_invalidation,c.proposed_sl))
        and (c.reference_price-c.proposed_sl)*(1 if c.direction=="BUY" else -1)>0
        and bool(required) and all(x.get("passed") is True for x in required))

def scan(*, slot, symbol, zone, reaction, frames, config, now, bid, ask):
    """Return one row per entry timeframe, including rejected/waiting decisions."""
    rows = []
    d = 1 if zone and zone.direction == "BUY" else -1
    for tf in ENTRY_TFS:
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
                if slot == "wyckoff":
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
                elif slot == "smc":
                    checks.append({"id":"confirmed_zone","passed":zone.kind in ("FVG","OB") and
                                   not zone.context.get("provisional",False),"observed":zone.kind})
                    checks.append({"id":"displacement","passed":(c.close-c.open)*d >= .7*mr,
                                   "observed":(c.close-c.open)*d,"threshold":.7*mr})
                elif slot == "elliott":
                    from .advanced import confirmed_pivot
                    candles=[b.candle for b in bars[-12:]]
                    pivots=[confirmed_pivot(candles,i,2) for i in range(len(candles))]
                    checks.append({"id":"confirmed_pivot","passed":any(p and p.kind == -d for p in pivots),
                                   "observed":sum(p is not None for p in pivots)})
                    checks.append({"id":"projection_anchors","passed":len(zone.context.get("anchors",[]))==6})
                elif slot == "hybrid":
                    checks.append({"id":"independent_methods","passed":len(set(zone.context.get("methods",[])))>=2,
                                   "observed":zone.context.get("methods",[])})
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
                if all(x["passed"] for x in checks) and entry and valid_stop:
                    evidence = tuple(zone.source_event_ids)
                    rid = reaction.get("reaction_id") or reaction.get("id")
                    cid = stable_id("entry",slot,zone.setup_id,zone.id,tf,last.opened_at_msc,config["version"])
                    candidate = EntryCandidate(cid,zone.setup_id,zone.id,slot,config["version"],
                        "mtf-entry-2.0" if config.get("_auto_v2") else ENTRY_VERSION,symbol,zone.direction,config["context_timeframes"][0],
                        config["setup_timeframe"],tf,now,last.opened_at_msc,
                        last.closed_at_msc + __import__(__package__+".quad_market",fromlist=["TIMEFRAMES"]).TIMEFRAMES[tf]*1000,
                        entry,sl,sl,None,evidence,tuple(checks),rid,reaction.get("closed_signal_id"),"CANDIDATE")
                    reason = "CANDIDATE" if eligible_candidate(candidate,now,True) else "INVALID_CANDIDATE"
                    if reason != "CANDIDATE":
                        candidate = None
        rows.append({"timeframe":tf,"state":"CANDIDATE" if candidate else "WAITING",
                     "reason":reason,"conditions":checks,"candidate":candidate})
    return rows

def select(rows):
    """Prefer the most recently available confirmed break, then M5/M3/M1 as fixed tie-break."""
    candidates=[r["candidate"] for r in rows if r.get("candidate")]
    return max(candidates,key=lambda c:(c.entry_bar_msc,ENTRY_TFS.index(c.entry_timeframe)),default=None)
