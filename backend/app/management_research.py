"""Paired, quote-based management challengers for research only."""
from .analysis_trace import stable_id
from .position_manager import (ManagementSnapshot, decide_management, observed_structure,
                               structural_stop_allowed, round_stop, split_volume, break_even_price)
from .position_sizing import D
from .mtf_market import eligible_closed_bars
from .advanced import confirmed_pivot

VARIANTS=("FIXED","TIME_SESSION","EARLY_EXIT","BREAK_EVEN","TRAILING","PARTIAL","COMBINED")


def intermediate_target(frames,tfs,d,entry,tp,opened,now):
    choices=[]
    for tf in tfs:
        bars=eligible_closed_bars(frames.get(tf,{}).get("bars",()),now)
        candles=[b.candle for b in bars[-12:]]
        for i in range(4,len(candles)):
            p=confirmed_pivot(candles,i,2)
            if not p or p.kind!=d:continue
            bar=bars[-len(candles)+p.index]
            price=D(p.price)
            if bar.opened_at_msc>opened and (price-D(entry))*d>0 and (D(tp)-price)*d>0:
                choices.append((abs(price-D(entry)),price,stable_id("partial-target",tf,bar.opened_at_msc)))
    return min(choices)[1:] if choices else (None,None)


def replay_management(position, quotes, frames_at, calendar, info, costs, unit, max_quote_age_msc=10000):
    """Each variant receives the same entry. Outputs are paired outcomes, not portfolio returns."""
    d=position["direction"];entry=D(position["entry"]);initial_sl=D(position["sl"]);tp=D(position["tp"])
    tick=D(info.trade_tick_size);distance=max(D(info.trade_stops_level),D(info.trade_freeze_level))*D(info.point)
    slip=D(costs["slippage_ticks"])*tick
    fee=D(costs["commission_per_lot"])+D(costs["fee_per_lot"])
    unit=D(unit);out={}
    for variant in VARIANTS:
        sl=initial_sl;volume=D(position["volume"]);realized=D(0);stages=set();actions=[];result=None
        def net(exit_price,v,now):
            return (D(exit_price)-entry)*d*v*unit-fee*v-D(costs["swap_reserve_per_lot"])*v
        for stamp,now,bid,ask in quotes:
            if (now<position["opened"] or not 0<=now-stamp<=max_quote_age_msc
                or not calendar or not calendar.session_at(now)):continue
            price=D(bid if d==1 else ask)
            reason="STOP_LOSS" if (price-sl)*d<=0 else "TAKE_PROFIT" if (price-tp)*d>=0 else None
            if not reason:
                frames=frames_at(now)
                invalid,evidence,pivot=observed_structure(frames,position["management_tfs"],d,
                    position["invalidation"],position["opened"],now)
                if variant not in ("EARLY_EXIT","COMBINED"):invalid=False
                timed=variant in ("TIME_SESSION","COMBINED")
                snap=ManagementSnapshot(position["id"],now,True,True,True,
                    d,entry,sl,tp,bid,ask,position["opened"],position["deadline"] if timed else max(now+1,position["deadline"]),
                    position["cutoff"] if timed else None,
                    invalid,evidence, None,distance,tick,False)
                action=decide_management(snap)
                if action.kind=="EXIT_REMAINDER":reason=action.reason
                if not reason and snap.calendar_verified:
                    from dataclasses import replace
                    if variant in ("TRAILING","COMBINED") and pivot is not None and evidence:
                        proposed=D(pivot)-d*tick
                        if structural_stop_allowed(snap,proposed):
                            sl=round_stop(proposed,tick,d)
                            actions.append({"kind":"TIGHTEN_SL","time":now,"evidence_id":evidence,"stop":str(sl)})
                    if variant in ("BREAK_EVEN","COMBINED") and (price-entry)*d>=abs(entry-initial_sl):
                        def total(p):return realized+net(D(p)-d*slip,volume,now)
                        be=break_even_price(direction=d,entry=entry,tick_size=tick,low=min(entry,tp),
                                            high=max(entry,tp),net_at_price=total,max_steps=10_000_000)
                        if be is not None and structural_stop_allowed(snap,be) and (be-sl)*d>0:
                            sl=be;actions.append({"kind":"BREAK_EVEN","time":now,"stop":str(sl)})
                    if variant in ("PARTIAL","COMBINED") and "TP1" not in stages:
                        target,eid=intermediate_target(frames,position["management_tfs"],d,entry,tp,
                                                       position["opened"],now)
                        split=split_volume(volume,"0.5",info.volume_min,info.volume_step)
                        if target is not None and eid and split and (price-D(target))*d>=0:
                            closed,volume=split
                            realized+=net(price-d*slip,closed,now);stages.add("TP1")
                            actions.append({"kind":"PARTIAL","stage":"TP1","time":now,"evidence_id":eid,
                                            "volume":str(closed)})
            if reason:
                realized+=net(price-d*slip,volume,now)
                result={"net_pnl":str(realized),"closed_at":now,"exit_reason":reason,"actions":actions}
                break
        out[variant]=result or {"net_pnl":None,"exit_reason":"OPEN_OR_SESSION_UNVERIFIED","actions":actions}
    return out
