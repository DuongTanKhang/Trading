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
        self.costs=CostMonitor(self.store);self.cache={};self.spreads={};self.normalized_spreads={}

    def observe_normalized(self, key, tick, info, now, scope, fingerprint, session):
        """Return the prior baseline before ingesting the current quote."""
        from collections import deque
        from .spread_policy import make_spread_quote
        try:
            quote=make_spread_quote(tick,info,now,30000)
            q=self.normalized_spreads.setdefault(key,deque(maxlen=10000))
            if q and (quote.time_msc<q[-1][0] or quote.time_msc-q[-1][0]>30000):q.clear()
            while q and (now-q[0][0]>900000 or q[0][0]<session.start_msc):q.popleft()
            prior=[(t,v) for t,v in q if t<quote.time_msc]
            values=sorted(v for _,v in prior)
            result=None
            if values:
                result={"scope":scope,"fingerprint":fingerprint,"count":len(values),
                    "p50_bps":str(values[(len(values)-1)//2]),
                    "p95_bps":str(values[min(len(values)-1,(len(values)*95+99)//100-1)]),
                    "session_start_msc":session.start_msc,"session_end_msc":session.end_msc,
                    "observed_at_msc":now,"last_tick_msc":prior[-1][0],"source":"OBSERVED_BID_ASK",
                    "coverage_ms":prior[-1][0]-prior[0][0]}
            if not q or quote.time_msc>q[-1][0]:q.append((quote.time_msc,quote.bps))
            return result
        except (AttributeError,ValueError,ArithmeticError,TypeError):return None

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


def session_spread(monitor,bot,key,tick,point,now,*,info=None,profile=None,stream=None,epoch=None,
                   verified=True,time_offset=None):
    """Return observations only for the verified account's current trading segment."""
    if not verified:
        for identity in list(monitor.normalized_spreads):
            if identity[0]==key:del monitor.normalized_spreads[identity]
        return None
    if bot.calendar_key!=key or not bot.calendar:return None
    session=bot.calendar.session_at(now)
    if not session:return None
    normalized=None
    if info is not None and profile and profile.get("fingerprint"):
        identity=(key,profile["fingerprint"],stream,epoch,session.start_msc,time_offset)
        normalized=monitor.observe_normalized(identity,tick,info,now,profile["scope"],profile["fingerprint"],session)
    summary=monitor.observe_spread(key,tick,point,now,session_start_msc=session.start_msc)
    if summary and normalized:summary.update(normalized)
    return {**summary,"session_end_msc":session.end_msc} if summary else None
