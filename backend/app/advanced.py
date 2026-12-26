"""Versioned, causal chart-pattern research engines (not claims of institutional flow).
All event.time values are the first closed bar on which event is known.
"""
from __future__ import annotations
from dataclasses import dataclass
from statistics import median
from typing import Literal
from .data import Candle
from .analysis_trace import AnalysisTrace, check_impulse

VERSION="0.3.0"
ADVANCED=[
 {"id":"wyckoff","name":"Wyckoff","family":"Range / volume","description":"Range candidates, Phase A–E events, Spring/UT, confirmation and tests.","defaults":{"period":30,"confirm":5,"hold":12}},
 {"id":"smc","name":"Smart Money Concepts","family":"Structure / liquidity","description":"Confirmed swings, BOS/CHoCH, sweep, displacement, FVG and OB lifecycle.","defaults":{"period":24,"confirm":6,"hold":12}},
 {"id":"elliott","name":"Elliott Wave","family":"Confirmed pivots","description":"Causal impulse and simple ABC correction candidates with structural invalidation.","defaults":{"period":40,"confirm":3,"hold":12}},
 {"id":"hybrid","name":"Hybrid","family":"Consensus","description":"Two agreeing active states and no opposing state, with equal parameters.","defaults":{"period":30,"confirm":4,"hold":12}},
]
IDS=tuple(s["id"] for s in ADVANCED)

@dataclass(frozen=True)
class Event:
    time:str
    kind:str
    price:float
    detail:str
    occurred_at:str|None=None
    direction:int=0
    zone_low:float|None=None
    zone_high:float|None=None

@dataclass(frozen=True)
class Pivot:
    kind:int
    price:float
    index:int
    known:int

def confirmed_pivot(bars,i,r):
    j=i-r
    if j<r:return None
    w=bars[j-r:i+1];m=bars[j]
    hi=all(m.high>x.high for k,x in enumerate(w) if k!=r)
    lo=all(m.low<x.low for k,x in enumerate(w) if k!=r)
    if hi==lo:return None
    return Pivot(1 if hi else -1,m.high if hi else m.low,j,i)

def update_pivots(pivots,p):
    if not p:return False
    if not pivots or pivots[-1].kind!=p.kind:
        pivots.append(p)
    elif p.price*p.kind>pivots[-1].price*p.kind:
        pivots[-1]=p
    else:return False
    del pivots[:-24]
    return True

def impulse(q):
    """Six alternating extrema: origin and five endpoints. Strict usual impulse only."""
    return check_impulse(q)

def correction(imp,q,d,trace=None):
    """Simple zigzag / flat candidates; not exhaustive (triangles/diagonals excluded)."""
    check=trace.check if trace else lambda *a,**k:None
    alternating=len(q)==3 and [p.kind for p in q]==[-d,d,-d]
    check("elliott.abc.alternation","Alternating ABC pivots",alternating)
    if not alternating:return None
    e=imp[-1].price*d;a,b,c=[p.price*d for p in q]
    valid=a<e and b>a and c<b and c>imp[0].price*d
    check("elliott.abc.structure","ABC respects impulse origin",valid,observed={"a":a,"b":b,"c":c,"origin":imp[0].price*d})
    if not valid:return None
    depth=e-a
    if depth<=0:return None
    retracement=(b-a)/depth
    zig=.35<=retracement<.9 and c<a
    flat=.9<=retracement<=1.12 and abs(c-a)<=.5*depth
    check("elliott.abc.zigzag","Zigzag retracement and extension",zig,required=False,observed={"retracement":retracement,"c":c,"a":a},threshold={"min":.35,"max_exclusive":.9})
    check("elliott.abc.flat","Flat retracement and distance",flat,required=False,observed={"retracement":retracement,"distance":abs(c-a)},threshold={"min":.9,"max":1.12,"max_distance":.5*depth})
    check("elliott.abc.pattern","Recognized simple ABC pattern",zig or flat,
          observed={"zigzag":zig,"flat":flat})
    if zig:return "Zigzag candidate"
    if flat:return "Flat candidate"
    return None

def consensus(votes):
    return 1 if votes.count(1)>=2 and -1 not in votes else -1 if votes.count(-1)>=2 and 1 not in votes else 0

def _analyze(bars:list[Candle],strategy:str,p:dict,trace=None):
    if strategy not in IDS:raise ValueError("Unknown advanced strategy")
    if strategy=="hybrid":
        children=[AnalysisTrace() for _ in IDS[:3]] if trace else [None]*3
        engines=[_analyze(bars,s,p,t) for s,t in zip(IDS[:3],children)]
        states=[];events=[]
        for i,b in enumerate(bars):
            if trace:trace.begin(i,b)
            votes=[a[0][i] for a in engines]
            v=consensus(votes)
            if v and (not states or v!=states[-1]):
                event=Event(b.time,"Consensus",b.close,"At least 2 aligned; no contrary active state",direction=v)
                events.append(event)
                if trace:trace.event(event)
            if trace:
                trace.row["votes"]=[{"strategy":s,"target":vote,"decision":t.rows[i]} for s,vote,t in zip(IDS[:3],votes,children)]
                trace.check("hybrid.agreement","At least two aligned votes",votes.count(1)>=2 or votes.count(-1)>=2,observed={"buy":votes.count(1),"sell":votes.count(-1),"wait":votes.count(0)},threshold={"minimum":2})
                trace.check("hybrid.no_opposition","No opposing vote",v!=0 if votes.count(1)>=2 or votes.count(-1)>=2 else "PENDING",observed={"votes":votes})
                trace.note("Consensus","Aligned votes without opposition" if v else "Consensus requires two aligned votes and no opposing vote","Consensus" if v else None)
                trace.row["bias"]=v
                trace.finish(v,states[-1] if states else 0)
            states.append(v)
        return states,events
    period,confirm,hold=p["period"],p["confirm"],p["hold"]
    states=[];events=[];target=0;expires=-1;pending=None;pivots=[];highs=[];lows=[]
    bias=0;broken=set();zones=[];phase=None;phase_at=-1;climax=None;imp=None;imp_dir=0;imp_at=-1
    wy_context=[];structure_at=None
    def emit(b,kind,price,detail,*,at=None,d=0,zone=None):
        event=Event(b.time,kind,price,detail,at,d,zone[0] if zone else None,zone[1] if zone else None)
        events.append(event)
        if trace:trace.event(event)
    for i,b in enumerate(bars):
        previous=target
        if trace:trace.begin(i,b)
        if i>=expires:
            if trace and target:trace.note("Expired","Signal hold window ended",termination="EXPIRED")
            target=0
        pivot=confirmed_pivot(bars,i,confirm)
        added=update_pivots(pivots,pivot)
        if i<period:
            if trace:
                trace.check("history","Prior closed bars available", "PENDING",observed={"bars":i},threshold={"minimum":period})
                trace.note("Insufficient history","More closed bars are required")
                trace.finish(0,previous)
            states.append(0);continue
        prior=bars[i-period:i];hi=max(x.high for x in prior);lo=min(x.low for x in prior)
        atr=median(x.high-x.low for x in prior) or b.close*.0001
        vol=median(x.volume for x in prior)
        if trace:
            trace.level("Prior range",lo,hi,bars[i-1].time)
        if strategy=="wyckoff":
            had_pending=bool(pending)
            # Formal candidate labels based on closed prices, ranges and relative tick activity.
            # No assertion that an actual institution caused any observed move.
            if phase and i-phase_at>period*2:
                phase=None;climax=None;pending=None;target=0;wy_context=[]
                if trace:trace.note("Expired","Wyckoff phase window ended",termination="EXPIRED")
            body=b.close-b.open;rel=(b.high-b.low)/atr
            prior_trend=prior[-1].close-prior[0].close
            if phase is None and vol>0 and b.volume>=1.6*vol and rel>=1.5 and abs(prior_trend)>1.5*atr:
                d=1 if prior_trend<0 and body<0 else -1 if prior_trend>0 and body>0 else 0
                if d:
                    climax=(d,b.low if d==1 else b.high,i);phase="A";phase_at=i;wy_context=[i]
                    emit(b,"SC / Phase A" if d==1 else "BC / Phase A",climax[1],"Candidate climax; relative feed tick volume",d=d)
            elif phase=="A" and climax:
                d,level,j=climax
                if (b.close-level)*d>1.75*atr:
                    phase="B";phase_at=i;wy_context.append(i)
                    emit(b,"AR / Phase B",b.close,"Automatic reaction candidate",d=d,zone=(lo,hi))
            elif phase=="B" and climax and abs(b.close-climax[1])<=atr and b.volume<=max(vol,1):
                wy_context=(wy_context+[i])[-6:]
                emit(b,"ST",b.close,"Secondary test candidate, lower relative activity",d=climax[0])
            if pending and i>pending[1]+confirm:
                if trace:
                    trace.link(pending[1],kinds=("Spring / Phase C","UT / Phase C"));trace.note("Expired","Sweep confirmation window ended",termination="EXPIRED")
                pending=None
            if pending:
                d,j,level,extreme=pending
                invalid=b.low<extreme if d==1 else b.high>extreme
                confirmed=(b.close-level)*d>.15*atr
                if trace:
                    trace.link(*wy_context,kinds=("SC / Phase A","BC / Phase A","AR / Phase B","ST","Spring / Phase C","UT / Phase C"))
                    trace.link_conditions(j,("wyckoff.sweep_range","wyckoff.volume"))
                    trace.check("wyckoff.sweep","Pending Spring / UT",True,observed={"direction":d,"extreme":extreme},links=(j,),event_kinds=("Spring / Phase C","UT / Phase C"))
                    trace.check("wyckoff.extreme","Sweep extreme holds",not invalid,observed={"low":b.low,"high":b.high},threshold={"extreme":extreme})
                    trace.check("wyckoff.confirm","SOS / SOW close beyond confirmation",confirmed and not invalid,observed={"close":b.close,"direction":d},threshold={"level":level,"distance":.15*atr})
                    trace.level("Confirmation",level,time=b.time);trace.level("Sweep extreme",extreme,time=bars[j].time)
                    trace.note("Awaiting confirmation","Sweep candidate awaits price confirmation")
                if invalid:
                    pending=None;target=0
                    if trace:trace.note("Invalidated","Sweep extreme was breached",termination="INVALIDATED")
                elif confirmed:
                    target=d;expires=i+hold;pending=None;phase="D";phase_at=i
                    emit(b,"SOS / Phase D" if d==1 else "SOW / Phase D",b.close,"Price confirms recovery after sweep",d=d)
                    if trace:
                        trace.bind("wyckoff.confirm",("SOS / Phase D","SOW / Phase D"))
                        trace.note("Confirmed","Spring confirmed by SOS" if d==1 else "UT confirmed by SOW","SOS" if d==1 else "SOW")
            d=1 if b.low<lo and b.close>lo and b.high<=hi else -1 if b.high>hi and b.close<hi and b.low>=lo else 0
            if trace and not had_pending:
                trace.check("wyckoff.sweep_range","Range sweep and recovery",bool(d),observed={"low":b.low,"high":b.high,"close":b.close,"range_low":lo,"range_high":hi})
                trace.check("wyckoff.volume","Relative tick activity for sweep",vol>0 and b.volume>=.7*vol,observed={"volume":b.volume,"median":vol,"relative":b.volume/vol if vol else None,"range_ratio":rel},threshold={"minimum_relative":.7})
            if d and not pending and vol>0 and b.volume>=.7*vol:
                if trace and had_pending:
                    trace.check("wyckoff.sweep_range","Range sweep and recovery",True,observed={"low":b.low,"high":b.high,"close":b.close,"range_low":lo,"range_high":hi})
                    trace.check("wyckoff.volume","Relative tick activity for sweep",True,observed={"volume":b.volume,"median":vol,"relative":b.volume/vol},threshold={"minimum_relative":.7})
                wy_context=(wy_context+[i])[-6:] if phase in ("A","B") else [i]
                pending=(d,i,b.high if d==1 else b.low,b.low if d==1 else b.high);phase="C";phase_at=i
                emit(b,"Spring / Phase C" if d==1 else "UT / Phase C",pending[3],"Range sweep candidate",d=d,zone=(lo,hi))
                if trace and not trace.row["trigger"]:trace.note("Sweep candidate","Spring awaits SOS" if d==1 else "UT awaits SOW")
            if phase=="D" and target:
                if (target==1 and b.close>hi) or (target==-1 and b.close<lo):
                    phase="E";phase_at=i;emit(b,"Phase E breakout",b.close,"Continued price escape from prior range",d=target)
                elif (b.close-b.open)*target<0 and vol>0 and b.volume<.75*vol:
                    emit(b,"LPS / LPSY candidate",b.close,"Low activity retracement",d=target)
        elif strategy=="smc":
            had_pending=bool(pending)
            if added and pivot:
                coll=highs if pivot.kind==1 else lows
                if coll and abs(pivot.price-coll[-1].price)<=.2*atr:
                    emit(b,"EQH" if pivot.kind==1 else "EQL",pivot.price,"Confirmed equal-extrema candidate",at=bars[pivot.index].time)
                coll.append(pivot);del coll[:-4]
                emit(b,"Swing high" if pivot.kind==1 else "Swing low",pivot.price,"Pivot confirmed after right bars",at=bars[pivot.index].time)
            for coll,d in ((highs,1),(lows,-1)):
                if coll and coll[-1].index not in broken and (b.close-coll[-1].price)*d>0:
                    emit(b,"CHoCH" if bias and bias!=d else "BOS",coll[-1].price,"Close through confirmed swing",d=d)
                    broken.add(coll[-1].index);bias=d;structure_at=i
            # A FVG can only be observed when the third bar closes.
            fvg=1 if i>=2 and b.low>bars[i-2].high else -1 if i>=2 and b.high<bars[i-2].low else 0
            displacement=abs(b.close-b.open)>=.7*atr
            if fvg and displacement:
                z=(bars[i-2].high,b.low) if fvg==1 else (b.high,bars[i-2].low)
                zones.append(("FVG",fvg,z,i))
                emit(b,"FVG",b.close,"Three-bar gap with displacement",d=fvg,zone=z)
                ob=next((x for x in reversed(prior[-confirm:]) if (x.close-x.open)*fvg<0),None)
                if ob:
                    z=(ob.low,ob.high);zones.append(("OB",fvg,z,i))
                    emit(b,"Order block candidate",ob.open,"Last opposing candle before displacement; not evidence of orders",at=ob.time,d=fvg,zone=z)
            keep=[]
            for kind,d,z,j in zones:
                if j==i:keep.append((kind,d,z,j));continue
                invalid=(d==1 and b.close<z[0]) or (d==-1 and b.close>z[1])
                touch=b.low<=z[1] and b.high>=z[0]
                if invalid:emit(b,kind+" invalidated",b.close,"Closed through zone",d=d,zone=z)
                elif touch:emit(b,kind+" mitigated",b.close,"Price revisited zone",d=d,zone=z)
                elif i-j<period:keep.append((kind,d,z,j))
            zones=keep
            if pending and i>pending[1]+confirm:
                if trace:
                    trace.link(pending[1],kinds=("Liquidity sweep",));trace.note("Expired","Sweep confirmation window ended",termination="EXPIRED")
                pending=None
            if pending:
                d,j,level,extreme=pending
                invalid=b.low<extreme if d==1 else b.high>extreme
                through=(b.close-level)*d>.15*atr
                if trace:
                    if structure_at is not None:trace.link(structure_at,kinds=("BOS","CHoCH"))
                    trace.link_conditions(j,("smc.sweep_range",))
                    trace.check("smc.sweep","Pending liquidity sweep",True,observed={"direction":d,"extreme":extreme},links=(j,),event_kinds=("Liquidity sweep",))
                    trace.check("smc.extreme","Sweep extreme holds",not invalid,observed={"low":b.low,"high":b.high},threshold={"extreme":extreme})
                    trace.check("smc.level","Close beyond confirmation level",through,observed={"close":b.close},threshold={"level":level,"distance":.15*atr})
                    trace.check("smc.displacement","Closed candle displacement",displacement,observed={"body":abs(b.close-b.open)},threshold={"minimum":.7*atr})
                    trace.check("smc.fvg","FVG in sweep direction",fvg==d,observed={"fvg_direction":fvg,"required_direction":d},links=(i,),event_kinds=("FVG",))
                    trace.level("Confirmation",level,time=bars[j].time);trace.level("Sweep extreme",extreme,time=bars[j].time)
                    trace.note("Awaiting confirmation","Sweep requires a matching FVG and displacement")
                if invalid:
                    pending=None;target=0
                    if trace:trace.note("Invalidated","Sweep extreme was breached",termination="INVALIDATED")
                elif through and fvg==d and displacement:
                    target=d;expires=i+hold;pending=None
                    emit(b,"MSS / sweep confirmation",b.close,"Closed displacement and observed FVG",d=d)
                    if trace:
                        trace.bind("smc.level",("MSS / sweep confirmation",))
                        trace.note("Confirmed","Sweep confirmed by displacement and matching FVG","MSS / sweep confirmation")
            d=1 if b.low<lo and b.close>lo and b.high<=hi else -1 if b.high>hi and b.close<hi and b.low>=lo else 0
            if trace:
                if not had_pending:trace.check("smc.sweep_range","Prior range liquidity sweep",bool(d),observed={"low":b.low,"high":b.high,"close":b.close,"range_low":lo,"range_high":hi})
                trace.check("smc.fvg_context","Current FVG and displacement",bool(fvg and displacement),required=False,observed={"fvg_direction":fvg,"body":abs(b.close-b.open)},threshold={"body_minimum":.7*atr})
                trace.check("smc.structure","Confirmed structure bias", "PASS" if bias else "PENDING",required=False,observed={"bias":bias})
            if d and not pending:
                if trace and had_pending:
                    trace.check("smc.sweep_range","Prior range liquidity sweep",True,observed={"low":b.low,"high":b.high,"close":b.close,"range_low":lo,"range_high":hi})
                pending=(d,i,b.high if d==1 else b.low,b.low if d==1 else b.high)
                emit(b,"Liquidity sweep",pending[3],"Past range extreme breached and recovered",d=d)
                if trace and not trace.row["trigger"]:trace.note("Sweep candidate","Liquidity sweep awaits displacement and FVG")
        elif strategy=="elliott":
            if imp and (i-imp_at>period*2 or (b.close-imp[0].price)*imp_dir<=0):
                expired=i-imp_at>period*2
                emit(b,"Count invalidated",b.close,"Origin breached or candidate expired");imp=None;target=0
                if trace:trace.note("Expired" if expired else "Invalidated","Impulse count expired" if expired else "Impulse origin breached",termination="EXPIRED" if expired else "INVALIDATED")
            if added and len(pivots)>=6:
                q=pivots[-6:];d=check_impulse(q,trace.check if trace else None)
                if trace:
                    trace.row["pivots"]=[{"kind":x.kind,"price":x.price,"occurred_at":bars[x.index].time,"confirmed_bar_time":bars[x.known].time} for x in q]
                if d:
                    imp=list(q);imp_dir=d;imp_at=i
                    for k,pv in enumerate(q[1:],1):
                        emit(b,f"Wave {k}",pv.price,"All labels confirmed at this bar, never historical fills",at=bars[pv.index].time,d=d)
                    target=-d;expires=i+hold
                    emit(b,"Impulse complete / correction candidate",b.close,"Strict impulse candidate confirmed; alternate counts possible",d=-d)
                    if trace:
                        trace.level("Impulse origin",q[0].price,time=bars[q[0].known].time)
                        trace.note("Impulse confirmed","Strict impulse suggests a correction candidate","Impulse complete / correction candidate")
                elif imp and len(pivots)>=9:
                    q2=[x for x in pivots if x.index>imp[-1].index]
                    if len(q2)==3:
                        if trace:trace.row["pivots"]=[{"kind":x.kind,"price":x.price,"occurred_at":bars[x.index].time,"confirmed_bar_time":bars[x.known].time} for x in [*imp,*q2]]
                        c=correction(imp,q2,imp_dir,trace)
                        if c:
                            if trace:
                                # The rejected impulse scan is context for this correction, not its trigger.
                                for condition in trace.row["conditions"]:
                                    if condition["id"].startswith("elliott.") and not condition["id"].startswith("elliott.abc."):
                                        condition["required_for_signal"]=False
                            for name,pv in zip("ABC",q2):
                                emit(b,f"Wave {name}",pv.price,c,at=bars[pv.index].time,d=-imp_dir)
                            target=imp_dir;expires=i+hold
                            emit(b,c,b.close,"Simple correction completion candidate",d=imp_dir);imp=None
                            if trace:trace.note("Correction confirmed","Simple ABC correction candidate completed",c)
            if trace:
                trace.check("elliott.pivot_delay","Confirmed pivots available",len(pivots)>=6,observed={"pivots":len(pivots),"right_bars":confirm},threshold={"minimum":6})
                if imp:trace.level("Impulse origin",imp[0].price,time=bars[imp[0].known].time)
                if not trace.row["summary"] and not target:
                    trace.note("Awaiting pivots" if len(pivots)<6 else "Count scanning",
                               "Waiting for a valid confirmed impulse or correction")
        states.append(target)
        if trace:
            trace.row["bias"]=(bias if strategy=="smc" else (imp_dir if imp else target) if strategy=="elliott"
                               else (pending[0] if pending else target))
            trace.finish(target,previous)
    return states,events

@dataclass
class AnalysisResult:
    states:list
    events:list
    decisions:list

def analyze(bars:list[Candle],strategy:str,p:dict):
    return _analyze(bars,strategy,p)

def analyze_with_insight(bars:list[Candle],strategy:str,p:dict):
    trace=AnalysisTrace()
    states,events=_analyze(bars,strategy,p,trace)
    return AnalysisResult(states,events,trace.rows)
