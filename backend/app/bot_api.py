"""Local, account-fenced bot research API. This module never owns an MT5 session."""
from concurrent.futures import ThreadPoolExecutor
import time, uuid
from fastapi import APIRouter, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field
from .advanced import IDS
from . import quad_market as market, demo_state as state
from .bot_store import BotStore, validate_config
from . import strategy_versions, learning_engine

router=APIRouter()
_jobs=ThreadPoolExecutor(max_workers=1,thread_name_prefix="bot-learning")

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

class ControlBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:str
    nonce:str=Field(min_length=1,max_length=64)
    revision:int=Field(ge=0)
    confirmation:str=""

@router.get("/api/demo/{slot}/bot")
def bot(slot:str):
    key,view,real,store=scope(slot)
    return {"snapshot":snapshot(slot,key,view),"config":store.config(*key),"currency":view.get("currency"),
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
        cfg=validate_config(body.config,real=real)
        strategy_versions.params_for(store,*key,cfg["version"])
        if cfg["policy"]=="DYNAMIC_RISK_V1" and cfg["mode"] in ("SHADOW","DEMO_AUTO"):
            snap=snapshot(slot,key,view)
            if not snap or not snap.get("instrument_binding") or cfg.get("profile_binding")!=snap["instrument_binding"]:
                raise ValueError("VERIFIED_PROFILE_BINDING_REQUIRED")
        if cfg["mode"]=="DEMO_AUTO" and not strategy_versions.approved(store,*key,cfg["version"]):
            raise ValueError("APPROVED_VERSION_REQUIRED")
        # Stop the existing control before changing any risk or mode setting.
        if not real:state.command(slot,False)
        revision=store.save_config(*key,body.expected_revision,cfg)
        return {"revision":revision,"config":cfg}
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
        if not (demo_control_enabled() and view.get("demo_verified") and view.get("tick_fresh") and
                view.get("market_state")=="LIVE" and cfg["mode"]=="DEMO_AUTO" and
                cfg["policy"]=="DYNAMIC_RISK_V1" and cfg["risk_value"] is not None and cfg["cost_model"] and
                cfg.get("profile_binding") and cfg["profile_binding"]==snap.get("instrument_binding") and
                strategy_versions.approved(store,*key,cfg["version"])):
            raise HTTPException(409,"DEMO_GUARDS_NOT_READY")
        if body.action=="ARM" and body.confirmation!="ARM DEMO":
            raise HTTPException(422,"Explicit ARM DEMO confirmation required")
        if body.action=="START" and not snap.get("armed"):raise HTTPException(409,"ARM_REQUIRED")
        if body.action=="START" and (snap.get("risk") or {}).get("reason")!="READY":
            raise HTTPException(409,"RISK_PREVIEW_NOT_READY")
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
    return {"proposals":strategy_versions.proposals(store,*key),
            "evaluations":store.page(*key,"evaluation",50)["rows"],
            "approvals":store.page(*key,"approval",50)["rows"],
            "jobs":store.page(*key,"job",20)["rows"]}

@router.get("/api/demo/{slot}/learning/proposals")
def proposals(slot:str):
    key,_,_,store=scope(slot)
    return strategy_versions.proposals(store,*key)

class LearnBody(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action:str
    reference:str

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
    cfg.update(version=proposal["baseline"],mode="SHADOW",policy="DYNAMIC_RISK_V1")
    try:
        validate_config(cfg)
        revision=store.save_config(*key,rev,cfg)
    except ValueError as exc:bad(exc)
    return {"revision":revision,"mode":"SHADOW","activated":False}
