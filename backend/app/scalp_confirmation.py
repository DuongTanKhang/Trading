"""Causal evidence for opt-in scalp research. Confirmation never authorizes execution."""
from dataclasses import dataclass
from statistics import median
from .analysis_trace import stable_id
from .mtf_market import eligible_closed_bars
from .scalp_policy import scalp_policy


@dataclass(frozen=True)
class ScalpConfirmation:
    state: str
    reason: str
    id: str | None = None
    evidence_ids: tuple = ()
    checks: tuple = ()
    bar_times: tuple = ()


def confirm_scalp_entry(*, scope, slot, variant, policy, confirmation, zone, reaction,
                        frames, entry_tf, setup_tf, now, direction, context_valid, fresh):
    p = scalp_policy(variant)
    def wait(reason):
        return ScalpConfirmation("WAIT", reason)
    if policy != p.version or confirmation not in ("SETUP_CLOSE_REQUIRED", "LOWER_TF_CONFIRMATION"):
        return wait("SCALP_POLICY_MISMATCH")
    if not fresh or not context_valid:
        return wait("STALE_OR_CONTEXT_UNVERIFIED")
    if not zone or not reaction or reaction.get("status") not in ("TRIGGERED", "CONFIRMED"):
        return wait("WAIT_SETUP_REACTION")
    at = reaction.get("triggered_at_msc")
    if not at or not zone.available_from_msc <= at <= now:
        return wait("CAUSAL_ORDER_INVALID")
    if confirmation == "SETUP_CLOSE_REQUIRED" and not reaction.get("closed_signal_id"):
        return wait("WAIT_SETUP_CLOSE")
    frame = frames.get(entry_tf, {})
    bars = eligible_closed_bars(frame.get("bars", ()), now)
    if frame.get("state") != "READY" or len(bars) < 6 or entry_tf not in p.entry_tfs:
        return wait("ENTRY_HISTORY_UNAVAILABLE")
    last = bars[-1]
    from .quad_market import TIMEFRAMES
    interval = TIMEFRAMES[entry_tf] * 1000
    recent = bars[-5:]
    if (now >= last.closed_at_msc + interval or last.closed_at_msc < at or
        any(b.opened_at_msc-a.opened_at_msc != interval for a,b in zip(recent,recent[1:]))):
        return wait("ENTRY_EXPIRED_OR_GAP")
    prior = [b.candle for b in bars[-5:-1]]
    c = last.candle
    width = median(b.high-b.low for b in prior)
    d = 1 if direction == "BUY" else -1
    edge = max(b.high for b in prior) if d == 1 else min(b.low for b in prior)
    checks = [{"id":"lower_structure_break","passed":(c.close-edge)*d > 0,"observed":c.close,"threshold":edge},
              {"id":"lower_displacement","passed":width > 0 and (c.close-c.open)*d >= .7*width,
               "observed":(c.close-c.open)*d,"threshold":.7*width}]
    extra=[]
    setup = eligible_closed_bars(frames.get(setup_tf, {}).get("bars", ()), min(now, at))
    if slot == "wyckoff" or variant == "RANGE_REVERSAL_SCALP":
        # Range must already be observable before the reaction.
        window = [b.candle for b in setup[-10:]]
        if len(window) < 10:
            return wait("RANGE_HISTORY_UNAVAILABLE")
        lo, hi = min(b.low for b in window), max(b.high for b in window)
        swept = any((b.candle.low < lo and b.candle.close > lo) if d == 1 else
                    (b.candle.high > hi and b.candle.close < hi) for b in recent
                    if b.closed_at_msc >= at)
        checks.append({"id":"range_sweep_recovery","passed":lo < c.close < hi and swept,
                       "observed":c.close,"threshold":{"low":lo,"high":hi},"sweep":swept})
        if slot == "wyckoff":
            checks.append({"id":"tick_activity_proxy","passed":c.volume >= median(b.volume for b in prior)})
    if slot == "smc":
        from .advanced import confirmed_pivot
        checks.append({"id":"confirmed_zone","passed":zone.kind in ("FVG","OB") and
                       not zone.context.get("provisional", False)})
        candles=[b.candle for b in bars]
        pivots=[p for i in range(4,len(candles)-1) if (p:=confirmed_pivot(candles,i,2)) and p.kind==d]
        pivot=pivots[-1] if pivots else None
        broke=bool(pivot and (c.close-pivot.price)*d>0 and (candles[-2].close-pivot.price)*d<=0)
        if broke:
            extra.append(stable_id("scalp-mss",entry_tf,bars[pivot.index].opened_at_msc,
                                   bars[pivot.known].available_at_msc,last.opened_at_msc))
        checks.append({"id":"confirmed_local_mss","passed":broke,"evidence_id":extra[-1] if extra else None,
                       "observed":c.close,"threshold":pivot.price if pivot else None})
    elif slot == "elliott":
        from .style_rules import wave_direction
        checks.append({"id":"confirmed_wave","passed":len(zone.context.get("anchors", ())) == 6 and
                       wave_direction(tuple(b.candle for b in setup), 2) == d})
    elif slot == "hybrid":
        from .style_rules import method_votes
        votes = method_votes(tuple(b.candle for b in setup), tuple(sorted(zone.params.items()))) if setup else {}
        members = set(zone.context.get("methods", ()))
        checks.append({"id":"hybrid_agreement","passed":sum(votes.get(m)==d for m in members)>=2
                       and -d not in votes.values()})
    if not all(x["passed"] for x in checks):
        return ScalpConfirmation("WAIT","METHOD_EVIDENCE_PENDING",checks=tuple(checks))
    evidence = (*zone.source_event_ids,*extra)
    uid = stable_id("scalp-entry",scope,slot,zone.setup_id,zone.id,reaction.get("id"),
                    entry_tf,last.opened_at_msc,last.closed_at_msc,last.available_at_msc,
                    variant,policy,confirmation,evidence)
    return ScalpConfirmation("ANALYSIS_READY","LOWER_TF_CONFIRMED" if confirmation=="LOWER_TF_CONFIRMATION"
                             else "SETUP_CLOSE_CONFIRMED",uid,evidence,tuple(checks),
                             (last.opened_at_msc,last.closed_at_msc,last.available_at_msc))
