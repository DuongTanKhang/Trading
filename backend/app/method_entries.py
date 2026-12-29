"""Causal, opt-in research hypotheses. Parameters are hypotheses, not optimized rules.

All structures use closed bars and their availability timestamps. No execution API.
"""
from dataclasses import dataclass, asdict
from statistics import median
from .analysis_trace import stable_id
from .advanced import confirmed_pivot, update_pivots, impulse, correction
from .mtf_market import eligible_closed_bars
from .quad_market import TIMEFRAMES

VERSION="method-entry-research-1.0"
VARIANTS={
    "wyckoff":("WYCKOFF_SPRING_TEST","WYCKOFF_RANGE_CONTINUATION"),
    "smc":("SMC_SWEEP_MSS_FVG_RETEST","SMC_OB_RETEST"),
    "elliott":("EW_IMPULSE_CORRECTION_CONTINUATION","EW_CORRECTION_COMPLETION"),
    "hybrid":("HYBRID_STRICT_ZONE_OVERLAP","HYBRID_TEMPORAL_CONFLUENCE"),
}
SETUP_BARS={"WYCKOFF_SPRING_TEST":8,"WYCKOFF_RANGE_CONTINUATION":6,
    "SMC_SWEEP_MSS_FVG_RETEST":8,"SMC_OB_RETEST":6,
    "EW_IMPULSE_CORRECTION_CONTINUATION":10,"EW_CORRECTION_COMPLETION":8,
    "HYBRID_STRICT_ZONE_OVERLAP":8,"HYBRID_TEMPORAL_CONFLUENCE":8}
ENTRY_BARS={v:(1 if v=="SMC_OB_RETEST" else 2) for v in SETUP_BARS}

@dataclass(frozen=True)
class MethodSetup:
    id: str
    method: str
    variant: str
    direction: str
    timeframe: str
    known_at_msc: int
    expires_at_msc: int
    low: float
    high: float
    invalidation: float
    evidence_ids: tuple
    context: dict

@dataclass(frozen=True)
class MethodConfirmation:
    method: str
    variant: str
    rule_version: str
    setup_id: str
    direction: str
    entry_tf: str
    state: str
    reason: str
    known_at_msc: int
    expires_at_msc: int
    evidence_ids: tuple=()
    checks: tuple=()
    invalidation_price: float|None=None
    entry_bar_msc: int=0

@dataclass(frozen=True)
class WaveAnchor:
    price: float
    occurred_at_msc: int
    known_at_msc: int
    kind: int

@dataclass(frozen=True)
class WaveCount:
    id: str
    timeframe: str
    direction: str
    anchors: tuple
    origin: float
    known_at_msc: int

def wave_counts(bars,tf):
    """Keep each strict impulse as an immutable hypothesis when its sixth pivot is known."""
    candles=[b.candle for b in bars];pivots=[];found={}
    for i in range(4,len(bars)):
        if not update_pivots(pivots,confirmed_pivot(candles,i,2)) or len(pivots)<6:continue
        q=tuple(pivots[-6:]);d=impulse(q)
        if not d:continue
        anchors=tuple(WaveAnchor(p.price,bars[p.index].opened_at_msc,available(bars[p.known]),p.kind) for p in q)
        uid=stable_id("wave-count",tf,[(a.price,a.occurred_at_msc,a.kind) for a in anchors])
        found[uid]=(WaveCount(uid,tf,"BUY" if d==1 else "SELL",anchors,q[0].price,
                              max(a.known_at_msc for a in anchors)),q,d)
    return list(found.values())


def available(bar):
    return max(bar.closed_at_msc,bar.available_at_msc)


def _prices(bar,d):
    c=bar.candle
    return min(d*c.low,d*c.high),max(d*c.low,d*c.high),d*c.open,d*c.close


def zone_lifecycle(bars,formed,lo,hi,d,max_bars=8):
    """First revisit, then at most two closes for departure. Close-through invalidates."""
    events=[]
    def event(state,i):
        events.append({"state":state,"index":i,"known_at_msc":available(bars[i])})
    event("CREATED",formed);event("ACTIVE",formed)
    touched=None
    for i in range(formed+1,min(len(bars),formed+max_bars+1)):
        low,high,_,close=_prices(bars[i],d)
        if bars[i].opened_at_msc!=bars[i-1].closed_at_msc or close<lo:
            event("INVALIDATED",i);return None,events
        if touched is None and low<=hi and high>=lo:
            touched=i;event("TOUCHED",i)
        if touched is not None:
            if close>hi:
                event("REACTION_CONFIRMED",i);event("MITIGATED",i)
                return i,events
            if i>=touched+1:
                event("MITIGATED",i);return None,events
    if len(bars)>formed+max_bars:event("EXPIRED",formed+max_bars)
    return None,events


def discover_setups(method,variant,tf,bars,now,point,events=None):
    if variant not in VARIANTS.get(method,()) or not point or point<=0:return []
    bars=eligible_closed_bars(bars,now)
    if len(bars)<24 or not TIMEFRAMES.get(tf):return []
    interval=TIMEFRAMES[tf]*1000
    # A missing interval cannot create a synthetic sweep or pivot.
    def contiguous(a,b):
        return all(bars[j].opened_at_msc-bars[j-1].opened_at_msc==interval for j in range(a+1,b+1))
    def make(d,i,anchors,lo,hi,invalid,ctx):
        known=max(available(bars[j]) for j in anchors)
        expiry=bars[i].closed_at_msc+SETUP_BARS[variant]*interval
        if known>now or now>=expiry:return None
        # Keep the original anchors and invalidate on an observed breach.
        if any((_prices(b,d)[0] <= invalid) for b in bars[i+1:]):return None
        uid=stable_id(VERSION,method,variant,tf,d,[bars[j].opened_at_msc for j in anchors])
        low,high=sorted((d*lo,d*hi))
        return MethodSetup(uid,method,variant,"BUY" if d==1 else "SELL",tf,known,expiry,
            low,high,d*invalid,tuple(stable_id("method-bar",tf,bars[j].opened_at_msc) for j in anchors),ctx)
    result=[]
    if method=="wyckoff":
        for i in range(20,len(bars)):
            if not contiguous(i-20,i):continue
            for d in (1,-1):
                prev=[_prices(b,d) for b in bars[i-20:i]]
                lo=min(x[0] for x in prev);hi=max(x[1] for x in prev)
                width=max(point,.15*median(x[1]-x[0] for x in prev))
                low,high,op,cl=_prices(bars[i],d)
                spring=low<lo and cl>lo
                breakout=cl>hi and op<=hi
                if variant=="WYCKOFF_SPRING_TEST":
                    if not spring:continue
                    extreme=low
                    test=next((j for j in range(i+1,min(i+6,len(bars)))
                        if contiguous(i,j) and _prices(bars[j],d)[0]>extreme
                        and _prices(bars[j],d)[0]<=lo+width and _prices(bars[j],d)[3]>lo
                        and bars[j].candle.volume<=max(bars[i].candle.volume,
                            median(b.candle.volume for b in bars[i-20:i]))),None)
                    if test is None:continue
                    level=max(_prices(b,d)[1] for b in bars[i:test+1])
                    sos=next((j for j in range(test+1,min(test+5,len(bars)))
                        if contiguous(i,j) and _prices(bars[j],d)[0]>extreme
                        and _prices(bars[j],d)[3]>level),None)
                    if sos is None:continue
                    ret=next((j for j in range(sos+1,min(sos+5,len(bars)))
                        if contiguous(i,j) and _prices(bars[j],d)[0]>extreme
                        and _prices(bars[j],d)[0]<=level+width and _prices(bars[j],d)[3]>level),None)
                    if ret is None:continue
                    if any(_prices(b,d)[0]<=extreme for b in bars[i+1:ret+1]):continue
                    anchors=[i-20,i-1,i,test,sos,ret];invalid=extreme-point
                else:
                    if not breakout:continue
                    ret=next((j for j in range(i+1,min(i+6,len(bars)))
                        if contiguous(i,j) and _prices(bars[j],d)[0]<=hi+width
                        and _prices(bars[j],d)[3]>hi and _prices(bars[j],d)[0]>lo),None)
                    if ret is None:continue
                    anchors=[i-20,i-1,i,ret];invalid=lo-point
                retest_level=level if variant=="WYCKOFF_SPRING_TEST" else hi
                prior_volume=median(b.candle.volume for b in bars[i-20:i])
                prior_width=median(x[1]-x[0] for x in prev)
                trend=(d*(bars[i-21].candle.close-bars[i-40].candle.close) if i>=40 else None)
                hypothesis=("REACCUMULATION_CANDIDATE" if trend is not None and trend>0 else
                            "ACCUMULATION_CANDIDATE" if trend is not None and trend<0 else "RANGE_UNCLASSIFIED")
                if d==-1:hypothesis=hypothesis.replace("REACCUMULATION","REDISTRIBUTION").replace(
                    "ACCUMULATION","DISTRIBUTION")
                z=make(d,ret,anchors,retest_level-width,retest_level+width,invalid,
                    {"range_low":min(d*lo,d*hi),"range_high":max(d*lo,d*hi),
                     "range_hypothesis":hypothesis,
                     "effort_result":{"sweep":spring,"breakout":breakout,"volume_source":"BROKER_TICK_PROXY",
                         "tick_volume":bars[i].candle.volume,"prior_median_volume":prior_volume,
                         "volume_ratio":bars[i].candle.volume/prior_volume if prior_volume else None,
                         "range_ratio":(high-low)/prior_width if prior_width else None,
                         "close_location":(cl-low)/(high-low) if high>low else None},
                     "setup_kind":"SPRING_TEST_SOS_LPS" if spring else "SOS_LPS"})
                if z:result.append(z)
    elif method=="smc":
        pivots=[];candles=[b.candle for b in bars]
        for i in range(4,len(bars)):
            update_pivots(pivots,confirmed_pivot(candles,i-1,2))
            for d in (1,-1):
                liquidity=next((p for p in reversed(pivots) if p.kind==-d),None)
                structure=next((p for p in reversed(pivots) if p.kind==d),None)
                if not liquidity or not structure or not contiguous(i-4,i):continue
                low,high,op,cl=_prices(bars[i],d)
                width=median(_prices(b,d)[1]-_prices(b,d)[0] for b in bars[i-4:i])
                if variant=="SMC_OB_RETEST":
                    mss=i if cl>d*structure.price and op<=d*structure.price and cl-op>=.7*width else None
                else:
                    if not (low<d*liquidity.price<cl):continue
                    mss=next((j for j in range(i+1,min(i+6,len(bars))) if contiguous(i,j)
                        and _prices(bars[j],d)[3]>d*structure.price
                        and _prices(bars[j],d)[3]-_prices(bars[j],d)[2]>=.7*width),None)
                if mss is None:continue
                if variant=="SMC_SWEEP_MSS_FVG_RETEST":
                    fvg=next(((j,_prices(bars[j-2],d)[1],_prices(bars[j],d)[0])
                        for j in range(max(i+2,mss),min(mss+3,len(bars)))
                        if contiguous(i,j) and _prices(bars[j-2],d)[1]<_prices(bars[j],d)[0]),None)
                    if not fvg:continue
                    formed,lo,hi=fvg;origin=formed-2
                else:
                    origin=next((j for j in range(mss-1,max(-1,i-6),-1)
                        if _prices(bars[j],d)[3]<_prices(bars[j],d)[2]),None)
                    if origin is None:continue
                    formed=mss;lo,hi,*_=_prices(bars[origin],d)
                touch,life=zone_lifecycle(bars,formed,lo,hi,d)
                if events is not None and now-bars[formed].closed_at_msc<=8*interval:
                    zid=stable_id(VERSION,variant,tf,d,bars[formed].opened_at_msc,bars[origin].opened_at_msc)
                    events.extend({**e,"zone_id":zid} for e in life)
                if touch is None:continue
                z=make(d,touch,[liquidity.index,structure.index,i,mss,origin,formed,touch],lo,hi,
                    min(low,_prices(bars[origin],d)[0])-point,
                    {"structure":[{"kind":"EQH" if d==1 else "EQL","price":structure.price}],
                     "zone_lifecycle":life,
                     "setup_kind":"FVG_RETEST" if "FVG" in variant else "OB_CANDIDATE_RETEST"})
                if z:result.append(z)
    elif method=="elliott":
        candles=[b.candle for b in bars]
        for count,q,d in wave_counts(bars,tf):
            cid=count.id
            end=q[-1].known
            # Reconstruct only pivots confirmed after the immutable impulse.
            after=[]
            for i in range(end+1,len(bars)):
                update_pivots(after,confirmed_pivot(candles,i,2))
            if len(after)<3:continue
            abc=after[:3]
            pattern=correction(q,abc,d)
            if not pattern:continue
            depth=abs(q[-1].price-q[0].price)
            retracement=(q[-1].price-abc[-1].price)*d/depth if depth else 0
            if variant=="EW_IMPULSE_CORRECTION_CONTINUATION" and not .382<=retracement<=.786:continue
            last=abc[-1].known
            if not contiguous(q[0].index,last):continue
            origin=d*q[0].price
            if any(_prices(b,d)[0]<=origin for b in bars[q[-1].index+1:last+1]):continue
            lo,hi=sorted((d*abc[-1].price,d*abc[-1].price))
            anchors=[{"price":p.price,"occurred_at":bars[p.index].candle.time,
                      "known_at_msc":available(bars[p.known])} for p in q]
            z=make(d,last,[*(p.index for p in q),*(p.index for p in abc),last],
                lo-point,hi+point,d*abc[-1].price-point,
                {"count_id":cid,"anchors":anchors,"pattern":pattern,"retracement":retracement,
                 "setup_kind":"ABC_CANDIDATE"})
            if z:result.append(z)
    return sorted(result,key=lambda z:(z.known_at_msc,z.id))


def hybrid_setups(variant,children,tf,now,window_msc):
    if variant not in VARIANTS["hybrid"]:return []
    active=[s for s in children if s.known_at_msc<=now<s.expires_at_msc]
    out=[]
    for a in active:
        for b in active:
            if a.method>=b.method or a.direction!=b.direction:continue
            if any(c.direction!=a.direction and abs(c.known_at_msc-max(a.known_at_msc,b.known_at_msc))<=window_msc
                   for c in active):continue
            lo,hi=max(a.low,b.low),min(a.high,b.high)
            if variant=="HYBRID_STRICT_ZONE_OVERLAP" and lo>hi:continue
            if abs(a.known_at_msc-b.known_at_msc)>window_msc:continue
            if lo>hi:lo,hi=min(a.low,b.low),max(a.high,b.high)
            invalid=max(a.invalidation,b.invalidation) if a.direction=="BUY" else min(a.invalidation,b.invalidation)
            uid=stable_id(VERSION,variant,sorted((a.id,b.id)))
            out.append(MethodSetup(uid,"hybrid",variant,a.direction,tf,max(a.known_at_msc,b.known_at_msc),
                min(a.expires_at_msc,b.expires_at_msc),lo,hi,invalid,(a.id,b.id),
                {"methods":[a.method,b.method],"member_setups":[a.id,b.id]}))
    return out


def confirm_method(setup,entry_tf,bars,now,*,window_bars=None):
    """A confirmed pivot must be known before the entry close. No forming candle."""
    def wait(reason):return MethodConfirmation(setup.method,setup.variant,VERSION,setup.id,setup.direction,
        entry_tf,"WAIT",reason,setup.known_at_msc,setup.expires_at_msc)
    if window_bars is None:window_bars=ENTRY_BARS.get(setup.variant,2)
    if not setup.known_at_msc<=now<setup.expires_at_msc:return wait("SETUP_EXPIRED")
    bars=eligible_closed_bars(bars,now)
    if len(bars)<6 or not TIMEFRAMES.get(entry_tf):return wait("ENTRY_HISTORY_UNAVAILABLE")
    d=1 if setup.direction=="BUY" else -1
    interval=TIMEFRAMES[entry_tf]*1000
    if any(b.opened_at_msc-a.opened_at_msc!=interval for a,b in zip(bars[-6:],bars[-5:])):
        return wait("ENTRY_EXPIRED_OR_GAP")
    last=bars[-1]
    if last.closed_at_msc<=setup.known_at_msc or now>=last.closed_at_msc+window_bars*interval:
        return wait("ENTRY_EXPIRED_OR_GAP")
    if any((_prices(b,d)[0]<=d*setup.invalidation) for b in bars if b.closed_at_msc>setup.known_at_msc):
        return wait("STRUCTURAL_INVALIDATED")
    candles=[b.candle for b in bars]
    pivots=[p for i in range(4,len(bars)-1) if (p:=confirmed_pivot(candles,i,2))
            and p.kind==d and available(bars[p.known])<=last.opened_at_msc]
    pivot=pivots[-1] if pivots else None
    if setup.method=="wyckoff":
        # The setup already proves the range test and SOS/SOW. Look for a
        # lower-timeframe revisit and departure, without requiring a new pivot.
        prior=bars[-4:-1]
        touched=any(b.candle.low<=setup.high and b.candle.high>=setup.low for b in prior)
        edge=max(_prices(b,d)[1] for b in bars[-3:-1])
        checks=({"id":"lps_revisit","passed":touched},
                {"id":"lps_departure","passed":d*last.candle.close>edge,
                 "observed":last.candle.close,"threshold":d*edge})
    else:
        if not pivot:return wait("METHOD_EVIDENCE_PENDING")
        edge=d*pivot.price
        checks=({"id":"causal_pivot_break","passed":d*last.candle.close>edge and d*bars[-2].candle.close<=edge,
                 "observed":last.candle.close,"threshold":pivot.price},)
        if setup.method=="elliott":
            checks+=({"id":"immutable_count","passed":bool(setup.context.get("count_id"))},)
        elif setup.method=="hybrid":
            checks+=({"id":"distinct_methods","passed":len(set(setup.context.get("methods",())))>=2},)
        elif setup.method=="smc":
            checks+=({"id":"zone_lineage","passed":setup.context.get("setup_kind") in
                      ("FVG_RETEST","OB_CANDIDATE_RETEST")},)
        else:return wait("METHOD_EVIDENCE_PENDING")
    checks+=({"id":"setup_known","passed":available(last)>setup.known_at_msc},)
    if not all(c["passed"] for c in checks):return wait("METHOD_EVIDENCE_PENDING")
    known=available(last)
    expiry=min(setup.expires_at_msc,last.closed_at_msc+window_bars*interval)
    if now>=expiry:return wait("ENTRY_EXPIRED_OR_GAP")
    evidence=(*setup.evidence_ids,stable_id("method-entry-evidence",entry_tf,
        bars[pivot.index].opened_at_msc if pivot else None,
        bars[pivot.known].opened_at_msc if pivot else None,last.opened_at_msc))
    return MethodConfirmation(setup.method,setup.variant,VERSION,setup.id,setup.direction,entry_tf,
        "ANALYSIS_READY","METHOD_CONFIRMED",known,expiry,evidence,checks,setup.invalidation)
