"""Versioned, causal chart-pattern research engines (not claims of institutional flow).
All event.time values are the first closed bar on which event is known.
"""
from __future__ import annotations
from dataclasses import dataclass
from statistics import median
from typing import Literal
from .data import Candle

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
    if len(q)!=6 or any(a.kind==b.kind for a,b in zip(q,q[1:])):return 0
    d=q[1].kind
    v=[x.price*d for x in q]
    w1,w3,w5=v[1]-v[0],v[3]-v[2],v[5]-v[4]
    if not (w1>0 and w3>0 and w5>0 and v[0]<v[2]<v[1]<v[4]<v[3] and v[5]>v[3] and w3>=min(w1,w5)):
        return 0
    return d

def correction(imp,q,d):
    """Simple zigzag / flat candidates; not exhaustive (triangles/diagonals excluded)."""
    if len(q)!=3 or [p.kind for p in q]!=[-d,d,-d]:return None
    e=imp[-1].price*d;a,b,c=[p.price*d for p in q]
    if not a<e or not b>a or not c<b or c<=imp[0].price*d:return None
    depth=e-a
    if depth<=0:return None
    retracement=(b-a)/depth
    if .35<=retracement<.9 and c<a:return "Zigzag candidate"
    if .9<=retracement<=1.12 and abs(c-a)<=.5*depth:return "Flat candidate"
    return None

def analyze(bars:list[Candle],strategy:str,p:dict):
    if strategy not in IDS:raise ValueError("Unknown advanced strategy")
    if strategy=="hybrid":
        engines=[analyze(bars,s,p) for s in IDS[:3]]
        states=[];events=[]
        for i,b in enumerate(bars):
            votes=[a[0][i] for a in engines]
            v=1 if votes.count(1)>=2 and -1 not in votes else -1 if votes.count(-1)>=2 and 1 not in votes else 0
            if v and (not states or v!=states[-1]):
                events.append(Event(b.time,"Consensus",b.close,"At least 2 aligned; no contrary active state",direction=v))
            states.append(v)
        return states,events
    period,confirm,hold=p["period"],p["confirm"],p["hold"]
    states=[];events=[];target=0;expires=-1;pending=None;pivots=[];highs=[];lows=[]
    bias=0;broken=set();zones=[];phase=None;phase_at=-1;climax=None;imp=None;imp_dir=0;imp_at=-1
    def emit(b,kind,price,detail,*,at=None,d=0,zone=None):
        events.append(Event(b.time,kind,price,detail,at,d,zone[0] if zone else None,zone[1] if zone else None))
    for i,b in enumerate(bars):
        if i>=expires:target=0
        pivot=confirmed_pivot(bars,i,confirm)
        added=update_pivots(pivots,pivot)
        if i<period:
            states.append(0);continue
        prior=bars[i-period:i];hi=max(x.high for x in prior);lo=min(x.low for x in prior)
        atr=median(x.high-x.low for x in prior) or b.close*.0001
        vol=median(x.volume for x in prior)
        if strategy=="wyckoff":
            # Formal candidate labels based on closed prices, ranges and relative tick activity.
            # No assertion that an actual institution caused any observed move.
            if phase and i-phase_at>period*2:
                phase=None;climax=None;pending=None;target=0
            body=b.close-b.open;rel=(b.high-b.low)/atr
            prior_trend=prior[-1].close-prior[0].close
            if phase is None and vol>0 and b.volume>=1.6*vol and rel>=1.5 and abs(prior_trend)>1.5*atr:
                d=1 if prior_trend<0 and body<0 else -1 if prior_trend>0 and body>0 else 0
                if d:
                    climax=(d,b.low if d==1 else b.high,i);phase="A";phase_at=i
                    emit(b,"SC / Phase A" if d==1 else "BC / Phase A",climax[1],"Candidate climax; relative feed tick volume",d=d)
            elif phase=="A" and climax:
                d,level,j=climax
                if (b.close-level)*d>1.75*atr:
                    phase="B";phase_at=i
                    emit(b,"AR / Phase B",b.close,"Automatic reaction candidate",d=d,zone=(lo,hi))
            elif phase=="B" and climax and abs(b.close-climax[1])<=atr and b.volume<=max(vol,1):
                emit(b,"ST",b.close,"Secondary test candidate, lower relative activity",d=climax[0])
            if pending and i>pending[1]+confirm:pending=None
            if pending:
                d,j,level,extreme=pending
                if (b.low<extreme if d==1 else b.high>extreme):pending=None;target=0
                elif (b.close-level)*d>.15*atr:
                    target=d;expires=i+hold;pending=None;phase="D";phase_at=i
                    emit(b,"SOS / Phase D" if d==1 else "SOW / Phase D",b.close,"Price confirms recovery after sweep",d=d)
            d=1 if b.low<lo and b.close>lo and b.high<=hi else -1 if b.high>hi and b.close<hi and b.low>=lo else 0
            if d and not pending and vol>0 and b.volume>=.7*vol:
                pending=(d,i,b.high if d==1 else b.low,b.low if d==1 else b.high);phase="C";phase_at=i
                emit(b,"Spring / Phase C" if d==1 else "UT / Phase C",pending[3],"Range sweep candidate",d=d,zone=(lo,hi))
            if phase=="D" and target:
                if (target==1 and b.close>hi) or (target==-1 and b.close<lo):
                    phase="E";phase_at=i;emit(b,"Phase E breakout",b.close,"Continued price escape from prior range",d=target)
                elif (b.close-b.open)*target<0 and vol>0 and b.volume<.75*vol:
                    emit(b,"LPS / LPSY candidate",b.close,"Low activity retracement",d=target)
        elif strategy=="smc":
            if added and pivot:
                coll=highs if pivot.kind==1 else lows
                if coll and abs(pivot.price-coll[-1].price)<=.2*atr:
                    emit(b,"EQH" if pivot.kind==1 else "EQL",pivot.price,"Confirmed equal-extrema candidate",at=bars[pivot.index].time)
                coll.append(pivot);del coll[:-4]
                emit(b,"Swing high" if pivot.kind==1 else "Swing low",pivot.price,"Pivot confirmed after right bars",at=bars[pivot.index].time)
            for coll,d in ((highs,1),(lows,-1)):
                if coll and coll[-1].index not in broken and (b.close-coll[-1].price)*d>0:
                    emit(b,"CHoCH" if bias and bias!=d else "BOS",coll[-1].price,"Close through confirmed swing",d=d)
                    broken.add(coll[-1].index);bias=d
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
            if pending and i>pending[1]+confirm:pending=None
            if pending:
                d,j,level,extreme=pending
                if (b.low<extreme if d==1 else b.high>extreme):pending=None;target=0
                elif (b.close-level)*d>.15*atr and fvg==d and displacement:
                    target=d;expires=i+hold;pending=None
                    emit(b,"MSS / sweep confirmation",b.close,"Closed displacement and observed FVG",d=d)
            d=1 if b.low<lo and b.close>lo and b.high<=hi else -1 if b.high>hi and b.close<hi and b.low>=lo else 0
            if d and not pending:
                pending=(d,i,b.high if d==1 else b.low,b.low if d==1 else b.high)
                emit(b,"Liquidity sweep",pending[3],"Past range extreme breached and recovered",d=d)
        elif strategy=="elliott":
            if imp and (i-imp_at>period*2 or (b.close-imp[0].price)*imp_dir<=0):
                emit(b,"Count invalidated",b.close,"Origin breached or candidate expired");imp=None;target=0
            if added and len(pivots)>=6:
                q=pivots[-6:];d=impulse(q)
                if d:
                    imp=list(q);imp_dir=d;imp_at=i
                    for k,pv in enumerate(q[1:],1):
                        emit(b,f"Wave {k}",pv.price,"All labels confirmed at this bar, never historical fills",at=bars[pv.index].time,d=d)
                    target=-d;expires=i+hold
                    emit(b,"Impulse complete / correction candidate",b.close,"Strict impulse candidate confirmed; alternate counts possible",d=-d)
                elif imp and len(pivots)>=9:
                    q2=[x for x in pivots if x.index>imp[-1].index]
                    if len(q2)==3:
                        c=correction(imp,q2,imp_dir)
                        if c:
                            for name,pv in zip("ABC",q2):
                                emit(b,f"Wave {name}",pv.price,c,at=bars[pv.index].time,d=-imp_dir)
                            target=imp_dir;expires=i+hold
                            emit(b,c,b.close,"Simple correction completion candidate",d=imp_dir);imp=None
        states.append(target)
    return states,events
