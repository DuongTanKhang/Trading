"""Broker facts and operator-approved risk limits are separate, scoped evidence."""
from .analysis_trace import stable_id
from .position_sizing import D
from .research_evidence import EvidenceStore

SPEC_FIELDS=("digits","point","trade_tick_size","trade_tick_value","trade_tick_value_profit",
 "trade_tick_value_loss","trade_contract_size","volume_min","volume_max","volume_step","volume_limit",
 "trade_stops_level","trade_freeze_level","trade_mode","trade_exemode","filling_mode","order_mode",
 "chart_mode","swap_mode","swap_long","swap_short")
POSITIVE=("point","trade_tick_size","trade_tick_value","trade_tick_value_profit","trade_tick_value_loss",
          "trade_contract_size","volume_min","volume_max","volume_step")
LIMITS=("volume","max_loss_pct","max_spread_points","max_tick_age_sec","max_drawdown_pct",
        "max_daily_loss_pct","max_daily_entries","min_free_margin")
PROPOSED_LIMITS={"volume":0.1,"max_loss_pct":0.5,"max_spread_points":20,"max_tick_age_sec":10,
                 "max_drawdown_pct":5,"max_daily_loss_pct":2,"max_daily_entries":5,"min_free_margin":0}


def instrument_metadata(info, currency, server, symbol):
    missing=[];spec={}
    for name in SPEC_FIELDS:
        try:spec[name]=str(D(getattr(info,name)))
        except (AttributeError,ValueError,ArithmeticError,TypeError):missing.append(name)
    for name in ("description","currency_base","currency_profit","currency_margin"):
        value=getattr(info,name,None)
        if value is None or name in ("currency_profit","currency_margin") and not str(value).strip():missing.append(name)
    if not currency:missing.append("account_currency")
    if getattr(info,"name",None)!=symbol:missing.append("exact_symbol")
    if missing:return {"status":"MISSING_METADATA","missing":sorted(set(missing))}
    if any(D(spec[k])<=0 for k in POSITIVE) or D(spec["volume_max"])<D(spec["volume_min"]):
        return {"status":"INVALID_METADATA","missing":[]}
    return {"status":"METADATA_READY","symbol":symbol,"account_currency":str(currency),"server":server,
            "description":str(info.description),"currency_base":str(info.currency_base),
            "currency_profit":str(info.currency_profit),"currency_margin":str(info.currency_margin),
            "specifications":spec}


def metadata_fingerprint(account_key, metadata):
    return stable_id("instrument-metadata-v2",account_key,metadata["server"],metadata["symbol"],
                     metadata["account_currency"],metadata["specifications"],metadata["currency_base"],
                     metadata["currency_profit"],metadata["currency_margin"])


def policy_limits(base):
    """Propose conservative research caps for explicit approval, retaining configured limits."""
    try:
        result={k:format(D(base.get(k,PROPOSED_LIMITS[k])).normalize(),"f") for k in LIMITS}
        if any(D(result[k])<=0 for k in LIMITS if k!="min_free_margin") or D(result["min_free_margin"])<0:
            return None
        if (D(result["max_loss_pct"])>1 or D(result["max_drawdown_pct"])>10 or
            D(result["max_daily_loss_pct"])>10 or D(result["max_daily_entries"])>100 or
            D(result["volume"])>D("0.1") or D(result["max_tick_age_sec"])>30):
            return None
        return result
    except (KeyError,ValueError,ArithmeticError,TypeError):return None


def discover(account_key, symbol, server, info, currency, base, cost, store=None, research_only=False, demo_assumption=False):
    store=store or EvidenceStore()
    metadata=instrument_metadata(info,currency,server,symbol)
    if metadata["status"]!="METADATA_READY":return {"status":metadata["status"],"symbol":symbol,"metadata":metadata,"binding":None}
    fingerprint=metadata_fingerprint(account_key,metadata)
    scope=stable_id("instrument-scope-v2",account_key,server,symbol)
    old=store.latest("instrument",scope)
    if not old or old.get("fingerprint")!=fingerprint:
        store.put("instrument",scope,fingerprint,{"fingerprint":fingerprint,"metadata":metadata})
    limits=policy_limits(base)
    approval=store.latest("risk_policy",scope)
    approved=bool(limits and (research_only or
        (approval and approval.get("fingerprint")==fingerprint and approval.get("limits")==limits)))
    spec=metadata["specifications"]
    # MT5 order flags 1, 16 and 32 permit market orders, SL and TP.
    supported=int(D(spec["trade_mode"])) in (1,2,4) and int(D(spec["order_mode"])) & 49 == 49
    from .demo_cost_assumption import MODEL
    cost_ready=bool(cost and (cost.get("status")=="VERIFIED" or
        (demo_assumption and not research_only and cost.get("status")=="DEMO_ASSUMED" and cost.get("model")==MODEL)))
    status=("UNSUPPORTED_ORDER_MODE" if not supported else "INVALIDATED_BINDING" if approval and not approved else "COST_MODEL_REQUIRED" if not cost_ready
            else "RISK_POLICY_REQUIRED" if not approved else "DEMO_ASSUMED_BINDING" if cost["status"]=="DEMO_ASSUMED" else "BINDING_VERIFIED")
    from .spread_policy import approved_policy
    spread=approved_policy(store,scope,fingerprint)
    parts=("research-binding-v2",fingerprint,limits,(cost or {}).get("id"))
    if spread:parts+=("spread-policy",spread["id"])
    binding=stable_id(*parts) if supported and approved and cost_ready else None
    return {"status":status,"symbol":symbol,"scope":scope,"fingerprint":fingerprint,"metadata":metadata,"cost":cost,
            "research_only":research_only,
            "limits":limits,"policy_approved":approved,"binding":binding,"spread_policy":spread}


def approve_policy(profile, expected_fingerprint, store=None):
    if not profile or profile.get("fingerprint")!=expected_fingerprint or not profile.get("limits"):
        raise ValueError("CURRENT_METADATA_AND_HARD_LIMITS_REQUIRED")
    store=store or EvidenceStore()
    store.put("risk_policy",profile["scope"],expected_fingerprint,
              {"fingerprint":expected_fingerprint,"limits":profile["limits"],"source":"OPERATOR_APPROVED_HARD_LIMITS_V2"})


def resolved_risk(base, profile):
    if not profile or not profile.get("binding") or not profile.get("policy_approved"):return None
    assumed=profile["cost"].get("status")=="DEMO_ASSUMED"
    if assumed and (profile.get("research_only") or profile["cost"].get("model",{}).get("demo_assumption") is not True):return None
    # The worker re-derives limits from the current base on every discovery.
    limits=profile["limits"]
    spec=profile["metadata"]["specifications"]
    flags=int(D(spec["filling_mode"]));execution=int(D(spec["trade_exemode"]))
    fill="FOK" if flags&1 else "IOC" if flags&2 else "RETURN" if execution!=2 else None
    if not fill:return None
    spread=profile.get("spread_policy")
    return {**base,**{k:float(v) for k,v in limits.items()},"max_daily_entries":int(D(limits["max_daily_entries"])),
            "spread_policy":spread,
            "demo_assumption_allowed":assumed,
            "fill_mode":fill,"profile_binding":profile["binding"],"cost_model":profile["cost"]["model"],
            "overnight_evidence":profile["cost"].get("overnight_evidence"),
            "research_binding":{"fingerprint":profile["fingerprint"],"server":profile["metadata"]["server"],
             "currency":profile["metadata"]["account_currency"],"cost_id":profile["cost"]["id"],
             "spread_scope":profile["scope"],"spread_policy_id":spread["id"] if spread else None,
             "demo_cost_scope":profile.get("cost_scope") if assumed else None}}


class ProfileMonitor:
    def __init__(self, store=None):
        from .auto_cost_model import CostMonitor
        self.store=store or EvidenceStore()
        self.costs=CostMonitor(self.store);self.cache={};self.spreads={}
        self.quote_buffers={};self.native_seen={}

    def ingest_quote(self, key, tick, info, now, *, profile, stream, epoch, generation,
                     clock, session=None, verified=False, native_evidence=None):
        """Collect raw quotes independently. Only a verified segment can qualify them."""
        from collections import deque
        from .spread_policy import make_spread_quote
        valid=bool(verified and profile and profile.get("fingerprint") and profile.get("scope")
            and clock and clock.get("status")=="VERIFIED" and clock.get("binding")
            and clock.get("mapping_verified") is True and type(clock.get("time_offset_ms")) is int
            and type(clock.get("observed_server_offset_ms")) is int and stream)
        identity=((key,profile["fingerprint"],profile["scope"],stream,epoch,generation,clock["binding"],
                   clock["time_offset_ms"],clock["observed_server_offset_ms"]) if valid else None)
        for old in list(self.quote_buffers):
            if old[0]==key and old!=identity:
                del self.quote_buffers[old]
        if not valid:
            self.native_seen.pop(key,None)
            return None,None
        if native_evidence:
            for old in list(self.native_seen):
                if old[1]==key[1] and old!=key:del self.native_seen[old]
            if key not in self.native_seen and len(self.native_seen)>=32:
                self.native_seen.pop(next(iter(self.native_seen)))
            prior_native=self.native_seen.get(key)
            if not prior_native or prior_native[0]!=native_evidence:
                self.native_seen[key]=(native_evidence,now)
        else:self.native_seen.pop(key,None)
        try:
            quote=make_spread_quote(tick,info,now,30000)
        except (AttributeError,ValueError,ArithmeticError,TypeError):
            self.quote_buffers.pop(identity,None)
            return None,None
        # Bound inactive identities and never bridge a clock reversal or a feed gap.
        for old,q in list(self.quote_buffers.items()):
            if not q or now-q[-1][1]>900000:
                del self.quote_buffers[old]
        if identity not in self.quote_buffers and len(self.quote_buffers)>=32:
            oldest=min(self.quote_buffers,key=lambda k:self.quote_buffers[k][-1][1])
            del self.quote_buffers[oldest]
        q=self.quote_buffers.setdefault(identity,deque(maxlen=10000))
        if q and (quote.time_msc<q[-1][0].time_msc or quote.time_msc-q[-1][0].time_msc>30000):
            q.clear()
        while q and now-q[0][0].time_msc>900000:
            q.popleft()
        # The quote being evaluated is excluded even if it was seen on a prior poll.
        prior=[(v,received) for v,received in q if v.time_msc<quote.time_msc]
        def summary(samples):
            if not samples:return None
            values=sorted(v.bps for v,_ in samples)
            return {"count":len(samples),"p50_bps":str(values[(len(values)-1)//2]),
                "p95_bps":str(values[min(len(values)-1,(len(values)*95+99)//100-1)]),
                "coverage_ms":samples[-1][0].time_msc-samples[0][0].time_msc,
                "observed_at_msc":samples[-1][1],"last_tick_msc":samples[-1][0].time_msc,
                "source":"OBSERVED_BID_ASK"}
        qualified=None
        if session and session.start_msc<=now<session.end_msc:
            selected=[(v,r) for v,r in prior if session.start_msc<=v.time_msc<session.end_msc]
            if native_evidence:
                since=self.native_seen[key][1]
                selected=[(v,r) for v,r in selected if v.time_msc>=since]
            qualified=summary(selected)
            if qualified:
                qualified.update(scope=profile["scope"],fingerprint=profile["fingerprint"],
                    session_start_msc=session.start_msc,session_end_msc=session.end_msc)
                if native_evidence:qualified.update(source="NATIVE_OBSERVED_DISTRIBUTION",evidence_id=native_evidence)
        if not q or quote.time_msc>q[-1][0].time_msc:q.append((quote,now))
        raw=summary(list(q))
        return raw,qualified

    def observe_spread(self,key,tick,point,now_msc,summary=True,session_start_msc=None):
        from collections import deque
        try:
            stamp=int(tick.time_msc);spread=(D(tick.ask)-D(tick.bid))/D(point)
            if not 0<=now_msc-stamp<=30000 or spread<0:return None
            q=self.spreads.setdefault(key,deque(maxlen=2048))
            if not q or stamp>q[-1][0]:q.append((stamp,float(spread)))
            while q and now_msc-q[0][0]>900000:q.popleft()
            if not summary:return None
            samples=[(t,v) for t,v in q if session_start_msc is None or t>=session_start_msc]
            values=sorted(v for _,v in samples)
            if not values:return None
            return {"count":len(values),"p50_points":values[(len(values)-1)//2],
                    "p95_points":values[min(len(values)-1,(len(values)*95+99)//100-1)],
                    "window_ms":900000,"source":"OBSERVED_BID_ASK","session_start_msc":session_start_msc,
                    "observed_at_msc":now_msc,"last_tick_msc":samples[-1][0]}
        except (AttributeError,ValueError,ArithmeticError,TypeError):return None

    def update(self, *, account_key, slot, symbol, server, info, currency, base, deals, fills, now_msc, research_only=False, allow_demo_assumption=False):
        key=(account_key,slot,symbol)
        cached=self.cache.get(key)
        metadata=instrument_metadata(info,currency,server,symbol)
        if metadata["status"]!="METADATA_READY":return {"status":metadata["status"],"symbol":symbol,"metadata":metadata,"binding":None}
        fp=metadata_fingerprint(account_key,metadata)
        if cached and cached[0]==fp and 0<=now_msc-cached[1]<30000:return cached[2]
        cost=self.costs.update(key,fp,currency,metadata["specifications"],deals,fills,now_msc)
        cost_scope=stable_id("cost-scope-v2",key,fp)
        assumption=None
        if allow_demo_assumption and not research_only:
            from .demo_cost_assumption import current
            assumption=current(cost_scope,fp,currency,self.store)
            if cost.get("status")!="VERIFIED":cost=assumption or cost
        profile=discover(account_key,symbol,server,info,currency,base,cost,store=self.store,research_only=research_only,
                         demo_assumption=allow_demo_assumption and not research_only)
        profile["cost_scope"]=cost_scope
        profile["demo_assumption_enabled"]=bool(assumption)
        self.cache[key]=(fp,now_msc,profile)
        return profile


def session_telemetry(monitor,bot,key,tick,info,now,*,profile,stream,epoch,generation,clock,verified):
    """Qualify buffered quotes only against the current verified calendar binding."""
    expected=(key,(profile or {}).get("fingerprint"),"VERIFIED",stream,epoch,generation,
              (clock or {}).get("binding"),(clock or {}).get("time_offset_ms"))
    session=None;native_evidence=None
    cfg=getattr(bot,"cfg",None) or {}
    use_native=(cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1" or
                cfg.get("mode") in ("OBSERVE","SHADOW") and not bot.calendar and
                cfg.get("active_style") in ("SCALPING","INTRADAY"))
    if use_native:
        ctx=getattr(bot,"native_context",None)
        if verified and ctx and getattr(bot,"native_key",None)==expected and ctx.session_at(now):
            session=ctx.session_at(now);native_evidence=ctx.evidence_id
    elif verified and bot.calendar and bot.calendar_key==expected:
        session=bot.calendar.session_at(now)
    raw,qualified=monitor.ingest_quote(key,tick,info,now,profile=profile,stream=stream,epoch=epoch,
        generation=generation,clock=clock,session=session,verified=verified,native_evidence=native_evidence)
    status=("TIME_BASIS_UNVERIFIED" if not verified or (clock or {}).get("status")!="VERIFIED"
            else ("NATIVE_SESSION_UNVERIFIED" if use_native else "CALENDAR_UNVERIFIED") if not session
            else "WAIT_SPREAD_WARMUP")
    if qualified:
        from .spread_policy import make_spread_quote,check_distribution
        try:
            quote=make_spread_quote(tick,info,now,30000)
            decision=check_distribution(quote,qualified,now,profile["scope"],profile["fingerprint"],
                                        native_evidence=native_evidence)
            status="READY" if decision.passed else decision.code
        except (ValueError,TypeError,ArithmeticError):status="WAIT_SPREAD_WARMUP"
    return {"raw":raw,"qualified":qualified,"status":status,
            "grade":"NATIVE_OBSERVED_DISTRIBUTION" if native_evidence else "VERIFIED_DATED_DISTRIBUTION" if session else "UNQUALIFIED"}
