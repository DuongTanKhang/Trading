"""Versioned structural exit research. Targets require causally known evidence."""
from dataclasses import dataclass, asdict
from .advanced import confirmed_pivot
from .analysis_trace import stable_id
from .mtf_market import eligible_closed_bars

EXIT_POLICY="structural-exit-2.0"

@dataclass(frozen=True)
class ExitTarget:
    price:float
    source:str
    evidence_id:str
    known_at_msc:int


def plan_exit(candidate, zone, frames, now):
    direction=1 if candidate.direction=="BUY" else -1
    entry=candidate.reference_price;targets=[];rejected=[]
    research=getattr(zone,"rule_version",None)=="method-entry-research-1.0"
    def add(price,source,evidence,known):
        if isinstance(price,(int,float)) and price>0 and (price-entry)*direction>0 and known<=now:
            targets.append(ExitTarget(float(price),source,stable_id("exit",source,evidence,price),known))
        elif research and isinstance(price,(int,float)):
            rejected.append({"price":price,"source":source,"known_at_msc":known,
                "rejection_reason":"NOT_YET_KNOWN" if known>now else "WRONG_SIDE_OR_INVALID_PRICE"})
    ctx=zone.context
    if zone.strategy=="wyckoff":
        add(ctx.get("range_high" if direction==1 else "range_low"),"WYCKOFF_RANGE_BOUNDARY",zone.id,zone.available_from_msc)
    elif zone.strategy=="elliott":
        anchors=ctx.get("anchors",[])
        if len(anchors)==6:add(anchors[-1]["price"],"ELLIOTT_PRIOR_IMPULSE_EXTREME",anchors,zone.available_from_msc)
    if zone.strategy in ("smc","hybrid") or (research and zone.strategy=="wyckoff"):
        if zone.strategy=="hybrid" and len(set(ctx.get("methods",[])))<2:return None,[]
        for event in ctx.get("structure",[]):
            if event.get("kind")==('EQH' if direction==1 else 'EQL'):
                add(event.get("price"),"LIQUIDITY_LEVEL",event,zone.available_from_msc)
        from .trading_styles import get_style_policy
        tfs=get_style_policy(candidate.trading_style).setup_tfs if candidate.trading_style else (candidate.setup_timeframe,)
        for tf in tfs:
            frame=frames.get(tf,{})
            bars=eligible_closed_bars(frame.get("bars",()),now)
            candles=[b.candle for b in bars]
            for i in range(4,len(bars)):
                p=confirmed_pivot(candles,i,2)
                if p and p.kind==direction:
                    add(p.price,"CONFIRMED_OPPOSING_SWING",(tf,bars[p.index].opened_at_msc),
                        bars[p.known].available_at_msc)
    targets.sort(key=lambda t:(abs(t.price-entry),t.known_at_msc,t.evidence_id))
    return (targets[0] if targets else None),[asdict(t) for t in targets]+rejected
