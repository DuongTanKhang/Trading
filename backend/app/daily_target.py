"""Closed-trade daily KPI. Broker session days and immutable latch records only."""
from dataclasses import dataclass, asdict
from decimal import Decimal, InvalidOperation
from .analysis_trace import stable_id


@dataclass(frozen=True)
class DailyTargetResult:
    state: str
    target: Decimal | None
    realized: Decimal | None
    progress_percent: Decimal | None
    block_new_entries: bool
    reason: str | None = None

    def public(self):
        return {k:str(v) if isinstance(v,Decimal) else v for k,v in asdict(self).items()}


def broker_day_equity(store,key,calendar,now,equity=None,currency=None):
    """Shared broker-day risk baseline across styles. Never infer it from a later tick."""
    session=calendar.session_at(now) if calendar else None
    if not session:return None
    first=min(s.start_msc for s in calendar.sessions if s.trading_day==session.trading_day)
    account_key=(key[0],"ACCOUNT",currency) if currency else key
    uid=stable_id("broker-day-equity",*account_key,session.trading_day)
    row=store.get(*account_key,"broker-day-equity",uid)
    if not row and equity is not None and first<=now<first+1000:
        try:
            value=Decimal(str(equity))
            if value.is_finite() and value>0:
                store.append(*account_key,"broker-day-equity",uid,{"equity":str(value),"observed_at_msc":now,
                             "currency":currency,"source":"WORKER_BOUNDARY_OBSERVATION"})
                row=store.get(*account_key,"broker-day-equity",uid)
        except (ValueError,InvalidOperation):pass
    return (row or {}).get("equity")


def daily_target(*,mode,value,opening_equity,realized_net,evidence_complete,already_latched):
    if already_latched:return DailyTargetResult("TARGET_REACHED",None,None,None,True)
    if mode=="OFF":return DailyTargetResult("DISABLED",None,None,None,False)
    if not evidence_complete or realized_net is None:
        return DailyTargetResult("TARGET_UNVERIFIED",None,None,None,True,"HISTORY_INCOMPLETE")
    try:
        amount,realized=Decimal(str(value)),Decimal(str(realized_net))
        if mode=="MONEY":target=amount
        elif mode=="EQUITY_PERCENT":
            if opening_equity is None:return DailyTargetResult("TARGET_UNVERIFIED",None,None,None,True,"OPENING_EQUITY_MISSING")
            equity=Decimal(str(opening_equity))
            if not equity.is_finite() or equity<=0:raise ValueError()
            target=equity*amount/100
        else:raise ValueError()
        if not all(x.is_finite() for x in (amount,realized,target)) or target<=0:raise ValueError()
        reached=realized>=target
        return DailyTargetResult("TARGET_REACHED" if reached else "IN_PROGRESS",target,realized,
                                 realized*100/target,reached)
    except (ValueError,InvalidOperation):
        return DailyTargetResult("TARGET_UNVERIFIED",None,None,None,True)


def evaluate(store, key, cfg, calendar, now, mode, evidence, equity=None):
    """key is account/slot/symbol. Separate demo and shadow, style and variant."""
    if mode=="SHADOW":
        return shadow_target(store,key,cfg,now,evidence,equity)
    day=calendar.session_at(now).trading_day if calendar and calendar.session_at(now) else None
    target_mode=cfg.get("daily_target_mode","OFF")
    variant=cfg.get("research_entry_variant") or cfg.get("scalp_variant") or ""
    if not day:
        prior=store.page(*key,"daily-target-latch",200)["rows"]
        latched=any(r.get("scope",mode)==mode and r.get("style",cfg.get("active_style") or "LEGACY")==
                    (cfg.get("active_style") or "LEGACY") and
                    r.get("variant",variant)==variant for r in prior)
        result=daily_target(mode=target_mode,value=cfg.get("daily_target_value"),opening_equity=None,
                realized_net=None,evidence_complete=False,already_latched=latched).public()
        if not latched and target_mode!="OFF":result["reason"]="MISSING_CALENDAR"
        return {**result,
                "trading_day":None,"count":0,"scope":mode}
    identity=(*key,cfg.get("active_style") or "LEGACY",variant,mode,day)
    latch_id=stable_id("daily-target-latch",identity)
    baseline_id=stable_id("daily-target-equity",identity)
    latch=store.get(*key,"daily-target-latch",latch_id)
    baseline=store.get(*key,"daily-target-equity",baseline_id) if mode!="DEMO" else None
    first=min(s.start_msc for s in calendar.sessions if s.trading_day==day)
    if mode=="DEMO":
        shared=broker_day_equity(store,key,calendar,now,equity,cfg.get("_account_currency"))
        baseline={"equity":shared} if shared else None
    # Only an observation at the verified day boundary can establish opening equity.
    if mode!="DEMO" and not baseline and equity is not None and first<=now<first+1000:
        try:
            e=Decimal(str(equity))
            if e.is_finite() and e>0:
                store.append(*key,"daily-target-equity",baseline_id,{"equity":str(e),"observed_at_msc":now})
                baseline=store.get(*key,"daily-target-equity",baseline_id)
        except (ValueError,InvalidOperation):pass
    result=daily_target(mode=target_mode,value=cfg.get("daily_target_value"),
        opening_equity=(baseline or {}).get("equity"),realized_net=evidence.get("net"),
        evidence_complete=evidence.get("complete") is True,already_latched=bool(latch))
    if result.state=="DISABLED" and evidence.get("complete") and evidence.get("net") is not None:
        result=DailyTargetResult("DISABLED",None,Decimal(str(evidence["net"])),None,False)
    if result.state=="TARGET_REACHED" and not latch:
        store.append(*key,"daily-target-latch",latch_id,{"day":day,"at":now,"scope":mode,
            "style":cfg.get("active_style") or "LEGACY","variant":variant,**result.public()})
    if latch:
        target=Decimal(latch["target"]) if latch.get("target") else None
        realized=Decimal(str(evidence["net"])) if evidence.get("complete") and evidence.get("net") is not None else None
        result=DailyTargetResult("TARGET_REACHED",target,realized,
                                 realized*100/target if realized is not None and target else None,True)
    return {**result.public(),"trading_day":day,"count":evidence.get("count",0),"scope":mode,
            "opening_equity":(baseline or {}).get("equity"),"evidence_complete":evidence.get("complete") is True,
            "cost_basis":evidence.get("cost_basis"),
            "reason":("OPENING_EQUITY_MISSING" if result.state=="TARGET_UNVERIFIED" and
                target_mode=="EQUITY_PERCENT" and not baseline else
                evidence.get("reason") or result.reason)}


def shadow_target(store,key,cfg,now,evidence,equity):
    """Simulation uses one explicit UTC day for KPI, loss and entry quota."""
    ledger=cfg.get("_shadow_ledger")
    start=now//86400000*86400000
    day=f"UTC:{start}"
    mode=cfg.get("daily_target_mode","OFF")
    if not ledger:
        return {**DailyTargetResult("TARGET_UNVERIFIED",None,None,None,True,"SHADOW_LEDGER_REQUIRED").public(),
                "scope":"SHADOW","trading_day":day}
    identity=(ledger,"SHADOW_KPI_V2",day)
    latch_id=stable_id("shadow-target-latch",identity)
    baseline_id=stable_id("shadow-target-equity",identity)
    latch=store.get(*key,"daily-target-latch",latch_id)
    baseline=store.get(*key,"shadow-day-equity",stable_id("shadow-day-equity",ledger,start))
    # An unscoped V3.6 latch cannot safely be assigned to a different book.
    # If it may belong to this day, retain the uncertainty until the day changes.
    if not latch:
        from .learning_engine import all_rows
        ambiguous=any(r.get("scope")=="SHADOW" and not r.get("virtual_ledger") and
            r.get("style")== (cfg.get("active_style") or "LEGACY") and
            r.get("variant","")== (cfg.get("research_entry_variant") or cfg.get("scalp_variant") or "") and
            start<=r.get("at",0)<=now for r in all_rows(store,*key,"daily-target-latch"))
        if ambiguous:
            return {**DailyTargetResult("TARGET_UNVERIFIED",None,None,None,True,"TARGET_DAY_UNRESOLVED").public(),
                    "scope":"SHADOW","trading_day":day,"day_basis":"UTC_DAY_EXPLICIT"}
    result=daily_target(mode=mode,value=cfg.get("daily_target_value"),
        opening_equity=(baseline or {}).get("equity"),realized_net=evidence.get("net"),
        evidence_complete=evidence.get("complete") is True,already_latched=bool(latch))
    if result.state=="TARGET_REACHED" and not latch:
        store.append(*key,"daily-target-latch",latch_id,{"scope":"SHADOW","virtual_ledger":ledger,
            "day":day,"at":now,"policy":"SHADOW_KPI_V2",**result.public()})
    if latch:
        target=Decimal(latch["target"]) if latch.get("target") else None
        realized=Decimal(str(evidence["net"])) if evidence.get("complete") and evidence.get("net") is not None else None
        result=DailyTargetResult("TARGET_REACHED",target,realized,realized*100/target if realized is not None and target else None,True)
    return {**result.public(),"scope":"SHADOW","trading_day":day,"day_basis":"UTC_DAY_EXPLICIT",
            "opening_equity":(baseline or {}).get("equity"),"count":evidence.get("count",0),
            "cost_basis":evidence.get("cost_basis")}


def shadow_evidence(store,key,cfg,calendar,now,style_binding):
    from .learning_engine import all_rows
    ledger=cfg.get("_shadow_ledger")
    if not ledger:return {"complete":False,"reason":"SHADOW_LEDGER_REQUIRED"}
    first=now//86400000*86400000
    end=first+86400000
    cost=cfg.get("cost_model") or {}
    basis="DEMO_SPREAD_ONLY" if cost.get("demo_assumption") else "VERIFIED_COSTS" if cost.get("verified") else None
    if not basis:return {"complete":False,"cost_basis":"UNVERIFIED"}
    rows=[r for r in all_rows(store,*key,"closed") if r.get("mode")=="SHADOW" and r.get("cost_basis")==basis
          and r.get("trading_style")==cfg.get("active_style")
          and (r.get("scalp_variant") or "")==(cfg.get("scalp_variant") or "")
          and (r.get("virtual_ledger")==cfg["_shadow_ledger"] if cfg.get("_shadow_ledger") else
               str(r.get("namespace") or "").startswith("active:"))
          and (not cfg.get("research_entry_variant") or
               str(r.get("version") or "").endswith(":"+cfg["research_entry_variant"]))
          and first<= (r.get("closed_at") or 0)<end and r["closed_at"]<=now]
    complete={r.get("journey_id") for r in rows if r.get("data_quality")=="COMPLETE" and r.get("net_pnl") is not None}
    rows=[r for r in rows if r.get("data_quality")=="COMPLETE" or r.get("journey_id") not in complete]
    if any(r.get("data_quality")!="COMPLETE" or r.get("net_pnl") is None for r in rows):
        return {"complete":False,"count":len(rows)}
    return {"complete":True,"count":len(rows),"cost_basis":basis,
            "net":str(sum((Decimal(str(r["net_pnl"])) for r in rows),Decimal(0)))}


def demo_evidence(intents, *, key, cfg, calendar, now, deals, positions, offset, history_fresh):
    """Reconcile linked entries against the fresh broker history. Manual cash flows never count."""
    import json
    from .trade_review import reconcile_deals
    day=calendar.session_at(now) if calendar else None
    if not day or not history_fresh or deals is None or positions is None or offset is None:
        return {"complete":False}
    first=min(s.start_msc for s in calendar.sessions if s.trading_day==day.trading_day)
    end=max(s.end_msc for s in calendar.sessions if s.trading_day==day.trading_day)
    saved=intents.history(key[0])
    merged={d["ticket"]:d for d in (saved or {}).get("rows",[]) if d.get("ticket") is not None}
    merged.update({d["ticket"]:d for d in deals if d.get("ticket") is not None})
    normalized=[{**d,"time_msc":d["time_msc"]-offset} if d.get("time_msc") else d for d in merged.values()]
    with intents.db() as c:
        links=c.execute("""SELECT l.payload,i.request,i.result,i.status,i.created FROM intent_links l
          JOIN intents i ON i.id=l.intent_id WHERE l.account_key=? AND l.slot=? AND l.symbol=?""",key).fetchall()
    total=Decimal(0);count=0;seen=set()
    for link in links:
        plan=json.loads(link["payload"])
        if (plan.get("trading_style") or "LEGACY")!=(cfg.get("active_style") or "LEGACY"):continue
        if (plan.get("scalp_variant") or "")!=(cfg.get("scalp_variant") or ""):continue
        if link["status"] in ("CANCELLED","CHECK_REJECTED"):continue
        if link["status"] not in ("FILLED","RECONCILED"):return {"complete":False}
        request=json.loads(link["request"]);result=json.loads(link["result"]) if link["result"] else {}
        entries=[d for d in normalized if d.get("symbol")==key[2] and d.get("magic")==cfg["magic"]
                 and d.get("entry")==0 and ((request.get("comment") and d.get("comment")==request["comment"]) or
                 (result.get("deal") and d.get("ticket")==result["deal"]))]
        if any(not d.get("time_msc") or d["time_msc"]>now for d in entries):return {"complete":False}
        ids={d.get("position_id") for d in entries if d.get("position_id")}
        if len(ids)!=1:return {"complete":False}
        pid=ids.pop()
        if pid in seen:return {"complete":False}
        seen.add(pid)
        if any(p.get("identifier")==pid or p.get("ticket")==pid for p in positions):continue
        summary=reconcile_deals(normalized,position_id=pid,symbol=key[2],magic=cfg["magic"])
        if summary.get("state")!="CLOSED" or summary.get("data_quality")!="COMPLETE":
            return {"complete":False}
        times=[d.get("time_msc") for d in summary["exit_deals"]]
        if not times or any(t is None or t>now for t in times):return {"complete":False}
        if first<=max(times)<end:
            total+=Decimal(summary["net_pnl"]);count+=1
    return {"complete":True,"net":str(total),"count":count,"cost_basis":"BROKER_DEALS"}
