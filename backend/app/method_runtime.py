"""Adapter from causal research hypotheses to the existing plan/risk pipeline."""
from dataclasses import asdict,replace
from types import SimpleNamespace
from .method_entries import VERSION,VARIANTS,MethodSetup,MethodConfirmation,discover_setups,hybrid_setups,confirm_method,wave_counts
from .analysis_trace import stable_id
from .strategy_zones import SignalZone
from .entry_engine import EntryCandidate
from .quad_market import TIMEFRAMES


def causal_confirmation(store,key,setup,etf,frame,now,bid,ask):
    uid=stable_id("confirmed-method-v2",key,setup.id,etf,VERSION)
    end_id=stable_id("confirmed-method-end",uid)
    saved=store.get(*key,"method-confirmation",uid) if store else None
    if saved:
        confirm=MethodConfirmation(**saved["confirmation"])
        terminal=store.get(*key,"method-confirmation-end",end_id)
        if terminal:return replace(confirm,state="WAIT",reason=terminal["reason"])
        bars=frame.get("bars",())
        interval=TIMEFRAMES[etf]*1000
        following=[b for b in bars if b.opened_at_msc>=confirm.entry_bar_msc and b.closed_at_msc<=now
                   and b.available_at_msc<=now]
        reason=None
        if now>=confirm.expires_at_msc:reason="ENTRY_EXPIRED_OR_GAP"
        elif not following or following[0].opened_at_msc!=confirm.entry_bar_msc or any(
                b.opened_at_msc-a.opened_at_msc!=interval for a,b in zip(following,following[1:])):
            reason="ENTRY_EXPIRED_OR_GAP"
        else:
            d=1 if setup.direction=="BUY" else -1
            close_side=bid if d==1 else ask
            if (close_side-setup.invalidation)*d<=0 or any(
                (b.candle.low-setup.invalidation if d==1 else setup.invalidation-b.candle.high)<=0
                for b in following[1:]):
                reason="STRUCTURAL_INVALIDATED"
        if reason:
            store.append(*key,"method-confirmation-end",end_id,{"reason":reason,"at":now})
            return replace(confirm,state="WAIT",reason=reason)
        return confirm
    confirm=confirm_method(setup,etf,frame.get("bars",()),now)
    if confirm.state=="ANALYSIS_READY" and store:
        # First observation is the earliest time the worker can attest to.
        confirm=replace(confirm,known_at_msc=max(now,confirm.known_at_msc),
                        entry_bar_msc=frame["bars"][-1].opened_at_msc)
        if confirm.known_at_msc>=confirm.expires_at_msc:
            return replace(confirm,state="WAIT",reason="ENTRY_EXPIRED_OR_GAP")
        store.append(*key,"method-confirmation",uid,{"confirmation":asdict(confirm)})
        confirm=MethodConfirmation(**store.get(*key,"method-confirmation",uid)["confirmation"])
    return confirm


def confirmed_choice(setup,etf,frame,now,bid,ask,symbol,style,style_version,context_tf,matrix,*,store=None,key=None):
    confirm=causal_confirmation(store,key,setup,etf,frame,now,bid,ask) if store else confirm_method(setup,etf,frame.get("bars",()),now)
    if confirm.state!="ANALYSIS_READY":return None,confirm
    d=1 if setup.direction=="BUY" else -1
    entry=ask if d==1 else bid
    if (entry-setup.invalidation)*d<=0:
        return None,replace(confirm,state="WAIT",reason="STRUCTURAL_INVALIDATED")
    # Research entries may move at most one zone width beyond the zone.
    # The bound is a versioned hypothesis and never changes the stop.
    distance=max(setup.low-entry,entry-setup.high,0)
    width=setup.high-setup.low
    if distance>width:
        return None,replace(confirm,state="WAIT",reason="MISSED_ENTRY")
    confirm=replace(confirm,checks=(*confirm.checks,{"id":"entry_distance","passed":True,
                                                  "observed":distance,"threshold":width}))
    sid=setup.id
    cid=stable_id("method-entry",sid,etf,confirm.known_at_msc,confirm.evidence_ids)
    zone=SignalZone(id=sid,strategy=setup.method,kind=setup.variant,direction=setup.direction,
        low=setup.low,high=setup.high,known_bar_time=frame["bars"][-1].candle.time,
        available_from_msc=setup.known_at_msc,source_event_ids=tuple(setup.evidence_ids),
        setup_id=sid,expires_after_bars=8,invalidation_level=setup.invalidation,
        confirmation_level=None,strategy_version=VERSION,rule_version=VERSION,params={},context=setup.context)
    evidence={"method":setup.method,"variant":setup.variant,"policy_version":VERSION,
        "closed_at_msc":confirm.known_at_msc,"available_at_msc":confirm.known_at_msc,
        "source_evidence_ids":list(confirm.evidence_ids),"checks":list(confirm.checks)}
    candidate=EntryCandidate(cid,sid,sid,setup.method,VERSION+":"+setup.variant,VERSION,symbol,setup.direction,
        context_tf or next(iter(matrix),setup.timeframe),setup.timeframe,etf,confirm.known_at_msc,
        confirm.entry_bar_msc or frame["bars"][-1].opened_at_msc,confirm.expires_at_msc,entry,setup.invalidation,
        setup.invalidation,None,confirm.evidence_ids,confirm.checks,sid,cid,"CANDIDATE",
        style,style_version,"",cid,VERSION,evidence)
    reaction={"status":"CONFIRMED","triggered_at_msc":setup.known_at_msc,"id":sid,"closed_signal_id":cid}
    row={"timeframe":etf,"state":"ANALYSIS_READY","reason":"METHOD_CONFIRMED",
         "conditions":list(confirm.checks),"candidate":candidate}
    cfg={"_lookback":3,"setup_timeframe":setup.timeframe,"research_entry_variant":setup.variant,
         "version":candidate.strategy_version,"research_setup":asdict(setup)}
    return (candidate,zone,reaction,[row],cfg,SimpleNamespace(status="CONFIRMED",zone=zone)),confirm


def research_choices(*,store,key,variant,style,style_version,setup_tfs,entry_tfs,frames,matrix,
                     now,bid,ask,point,cache,record):
    slot=key[1];out=[];rows=[]
    if variant not in VARIANTS.get(slot,()):return out,rows
    for tf in setup_tfs:
        frame=frames.get(tf,{})
        bars=frame.get("bars",())
        if frame.get("state")!="READY" or not bars:continue
        stamp=(variant,tf,bars[-1].opened_at_msc,bars[-1].available_at_msc)
        if stamp not in cache:
            if slot in ("elliott","hybrid"):
                for count,_,_ in wave_counts(bars,tf):
                    if now-count.known_at_msc>80*TIMEFRAMES[tf]*1000:continue
                    uid=stable_id("scoped-wave-count",key,count.id)
                    if not store.get(*key,"wave-count",uid):
                        store.append(*key,"wave-count",uid,{"count":asdict(count),"state":"HYPOTHESIS",
                            "rule_version":VERSION,"known_at_msc":count.known_at_msc})
                    d=1 if count.direction=="BUY" else -1
                    breach=next((b for b in bars if b.opened_at_msc>count.anchors[-1].occurred_at_msc
                        and (b.candle.low-count.origin if d==1 else count.origin-b.candle.high)<=0),None)
                    if breach:
                        event_id=stable_id("wave-invalidated",uid,breach.opened_at_msc)
                        store.append(*key,"wave-count-state",event_id,{"count_id":count.id,"state":"INVALIDATED",
                            "known_at_msc":breach.available_at_msc,"reason":"ORIGIN_BREACHED"})
            if slot=="hybrid":
                children=[]
                for method in ("wyckoff","smc","elliott"):
                    for v in VARIANTS[method]:
                        children.extend(discover_setups(method,v,tf,bars,now,point))
                found=hybrid_setups(variant,children,tf,now,2*TIMEFRAMES[tf]*1000)
            else:
                events=[]
                found=discover_setups(slot,variant,tf,bars,now,point,events if slot=="smc" else None)
                for event in events:
                    zid=event["zone_id"]
                    eid=stable_id("method-zone-event",key,zid,event["state"],event["known_at_msc"])
                    store.append(*key,"method-zone-event",eid,{k:v for k,v in event.items() if k!="index"})
                    record("ZONE_"+event["state"],event["state"],tf=tf,setup=zid,
                           known=event["known_at_msc"],transition=eid)
            for old in list(cache):
                if old[1]==tf:del cache[old]
            cache[stamp]=found
        for raw in cache[stamp]:
            sid=stable_id("method-setup-scoped",key,raw.id)
            saved=store.get(*key,"method-setup",sid)
            if saved:
                setup=MethodSetup(**saved["setup"])
            else:
                # The first observation is the earliest time this worker can attest to.
                setup=replace(raw,id=sid,known_at_msc=max(now,raw.known_at_msc))
                if setup.known_at_msc>=setup.expires_at_msc:continue
                store.append(*key,"method-setup",sid,{"setup":asdict(setup),"rule_version":VERSION})
            record("SETUP_CREATED","METHOD_SETUP",tf=tf,setup=sid,known=setup.known_at_msc)
            d=1 if setup.direction=="BUY" else -1
            context_tf="M15" if style=="SCALPING" else None
            opposed=(matrix.get(context_tf,{}).get("direction")==-d if context_tf else
                     any(x.get("direction")==-d for x in matrix.values()))
            if opposed:
                record("CONTEXT_REJECTED","CONTEXT_MISMATCH",tf=tf,setup=sid,known=setup.known_at_msc)
                continue
            for etf in entry_tfs:
                choice,confirm=confirmed_choice(setup,etf,frames.get(etf,{}),now,bid,ask,key[2],
                                                 style,style_version,context_tf,matrix,store=store,key=key)
                if confirm.state!="ANALYSIS_READY":
                    record("ENTRY_WAIT",confirm.reason,tf=etf,setup=sid,known=setup.known_at_msc)
                    rows.append({"timeframe":etf,"state":"WAITING","reason":confirm.reason,"conditions":[],"candidate":None})
                    continue
                if not choice:continue
                choice[4]["_scope"]=key[0]
                rows.append(choice[3][0])
                out.append(choice)
                record("ENTRY_CANDIDATE","METHOD_CONFIRMED",tf=etf,setup=sid,candidate=choice[0].id,known=confirm.known_at_msc)
    return out,rows
