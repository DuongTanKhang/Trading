"""Local, account-fenced bot research API. This module never owns an MT5 session."""
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
import time, uuid
from fastapi import APIRouter, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field
from .advanced import IDS
from . import quad_market as market, demo_state as state
from .bot_store import BotStore, validate_config
from . import strategy_versions, learning_engine

router=APIRouter()
_jobs=ThreadPoolExecutor(max_workers=1,thread_name_prefix="bot-learning")
_replay_slot=BoundedSemaphore(1)

def scope(slot):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
    from .signal_api import scope as get_scope
    key,view=get_scope(slot)
    symbol=view.get("symbol")
    if not key or not symbol or not view.get("connected") or view.get("_account_key")!=key:
        raise HTTPException(409,"Verified account and symbol required")
    real=view.get("account_mode")=="REAL_READ_ONLY"
    store=BotStore(state.ROOT/("bots-real.sqlite" if real else "bots.sqlite"))
    return (key,slot,symbol),view,real,store

def snapshot(slot,key,view):
    raw=market.read(slot,"bot",{}) or {}
    if (raw.get("account_key")!=key[0] or raw.get("symbol")!=key[2] or
        any(raw.get(k)!=view.get(k) for k in ("stream_id","stream_epoch","generation")) or
        not 0<=int(time.time()*1000)-raw.get("updated_at_msc",0)<=10000):
        return None
    return {k:v for k,v in raw.items() if k!="account_key"}

def local(request):
    from .main import local_mutation
    local_mutation(request)

def bad(exc):
    raise HTTPException(409 if str(exc)=="CONFIG_REVISION_CONFLICT" else 422,str(exc)) from None

class ConfigBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(ge=0)
    config:dict
    confirmation:str=""

class ControlBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:str
    nonce:str=Field(min_length=1,max_length=64)
    revision:int=Field(ge=0)
    confirmation:str=""


@router.post("/api/demo/{slot}/bot/shadow-control")
def shadow_control(slot:str,body:ControlBody,request:Request):
    """Simulation-only control, including for a read-only real market connection."""
    local(request)
    key,view,real,store=scope(slot)
    snap=snapshot(slot,key,view)
    if not snap or snap.get("shadow_nonce")!=body.nonce or snap.get("mode")!="SHADOW":
        raise HTTPException(409,"SHADOW_SESSION_CHANGED")
    if snap.get("config_revision")!=body.revision:
        raise HTTPException(409,"CONFIG_REVISION_CONFLICT")
    if body.action not in ("PAUSE","KILL","RESUME"):raise HTTPException(422,"INVALID_SHADOW_CONTROL")
    from .shadow_ledger import set_control,slot_control_id
    try:return set_control(store,key,slot_control_id(key),body.action,body.revision)
    except ValueError as exc:bad(exc)


class ShadowCohortBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    nonce:str=Field(min_length=1,max_length=64)
    revision:int=Field(ge=0)
    initial_equity:str=Field(min_length=1,max_length=32)
    confirmation:str


@router.post("/api/demo/{slot}/bot/shadow-cohort")
def shadow_cohort(slot:str,body:ShadowCohortBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    snap=snapshot(slot,key,view)
    if not snap or snap.get("shadow_nonce")!=body.nonce or snap.get("mode")!="SHADOW":
        raise HTTPException(409,"SHADOW_SESSION_CHANGED")
    if body.confirmation!="NEW SHADOW COHORT":raise HTTPException(422,"CONFIRM_NEW_SHADOW_COHORT")
    cfg=store.config(*key)
    if (cfg["revision"]!=body.revision or not snap.get("shadow_ledger_ref") or
        not snap.get("instrument_binding") or cfg.get("profile_binding")!=snap["instrument_binding"]):
        raise HTTPException(409,"SHADOW_BINDING_REQUIRED")
    from .shadow_ledger import new_cohort
    try:
        return new_cohort(store,key,style=cfg.get("active_style"),
            variant=cfg.get("research_entry_variant") or cfg.get("scalp_variant"),lane="PRIMARY",
            initial=body.initial_equity,costs=snap.get("shadow_cost_model"),profile=snap["instrument_binding"],
            revision=body.revision,expected_ledger=snap["shadow_ledger_ref"])
    except ValueError as exc:bad(exc)

class ProfileApproval(BaseModel):
    model_config=ConfigDict(extra="forbid")
    fingerprint:str=Field(min_length=24,max_length=24)
    confirmation:str=""

class DemoCostApproval(BaseModel):
    model_config=ConfigDict(extra="forbid")
    fingerprint:str=Field(min_length=24,max_length=24)
    enabled:bool
    confirmation:str

class SpreadApproval(BaseModel):
    model_config=ConfigDict(extra="forbid")
    scope:str
    fingerprint:str
    binding:str
    previous_id:str|None=None
    max_bps:str
    max_price:str|None=None
    confirmation:str

class CalendarImport(BaseModel):
    model_config=ConfigDict(extra="forbid")
    fingerprint:str
    row:dict
    document_base64:str=Field(max_length=2_666_672)
    confirmation:str

class CalendarDocumentImport(BaseModel):
    model_config=ConfigDict(extra="forbid")
    scope:str=Field(min_length=64,max_length=64)
    role:str=Field(max_length=40)
    url:str=Field(max_length=300)
    captured_at_msc:int=Field(gt=0)
    html_base64:str=Field(max_length=2_666_672)
    confirmation:str

@router.get("/api/demo/{slot}/calendar")
def get_calendar(slot:str):
    key,view,real,_=scope(slot)
    from .session_calendar import calendar_status,calendar_gate
    from .broker_calendar.service import context_for,binding_for,service
    ctx=context_for(slot)
    if ctx:service.ensure(ctx)
    now=int(time.time()*1000)
    cal,status=calendar_status(key[0],key[2],now,binding=binding_for(ctx))
    _,_,session=calendar_gate(cal,now)
    next_session=next((s for s in cal.sessions if s.start_msc>now),None) if cal else None
    template=(ctx or {}).get("template") or {}
    from .broker_calendar.repository import CalendarRepository
    head=CalendarRepository().head(ctx["scope"]) if ctx else None
    head=head or {}
    detail=head.get("status") or {}
    from .broker_calendar.providers import hfm
    group=hfm.asset_group(ctx["symbol"],ctx["metadata"]) if ctx else None
    supported=bool(ctx and group and hfm.matches_server(ctx["server"]))
    role_details={r["role"]:r for r in detail.get("source_roles",[])}
    roles=[{**role_details.get(role,{"role":role,"state":"PENDING","url":hfm.ROLE_URLS[role][0]}),
            "urls":list(hfm.ROLE_URLS[role])} for role in hfm.roles(group,ctx["symbol"])] if supported else []
    from .broker_calendar.service import clock_matches
    proof=(ctx or {}).get("time_proof") or {}
    regular=detail.get("regular_research",[]) if (ctx and clock_matches(ctx.get("template"))
        and proof.get("status")=="VERIFIED" and proof.get("binding")==ctx["template"].get("clock_binding")
        and detail.get("regular_identity")==ctx["identity"] and now<detail.get("regular_expires_msc",0)) else []
    from datetime import datetime,timezone
    from .mt5_native_session import native_context,native_dated_status
    native,native_status=native_context(template,binding_for(ctx),key[0],key[2],now,
        dated=cal,dated_status=native_dated_status(status,binding_for(ctx),key[0],key[2]))
    off=(ctx or {}).get("time_proof",{}).get("observed_server_offset_ms") if (
        proof.get("status")=="VERIFIED" and template.get("clock_verified") and
        proof.get("binding")==template.get("clock_binding")) else None
    proposal=service.repo.proposal(head["proposal_id"]) if head.get("proposal_id") else None
    if proposal and proposal.get("identity")!=(ctx or {}).get("identity"):proposal=None
    approved,_=service.repo.approved(ctx["scope"]) if ctx else (None,None)
    dated=approved[0] if approved and status in ("VERIFIED_DATED","MARKET_CLOSED",
        "MAINTENANCE_RESTRICTED","COVERAGE_INCOMPLETE","EXPIRED") else None
    next_start=next((s["start_msc"] for s in (dated or {}).get("sessions",[])
                     if s["start_msc"]>now),None)
    return {"status":status,"session":session,"source":cal.source if cal else None,
            "verified_at_msc":cal.known_at_msc if cal else None,
            "coverage_end_msc":cal.coverage_end_msc if cal else
                max((w[1] for w in dated["coverage"]),default=None) if dated else None,
            "coverage":(dated or {}).get("coverage",[]),
            "restrictions":(dated or {}).get("restrictions",[]),
            "next_start_msc":next_session.start_msc if next_session else next_start,
            "template":{k:template.get(k) for k in ("kind","sample_utc_ms","clock_verified",
                         "observed_server_offset_ms")} if template else None,
            "provider":(head.get("status") or {}).get("provider"),
            "proposal_status":(head.get("status") or {}).get("state","WAIT_MT5_WEEKLY_TEMPLATE"),
            "reason":(head.get("status") or {}).get("reason"),
            "failed_url":(head.get("status") or {}).get("failed_url"),
            "retry_after_msc":(head.get("status") or {}).get("retry_after_msc"),
            "source_roles":roles,"import_scope":ctx["scope"] if supported and not real else None,
            "regular_research":regular,"utc_now_msc":now,
            "broker_date":datetime.fromtimestamp((now+off)/1000,timezone.utc).date().isoformat() if off is not None else None,
            "native_status":native_status,"native_session":native.public(now) if native else None,
            "native_weekly":{k:template.get(k,[]) for k in ("trade","quote")} if template else None,
            "server_offset_ms":off,"demo_verified":bool(not real and view.get("demo_verified")),
            "native_permissions":view.get("native_permissions") or {},
            "symbol_trade_mode":((ctx or {}).get("metadata",{}).get("specifications") or {}).get("trade_mode"),
            "maintenance_conflict":(head.get("status") or {}).get("maintenance_conflict",False),
            "sources":(head.get("status") or {}).get("sources",[]),
            "source_urls":(head.get("status") or {}).get("source_urls",[]),
            "notices":(head.get("status") or {}).get("notices",[]),
            "proposal_id":head.get("proposal_id") if proposal and detail.get("state")=="PROPOSAL_READY" else None,
            "approved_revision":head.get("generation") if head.get("approved_id") else None,
            "real_read_only":real}

@router.post("/api/demo/{slot}/calendar/documents/import")
def import_calendar_document(slot:str,body:CalendarDocumentImport,request:Request):
    import base64,binascii
    local(request)
    _,view,real,_=scope(slot)
    from .broker_calendar.service import context_for,service,now_ms
    from .broker_calendar.providers import hfm
    from .broker_calendar.sources import browser_capture
    ctx=context_for(slot)
    if real or not view.get("demo_verified") or not ctx or ctx["scope"]!=body.scope:
        raise HTTPException(409,"CURRENT_DEMO_SCOPE_REQUIRED")
    group=hfm.asset_group(ctx["symbol"],ctx["metadata"])
    if not hfm.matches_server(ctx["server"]) or not group or body.role not in hfm.roles(group,ctx["symbol"]):
        raise HTTPException(422,"SOURCE_ROLE_UNSUPPORTED")
    if body.confirmation!="REVIEWED OFFICIAL BROWSER CAPTURE":
        raise HTTPException(422,"SOURCE_REVIEW_REQUIRED")
    try:
        raw=base64.b64decode(body.html_base64,validate=True)
        doc=browser_capture(service.repo,role=body.role,url=body.url,raw=raw,captured=body.captured_at_msc,
                            now=now_ms(),scope=ctx["scope"],group=group,symbol=ctx["symbol"])
    except (ValueError,binascii.Error,UnicodeError) as exc:bad(exc)
    with service.lock:
        service.attempts.pop(ctx["scope"],None)
    _,queued=service.ensure(ctx,force=True)
    return {"state":"SOURCE_CAPTURE_RECORDED","sha256":doc.sha256,"queued":queued,
            "expires_at_msc":doc.expires_at_msc}

@router.post("/api/demo/{slot}/calendar/refresh")
def refresh_calendar(slot:str,request:Request):
    local(request)
    scope(slot)
    from .broker_calendar.service import context_for,service
    ctx=context_for(slot)
    if not ctx:raise HTTPException(409,"CURRENT_INSTRUMENT_REQUIRED")
    rid,queued=service.ensure(ctx,force=True)
    return {"request_id":rid,"queued":queued,"state":"QUEUED" if queued else "RATE_LIMITED_OR_RUNNING"}

@router.get("/api/demo/{slot}/calendar/proposal")
def calendar_proposal(slot:str):
    scope(slot)
    from .broker_calendar.service import context_for,service
    ctx=context_for(slot)
    head=service.repo.head(ctx["scope"]) if ctx else None
    pid=(head or {}).get("proposal_id")
    p=service.repo.proposal(pid) if pid else None
    if not p or p["identity"]!=ctx["identity"]:
        raise HTTPException(409,"CALENDAR_PROPOSAL_UNAVAILABLE")
    fields=("server","symbol","fingerprint","identity","created_at_msc","coverage","sessions",
            "quote_sessions","restrictions","overrides","sources","timezone_rule",
            "uncovered_transition_dates","published_offset_seconds","notices")
    return {"proposal_id":pid,**{k:p[k] for k in fields}}

@router.get("/api/demo/{slot}/calendar/source/{sha}")
def calendar_source(slot:str,sha:str):
    scope(slot)
    from .broker_calendar.service import context_for,service
    from .broker_calendar.providers.base import parse_html
    ctx=context_for(slot)
    head=service.repo.head(ctx["scope"]) if ctx else None
    allowed=set()
    if head:
        allowed.update(d["sha256"] for d in (head.get("status") or {}).get("sources",[]))
    for key in ("proposal_id","approved_id"):
        p=service.repo.proposal(head[key]) if head and head.get(key) else None
        if p:allowed.update(d["sha256"] for d in p["sources"])
    if sha not in allowed:raise HTTPException(404,"SOURCE_NOT_FOUND")
    raw=service.repo.document(sha)
    if raw is None:raise HTTPException(404,"SOURCE_NOT_FOUND")
    return {"sha256":sha,"text":" ".join(" ".join(parse_html(raw).text).split())[:100000]}

class CalendarApproval(BaseModel):
    model_config=ConfigDict(extra="forbid")
    proposal_id:str=Field(min_length=64,max_length=64)
    identity:dict
    confirmation:str

@router.post("/api/demo/{slot}/calendar/approve")
def approve_calendar(slot:str,body:CalendarApproval,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    if real or not view.get("demo_verified") or view.get("account_mode")!="DEMO":
        raise HTTPException(403,"VERIFIED_DEMO_REQUIRED")
    if body.confirmation!="APPROVE BROKER CALENDAR":
        raise HTTPException(422,"EXPLICIT_CALENDAR_APPROVAL_REQUIRED")
    from .broker_calendar.service import context_for,service
    ctx=context_for(slot)
    if not ctx or ctx["identity"]!=body.identity:
        raise HTTPException(409,"CALENDAR_PROPOSAL_CHANGED")
    try:
        # Stop any prior start command before changing the approved schedule.
        state.command(slot,False)
        command=store.command(*key)
        if command:
            store.control(*key,command["nonce"],"PAUSE",store.config(*key)["revision"])
        generation=service.approve(ctx,body.proposal_id,body.identity)
    except ValueError as exc:bad(exc)
    return {"state":"REARM_REQUIRED","revision":generation}

@router.post("/api/demo/{slot}/calendar/import")
def import_calendar(slot:str,body:CalendarImport,request:Request):
    local(request)
    key,view,real,_=scope(slot)
    if real or not view.get("demo_verified"):raise HTTPException(403,"VERIFIED_DEMO_REQUIRED")
    p=research_profile(slot,key,view)
    if not p or p.get("fingerprint")!=body.fingerprint:raise HTTPException(409,"CURRENT_INSTRUMENT_REQUIRED")
    from .broker_calendar.service import context_for
    ctx=context_for(slot)
    template=(ctx or {}).get("template") or {}
    proof=(ctx or {}).get("time_proof") or {}
    if (not ctx or not template.get("clock_verified") or proof.get("status")!="VERIFIED"
        or not proof.get("binding") or proof["binding"]!=template.get("clock_binding")
        or proof.get("observed_server_offset_ms")!=template.get("observed_server_offset_ms")):
        raise HTTPException(409,"VERIFIED_NATIVE_CLOCK_REQUIRED")
    if body.confirmation!="APPROVE DATED CALENDAR":raise HTTPException(422,"EXPLICIT_CALENDAR_APPROVAL_REQUIRED")
    import base64,binascii
    from .session_calendar import install_reviewed_calendar
    try:
        doc=base64.b64decode(body.document_base64,validate=True)
        if body.row.get("account_key",key[0])!=key[0] or body.row.get("symbol",key[2])!=key[2]:
            raise ValueError("CALENDAR_SCOPE_MISMATCH")
        row={**body.row,"account_key":key[0],"symbol":key[2],"verified":True,
             "calendar_binding":{**ctx["identity"],"clock_binding":proof["binding"]}}
        state.command(slot,False)
        digest=install_reviewed_calendar(row,doc,key[0],key[2],int(time.time()*1000))
    except (ValueError,binascii.Error) as exc:bad(exc)
    return {"state":"REARM_REQUIRED","source_hash":digest}

@router.post("/api/demo/{slot}/spread-policy/approve")
def approve_spread_policy(slot:str,body:SpreadApproval,request:Request):
    local(request)
    key,view,real,_=scope(slot)
    if real or not view.get("demo_verified") or view.get("account_mode")!="DEMO":
        raise HTTPException(403,"VERIFIED_DEMO_REQUIRED")
    if body.confirmation!="APPROVE SPREAD POLICY":
        raise HTTPException(422,"EXPLICIT_SPREAD_APPROVAL_REQUIRED")
    p=research_profile(slot,key,view)
    if (not p or not p.get("policy_approved") or not p.get("binding") or
        (p.get("scope"),p.get("fingerprint"),p.get("binding"))!=(body.scope,body.fingerprint,body.binding)):
        raise HTTPException(409,"CURRENT_INSTRUMENT_REQUIRED")
    from .research_evidence import EvidenceStore
    from .spread_policy import approved_policy,approve_normalized
    store=EvidenceStore()
    current=approved_policy(store,body.scope,body.fingerprint)
    if (current or {}).get("id")!=body.previous_id:
        raise HTTPException(409,"SPREAD_POLICY_SCOPE_CHANGED")
    try:policy=approve_normalized(store,body.scope,body.fingerprint,body.max_bps,body.max_price)
    except ValueError as exc:bad(exc)
    state.command(slot,False)
    market.write(slot,"research-check",{"id":uuid.uuid4().hex,"account_key":key[0],"symbol":key[2]})
    return {"policy":policy,"state":"REARM_REQUIRED"}

def research_profile(slot,key,view):
    p=market.read(slot,"research-profile",{}) or {}
    if (p.get("account_key")!=key[0] or p.get("symbol")!=key[2] or
        p.get("stream_id")!=view.get("stream_id") or p.get("stream_epoch")!=view.get("stream_epoch") or
        not 0<=int(time.time()*1000)-p.get("updated_at_msc",0)<75000):return None
    return p

@router.get("/api/demo/{slot}/research-profile")
def get_research_profile(slot:str):
    key,view,real,_=scope(slot)
    p=research_profile(slot,key,view)
    spread=None
    quote=None
    if p:
        try:
            from types import SimpleNamespace
            from .spread_policy import make_spread_quote
            spec=p["metadata"]["specifications"]
            proof=view.get("bot_time_verification") or {}
            if proof.get("status")=="VERIFIED":
                tick=SimpleNamespace(bid=view.get("bid"),ask=view.get("ask"),
                    time_msc=proof.get("normalized_tick_time_msc"))
                info=SimpleNamespace(point=spec["point"],trade_tick_size=spec["trade_tick_size"])
                quote=make_spread_quote(tick,info,int(time.time()*1000),int(p["limits"]["max_tick_age_sec"])*1000)
                legacy_bps=(__import__("decimal").Decimal(p["limits"]["max_spread_points"])*quote.point/
                            ((quote.bid+quote.ask)/2)*10000)
                spread={**quote.public(),"legacy_equivalent_bps":str(legacy_bps)}
        except (KeyError,ValueError,TypeError,ArithmeticError):pass
    from .spread_policy import spread_proposal
    proposal=spread_proposal(quote,p.get("spread_distribution") if p else None,p,int(time.time()*1000))
    return {"profile":{k:v for k,v in p.items() if k!="account_key"} if p else None,
            "time_verification":view.get("bot_time_verification") or
                (market.read(slot,"market",{}) or {}).get("time_verification"),"real_read_only":real,
            "spread_snapshot":spread,"spread_proposal":proposal}

@router.post("/api/demo/{slot}/research-check")
def research_check(slot:str,request:Request):
    local(request);key,view,_,_=scope(slot)
    nonce=uuid.uuid4().hex
    market.write(slot,"research-check",{"id":nonce,"account_key":key[0],"symbol":key[2]})
    return {"request_id":nonce,"state":"REQUESTED"}

@router.post("/api/demo/{slot}/demo-cost-assumption")
def demo_cost_assumption(slot:str,body:DemoCostApproval,request:Request):
    local(request);key,view,real,_=scope(slot)
    if real or not view.get("demo_verified") or view.get("account_mode")!="DEMO":
        raise HTTPException(403,"VERIFIED_DEMO_REQUIRED")
    from .demo_cost_assumption import CONFIRMATION,set_enabled
    if body.confirmation!=CONFIRMATION:raise HTTPException(422,"EXPLICIT_DEMO_ASSUMPTION_REQUIRED")
    p=research_profile(slot,key,view)
    if not p or p.get("fingerprint")!=body.fingerprint or not p.get("cost_scope"):
        raise HTTPException(409,"CURRENT_INSTRUMENT_REQUIRED")
    state.command(slot,False)
    set_enabled(p["cost_scope"],p["fingerprint"],body.enabled)
    market.write(slot,"research-check",{"id":uuid.uuid4().hex,"account_key":key[0],"symbol":key[2]})
    return {"state":"DEMO_ASSUMPTION_RECORDED" if body.enabled else "DEMO_ASSUMPTION_DISABLED"}

@router.post("/api/demo/{slot}/research-policy/approve")
def approve_research_policy(slot:str,body:ProfileApproval,request:Request):
    local(request);key,view,real,_=scope(slot)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if body.confirmation!="APPROVE HARD LIMITS":raise HTTPException(422,"Explicit hard limit approval required")
    p=research_profile(slot,key,view)
    from .instrument_profile import approve_policy
    try:approve_policy(p,body.fingerprint)
    except ValueError as exc:bad(exc)
    state.command(slot,False)
    market.write(slot,"research-check",{"id":uuid.uuid4().hex,"account_key":key[0],"symbol":key[2]})
    return {"state":"APPROVAL_RECORDED"}

@router.get("/api/demo/{slot}/bot")
def bot(slot:str):
    key,view,real,store=scope(slot)
    cfg=store.config(*key)
    from dataclasses import asdict
    from .trading_styles import STYLE_POLICIES
    from .scalp_policy import SCALP_POLICIES
    from .method_entries import VARIANTS,VERSION as METHOD_VERSION
    return {"snapshot":snapshot(slot,key,view),"config":cfg,
            "style_policies":{s.value:asdict(p) for s,p in STYLE_POLICIES.items()},
            "scalp_policies":{name:asdict(p) for name,p in SCALP_POLICIES.items()},
            "research_variants":list(VARIANTS.get(slot,())),"research_entry_version":METHOD_VERSION,
            "demo_validation":"DIRECT_DEMO_ENABLED" if cfg.get("demo_direct") and not cfg.get("scalp_variant") else
                ("APPROVED_FOR_DEMO" if strategy_versions.demo_eligible(store,*key,cfg)
                 else "STYLE_VALIDATION_PENDING") if cfg.get("active_style") else
                "APPROVED_FOR_DEMO" if strategy_versions.approved(store,*key,cfg["version"]) else "DEMO_VALIDATION_PENDING",
            "currency":view.get("currency"),
            "equity":view.get("equity"),"balance":view.get("balance"),"real_read_only":real}

@router.get("/api/demo/{slot}/bot/config")
def config(slot:str):
    key,_,_,store=scope(slot)
    return store.config(*key)

@router.post("/api/demo/{slot}/bot/config")
def save_config(slot:str,body:ConfigBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    try:
        values=dict(body.config)
        p=research_profile(slot,key,view)
        if p and p.get("binding"):
            values.update(profile_binding=p["binding"],cost_model=p["cost"]["model"])
        cfg=validate_config(values,real=real)
        if cfg.get("research_entry_variant"):
            from .method_entries import VARIANTS
            if cfg["research_entry_variant"] not in VARIANTS.get(slot,()):
                raise ValueError("RESEARCH_VARIANT_METHOD_MISMATCH")
        if cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1":
            if real or not view.get("demo_verified") or view.get("account_mode")!="DEMO":
                raise ValueError("VERIFIED_DEMO_REQUIRED")
            expected="DIRECT DEMO + NATIVE DEMO" if cfg.get("demo_direct") else "NATIVE DEMO"
            if body.confirmation!=expected:raise ValueError("EXPLICIT_NATIVE_DEMO_CONFIRMATION_REQUIRED")
        if cfg.get("demo_direct"):
            if real or not view.get("demo_verified") or view.get("account_mode")!="DEMO":
                raise ValueError("VERIFIED_DEMO_REQUIRED")
            expected="DIRECT DEMO + NATIVE DEMO" if cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1" else "DIRECT DEMO"
            if body.confirmation!=expected:raise ValueError("EXPLICIT_DIRECT_DEMO_CONFIRMATION_REQUIRED")
        strategy_versions.params_for(store,*key,cfg["version"])
        needs_binding=(cfg["mode"]=="DEMO_AUTO" or real and cfg["mode"]=="SHADOW" or cfg.get("compare_styles"))
        if cfg["policy"]=="DYNAMIC_RISK_V1" and needs_binding:
            snap=snapshot(slot,key,view)
            if not snap or not snap.get("instrument_binding") or cfg.get("profile_binding")!=snap["instrument_binding"]:
                raise ValueError("VERIFIED_PROFILE_BINDING_REQUIRED")
        elif cfg["mode"]=="SHADOW":
            # The current scoped profile is authoritative for saving research settings.
            # The worker independently checks its binding before simulating.
            if not p or not p.get("binding"):
                cfg={**cfg,"profile_binding":None,"cost_model":None}
        if cfg["mode"]=="DEMO_AUTO" and not strategy_versions.demo_eligible(store,*key,cfg):
            raise ValueError("APPROVED_VERSION_REQUIRED")
        if cfg["mode"]=="DEMO_AUTO" and not cfg.get("active_style") and not strategy_versions.is_v2(store,*key,cfg["version"]):
            raise ValueError("V2_DEMO_VALIDATION_REQUIRED")
        old=store.config(*key)
        if (view.get("positions_data") or view.get("orders_data") or view.get("reconciliation_required")) and any(
            old.get(k)!=cfg.get(k) for k in ("active_style","version","style_version","management_policy_version",
                                            "scalp_variant","scalp_confirmation","scalp_policy_version")):
            raise ValueError("FLAT_ACCOUNT_REQUIRED_TO_CHANGE_STYLE")
        # Stop the existing control before changing any risk or mode setting.
        if not real:state.command(slot,False)
        revision=store.save_config(*key,body.expected_revision,cfg)
        pending=[]
        if cfg["mode"]=="SHADOW":
            from .shadow_readiness import shadow_pending
            pending=shadow_pending(cfg,p)
        return {"revision":revision,"config":cfg,"shadow_pending":pending}
    except ValueError as exc:bad(exc)

@router.post("/api/demo/{slot}/bot/control")
def control(slot:str,body:ControlBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    snap=snapshot(slot,key,view)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if not snap or snap.get("session_nonce")!=body.nonce:raise HTTPException(409,"BOT_SESSION_CHANGED")
    cfg=store.config(*key)
    if cfg["revision"]!=body.revision or snap.get("config_revision")!=body.revision:
        raise HTTPException(409,"CONFIG_REVISION_CONFLICT")
    if body.action not in ("ARM","START","PAUSE","KILL"):raise HTTPException(422,"INVALID_ACTION")
    if body.action in ("ARM","START"):
        from .main import demo_control_enabled
        if cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1":
            native=snap.get("native_session") or {}
            if (native.get("grade")!="NATIVE_WEEKLY_CURRENT_WINDOW" or
                not native.get("start_msc",0)<=int(time.time()*1000)<native.get("valid_until",0)):
                raise HTTPException(409,"NATIVE_SESSION_UNVERIFIED")
        if (cfg.get("cost_model") or {}).get("demo_assumption"):
            from .demo_cost_assumption import current,MODEL
            p=research_profile(slot,key,view)
            cost=current(p.get("cost_scope"),p.get("fingerprint"),view.get("currency")) if p else None
            if (not cost or cfg["cost_model"]!=MODEL or not p.get("binding") or
                p["binding"]!=cfg.get("profile_binding")):
                raise HTTPException(409,"DEMO_COST_ASSUMPTION_CHANGED")
        if not (demo_control_enabled() and view.get("demo_verified") and view.get("bot_market_state")=="LIVE" and
                cfg["mode"]=="DEMO_AUTO" and
                cfg["policy"]=="DYNAMIC_RISK_V1" and cfg["risk_value"] is not None and cfg["cost_model"] and
                cfg.get("profile_binding") and cfg["profile_binding"]==snap.get("instrument_binding") and
                (cfg.get("active_style") or strategy_versions.is_v2(store,*key,cfg["version"])) and
                strategy_versions.demo_eligible(store,*key,cfg)):
            raise HTTPException(409,"DEMO_GUARDS_NOT_READY")
        if body.action=="ARM" and body.confirmation!="ARM DEMO":
            raise HTTPException(422,"Explicit ARM DEMO confirmation required")
        if body.action=="START" and not snap.get("armed"):raise HTTPException(409,"ARM_REQUIRED")
        if (view.get("positions_data") is None or view.get("orders_data") is None or
                view.get("positions_data") or view.get("orders_data") or view.get("reconciliation_required")):
            raise HTTPException(409,"ACCOUNT_NOT_FLAT_OR_RECONCILED")
    else:state.command(slot,False)
    try:return {"sequence":store.control(*key,body.nonce,body.action,body.revision)}
    except ValueError as exc:bad(exc)

def page(slot,kind,limit,cursor):
    key,_,_,store=scope(slot)
    return store.page(*key,kind,limit,cursor)

@router.get("/api/demo/{slot}/entry-candidates")
def candidates(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    return page(slot,"candidate",limit,cursor)

@router.get("/api/demo/{slot}/bot/decisions")
def decisions(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    return page(slot,"decision",limit,cursor)

@router.get("/api/demo/{slot}/bot/entry-funnel")
def entry_funnel(slot:str,start_msc:int|None=None,end_msc:int|None=None,limit:int=Query(100,ge=1,le=200),
                 style:str|None=None,variant:str|None=None,session:str|None=None,ledger:str|None=None):
    from datetime import datetime,timezone,timedelta
    from .entry_funnel import report
    key,_,_,store=scope(slot)
    tz=timezone(timedelta(hours=7))
    now=datetime.now(tz)
    start=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()*1000) if start_msc is None else start_msc
    end=int(now.timestamp()*1000)+1 if end_msc is None else end_msc
    if start<0 or end<=start or end-start>7*86400000:raise HTTPException(422,"INVALID_FUNNEL_RANGE")
    return report(store,key,start,end,limit=limit,style=style,variant=variant,session=session,ledger=ledger)

@router.get("/api/demo/{slot}/trade-plans")
def plans(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    return page(slot,"plan",limit,cursor)

@router.get("/api/demo/{slot}/trade-journal")
def journal(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    return page(slot,"closed",limit,cursor)

@router.get("/api/demo/{slot}/trade-reviews")
def reviews(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    return page(slot,"review",limit,cursor)

@router.get("/api/demo/{slot}/trade-reviews/{review_id}")
def review_detail(slot:str,review_id:str):
    key,_,_,store=scope(slot)
    row=store.get(*key,"review",review_id)
    if not row:raise HTTPException(404,"Review not found")
    return row

@router.get("/api/demo/{slot}/learning")
def learning(slot:str):
    key,_,_,store=scope(slot)
    from .style_research import insights
    from .demo_learning import report as demo_report
    cfg=store.config(*key)
    return {"proposals":strategy_versions.proposals(store,*key),
            "evaluations":store.page(*key,"evaluation",50)["rows"],
            "approvals":store.page(*key,"approval",50)["rows"],
            "jobs":store.page(*key,"job",20)["rows"],
            "style_evaluations":store.page(*key,"style-evaluation",30)["rows"],
            "style_approvals":store.page(*key,"style-approval",30)["rows"],
            "style_configs":[r for r in store.page(*key,"config",50)["rows"] if r.get("active_style")],
            "style_insights":insights(store,*key) if cfg.get("active_style") else None,
            "demo_learning":demo_report(store,*key) if cfg.get("active_style") else None}

@router.get("/api/demo/{slot}/learning/proposals")
def proposals(slot:str):
    key,_,_,store=scope(slot)
    return strategy_versions.proposals(store,*key)

class LearnBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:str
    reference:str


class StyleReplayBody(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    datasets:dict[str,str]
    events:list[dict]=Field(min_length=1,max_length=5000)
    specification:dict
    costs:dict
    calendar:dict
    initial_equity:float=Field(gt=0)
    risk_mode:str
    risk_value:float=Field(gt=0)
    hard_risk_pct:float=Field(gt=0,le=1)
    bar_delay_msc:int=Field(default=0,ge=0)
    execution_delay_msc:int=Field(default=0,ge=0,le=60000)
    max_quote_age_msc:int=Field(default=10000,gt=0,le=60000)
    compare_management:bool=False
    compare_entry_variants:bool=False
    data_source:str="SUPPLIED_QUOTES_UNVERIFIED"


def replay_dataset(row, timeframe):
    provenance=(row.get("summary") or {}).get("provenance") or {}
    if row.get("source")!="uploaded_csv" or provenance.get("price_basis")!="bid":
        raise HTTPException(422,"BID_SOURCE_DATA_REQUIRED")
    if provenance.get("timeframe")!=timeframe:
        raise HTTPException(422,"DECLARED_TIMEFRAME_MISMATCH")
    return row["candles"]


@router.post("/api/research/styles/replay")
def replay_styles_api(body:StyleReplayBody,request:Request):
    local(request)
    from . import db
    from .style_replay import replay_styles
    from .quad_market import TIMEFRAMES
    if not body.datasets or any(t not in TIMEFRAMES and t!="W1" for t in body.datasets):
        raise HTTPException(422,"INVALID_TIMEFRAMES")
    datasets={};identity=None
    for tf,uid in body.datasets.items():
        row=db.load_dataset(uid)
        if not row:raise HTTPException(404,"DATASET_NOT_FOUND")
        current=(row["symbol"],row["quote_currency"])
        if identity and current!=identity:raise HTTPException(422,"DATASET_IDENTITY_MISMATCH")
        identity=current;datasets[tf]=replay_dataset(row,tf)
    if not _replay_slot.acquire(blocking=False):raise HTTPException(409,"STYLE_REPLAY_BUSY")
    try:
        results=replay_styles(symbol=identity[0],datasets=datasets,events=body.events,spec=body.specification,
            costs=body.costs,calendar_data=body.calendar,equity=body.initial_equity,risk_mode=body.risk_mode,
            risk_value=body.risk_value,hard_risk_pct=body.hard_risk_pct,bar_delay_msc=body.bar_delay_msc,
            execution_delay_msc=body.execution_delay_msc,max_quote_age_msc=body.max_quote_age_msc,
            compare_management=body.compare_management,compare_entry_variants=body.compare_entry_variants,
            data_source=body.data_source)
    except (KeyError,ValueError,TypeError,ArithmeticError) as exc:
        raise HTTPException(422,str(exc)) from None
    finally:_replay_slot.release()
    from .research_evidence import EvidenceStore
    uid=uuid.uuid4().hex
    report={"id":uid,"symbol":identity[0],"quote_currency":identity[1],"request":body.model_dump(),
            "results":results,"source":"SUPPLIED_BID_BARS_AND_QUOTES","created_at_msc":int(time.time()*1000)}
    EvidenceStore().put("style_replay","research",uid,report)
    return [{**r,"replay_id":uid} for r in results]


@router.get("/api/research/styles/replays")
def style_replay_history():
    from .research_evidence import EvidenceStore
    return [{k:r[k] for k in ("id","symbol","quote_currency","source","created_at_msc")}
            for r in EvidenceStore().rows("style_replay","research",50)]


@router.get("/api/research/styles/replays/{uid}")
def style_replay_report(uid:str):
    from .research_evidence import EvidenceStore
    with EvidenceStore().db() as c:
        row=c.execute("SELECT payload FROM evidence WHERE kind=? AND scope=? AND revision=?",
                      ("style_replay","research",uid)).fetchone()
    if not row:raise HTTPException(404,"STYLE_REPLAY_NOT_FOUND")
    import json
    return json.loads(row[0])


@router.post("/api/demo/{slot}/styles/evaluate")
def evaluate_style(slot:str,request:Request):
    local(request)
    key,_,_,store=scope(slot)
    cfg=store.config(*key)
    if not cfg.get("active_style") or not cfg.get("profile_binding") or not cfg.get("risk_value"):
        raise HTTPException(409,"SAVED_STYLE_AND_RISK_REQUIRED")
    job=uuid.uuid4().hex
    store.append(*key,"job",job+":start",{"job_id":job,"state":"QUEUED"})
    def run():
        try:
            from .style_research import evaluate_style
            report=evaluate_style(store,*key,cfg)
            store.append(*key,"style-evaluation",report["id"],report)
            store.append(*key,"job",job+":done",{"job_id":job,"state":report["status"]})
        except Exception as exc:
            store.append(*key,"job",job+":error",{"job_id":job,"state":"FAILED","reason":type(exc).__name__})
    _jobs.submit(run)
    return {"job_id":job,"state":"QUEUED"}


@router.post("/api/demo/{slot}/styles/approve-demo")
def approve_style(slot:str,body:LearnBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if body.action!="APPROVE STYLE DEMO":raise HTTPException(422,"EXPLICIT_APPROVAL_REQUIRED")
    if (not view.get("demo_verified") or view.get("positions_data") is None or view.get("orders_data") is None
        or view.get("positions_data") or view.get("orders_data") or view.get("requested") or view.get("reconciliation_required")):
        raise HTTPException(409,"FLAT_PAUSED_ACCOUNT_REQUIRED")
    from .style_research import binding
    cfg=store.config(*key)
    if cfg.get("research_entry_variant"):raise HTTPException(409,"RESEARCH_VARIANT_SHADOW_ONLY")
    report=store.get(*key,"style-evaluation",body.reference)
    if (not cfg.get("active_style") or not report or report.get("status")!="READY_FOR_REVIEW"
        or report.get("binding")!=binding(*key,cfg)):
        raise HTTPException(409,"STYLE_EVALUATION_REQUIRED")
    store.append(*key,"style-approval","style-approval:"+report["binding"],
                 {"evaluation":body.reference,"style":cfg["active_style"],"binding":report["binding"]})
    return {"status":"APPROVED_FOR_DEMO","activated":False}


@router.post("/api/demo/{slot}/styles/rollback")
def rollback_style(slot:str,body:LearnBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if body.action!="ROLLBACK STYLE":raise HTTPException(422,"EXPLICIT_ROLLBACK_REQUIRED")
    if (view.get("positions_data") is None or view.get("orders_data") is None or view.get("positions_data")
        or view.get("orders_data") or view.get("reconciliation_required")):
        raise HTTPException(409,"FLAT_ACCOUNT_REQUIRED")
    old=store.get(*key,"config",body.reference)
    if not old or not old.get("active_style"):raise HTTPException(404,"STYLE_CONFIG_NOT_FOUND")
    revision=store.config(*key)["revision"]
    old={k:v for k,v in old.items() if k!="revision"}
    old.update(mode="OBSERVE",demo_direct=False,compare_styles=False)
    try:
        cfg=validate_config(old)
        state.command(slot,False)
        rev=store.save_config(*key,revision,cfg)
    except ValueError as exc:bad(exc)
    return {"revision":rev,"mode":"OBSERVE","activated":False}

@router.post("/api/demo/{slot}/learning/evaluate")
def evaluate(slot:str,body:LearnBody,request:Request):
    local(request)
    key,_,real,store=scope(slot)
    if real:raise HTTPException(403,"Real research evaluation is disabled")
    if body.action=="PROPOSE":
        try:return strategy_versions.propose(store,*key,body.reference)
        except ValueError as exc:bad(exc)
    if body.action!="EVALUATE":raise HTTPException(422,"INVALID_ACTION")
    proposal=store.get(*key,"proposal",body.reference)
    if not proposal:raise HTTPException(404,"Proposal not found")
    job=uuid.uuid4().hex
    store.append(*key,"job",job+":start",{"job_id":job,"state":"QUEUED"})
    def run():
        try:
            report=learning_engine.evaluate(store,*key,proposal)
            store.append(*key,"evaluation",job,{"proposal_id":proposal["id"],**report})
            store.append(*key,"job",job+":done",{"job_id":job,"state":report["status"]})
        except Exception as exc:
            store.append(*key,"job",job+":error",{"job_id":job,"state":"FAILED","reason":type(exc).__name__})
    _jobs.submit(run)
    return {"job_id":job,"state":"QUEUED"}

@router.post("/api/demo/{slot}/learning/approve-demo")
def approve(slot:str,body:LearnBody,request:Request):
    local(request)
    if body.action!="APPROVE":raise HTTPException(422,"EXPLICIT_APPROVAL_REQUIRED")
    key,view,real,store=scope(slot)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if (view.get("positions_data") is None or view.get("orders_data") is None or
            view.get("positions_data") or view.get("orders_data") or view.get("requested") or
            view.get("reconciliation_required")):raise HTTPException(409,"FLAT_PAUSED_ACCOUNT_REQUIRED")
    report=store.get(*key,"evaluation",body.reference)
    if not report or report.get("status")!="READY_FOR_REVIEW":
        raise HTTPException(409,"EVALUATION_NOT_APPROVED")
    proposal=store.get(*key,"proposal",report["proposal_id"])
    if not proposal:raise HTTPException(409,"PROPOSAL_MISSING")
    version=proposal["candidate"]
    store.append(*key,"approval","approval:"+version,
                 {"version":version,"evaluation":body.reference,"status":"APPROVED_FOR_DEMO"})
    return {"version":version,"status":"APPROVED_FOR_DEMO","activated":False}

@router.post("/api/demo/{slot}/learning/rollback")
def rollback(slot:str,body:LearnBody,request:Request):
    local(request)
    key,view,real,store=scope(slot)
    if real:raise HTTPException(403,"REAL_READ_ONLY")
    if (view.get("positions_data") is None or view.get("orders_data") is None or
        view.get("positions_data") or view.get("orders_data") or view.get("reconciliation_required")):
        raise HTTPException(409,"FLAT_ACCOUNT_REQUIRED")
    proposal=store.get(*key,"proposal",body.reference)
    if not proposal:raise HTTPException(404,"Proposal not found")
    cfg=store.config(*key);rev=cfg.pop("revision")
    state.command(slot,False)
    cfg.update(version=proposal["baseline"],mode="SHADOW",policy="DYNAMIC_RISK_V1",demo_direct=False)
    try:
        validate_config(cfg)
        revision=store.save_config(*key,rev,cfg)
    except ValueError as exc:bad(exc)
    return {"revision":revision,"mode":"SHADOW","activated":False}
