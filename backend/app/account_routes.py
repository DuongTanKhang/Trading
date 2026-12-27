"""Local-only account management HTTP routes. The API never imports MT5."""
import time
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from .account_manager import AccountStore, FINAL, identity, profile_key, account_mode, AccountMode
from .demo_ledger import IntentLedger
from . import demo_state as state
from .advanced import IDS
from .process_lock import identity_state
from .quad_diagnostics import SESSION_CODES, safe_session_checks

router=APIRouter()
class StrictBody(BaseModel):
    model_config=ConfigDict(extra="forbid", strict=True)
class Profile(StrictBody):
    label:str=Field(min_length=1,max_length=80)
    login:int=Field(gt=0,lt=2**63)
    server:str=Field(min_length=1,max_length=128)
    terminal_id:str=Field(min_length=1,max_length=80)
    symbol:str=Field(min_length=1,max_length=128)
    timeframe:str=Field(min_length=1,max_length=8)
    account_mode:Literal["DEMO","REAL_READ_ONLY"]="DEMO"
class Switch(StrictBody):
    profile_id:str=Field(min_length=1,max_length=80)
    expected_generation:int=Field(ge=0)
class ProfileEdit(StrictBody):
    label:str=Field(min_length=1,max_length=80)
    login:int|None=Field(default=None,gt=0,lt=2**63)
    server:str=Field(min_length=1,max_length=128)
    terminal_id:str=Field(min_length=1,max_length=80)
    symbol:str=Field(min_length=1,max_length=128)
    timeframe:str=Field(min_length=1,max_length=8)
class Empty(StrictBody): pass

def store(): return AccountStore()
def native(request):
    from .main import demo_control_enabled, local_mutation
    local_mutation(request)
    if not demo_control_enabled(): raise HTTPException(403,"Native Windows demo runtime required")
def managed():
    try:
        import json
        runtime=json.loads((state.ROOT.parent/"launcher"/"runtime.json").read_text(encoding="utf-8"))
        if runtime.get("storage_id")!=state.storage_id() or identity_state(runtime["supervisor"])!="alive":
            raise ValueError()
    except (OSError,ValueError,KeyError,TypeError):
        raise HTTPException(409,"Managed Windows launcher required") from None
def read_store():
    try:return store().read()
    except (RuntimeError,OSError,ValueError):raise HTTPException(503,"Account manager unavailable") from None
def known(slot):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
def safe_profile(d,pid):
    p=store().public(d,pid)
    p["connection_state"]="LOGIN_REQUIRED"
    for slot,r in d["switches"].items():
        if r["profile_id"]==pid:
            if r["phase"]=="LOGIN_REQUIRED":p["connection_state"]="LOGIN_REQUIRED"
            elif r.get("reason")=="SERVER_UNAVAILABLE_OR_WORKER_TIMEOUT":p["connection_state"]="SERVER_UNAVAILABLE"
            elif r.get("reason")=="TARGET_NOT_CONFIGURED_DEMO":p["connection_state"]="NOT_DEMO"
            elif r.get("reason")=="ACCOUNT_MISMATCH":p["connection_state"]="ACCOUNT_MISMATCH"
    slot=p["assigned_slot"]
    if slot:
        v=state.read(slot,"status",{}) or {}
        raw=d["profiles"][pid]
        if (v.get("connected") and (v.get("demo_verified") if account_mode(raw)==AccountMode.DEMO else v.get("market_data_verified")) and v.get("account_key")==profile_key(raw)
            and 0<=time.time()-v.get("heartbeat",0)<10):
            p["connection_state"]="CONNECTED_DEMO" if account_mode(raw)==AccountMode.DEMO else "CONNECTED_MARKET_DATA"
        elif v.get("reason")=="ACCOUNT_MISMATCH":p["connection_state"]="ACCOUNT_MISMATCH"
        elif v.get("reason")=="INVESTOR_READ_ONLY_REQUIRED":p["connection_state"]="INVESTOR_READ_ONLY_REQUIRED"
        elif v.get("connection_state")=="AUTH_REQUIRED":p["connection_state"]="LOGIN_REQUIRED"
        elif v.get("connection_state")=="DISCONNECTED":p["connection_state"]="SERVER_UNAVAILABLE"
    return p

@router.get("/api/demo/accounts")
def accounts():
    d=read_store()
    return {"profiles":[safe_profile(d,pid) for pid in d["profiles"]],
            "terminals":[{"id":t["id"],"label":t["label"]} for t in d["terminals"].values()]}

@router.post("/api/demo/accounts",status_code=201)
def add_account(body:Profile,request:Request):
    native(request)
    try:
        pid=store().add(**body.model_dump())
        return safe_profile(store().read(),pid)
    except ValueError as e:raise HTTPException(400,str(e)) from None
    except (RuntimeError,OSError):raise HTTPException(409,"Account manager unavailable or busy") from None

@router.post("/api/demo/accounts/{pid}/edit")
def edit_account(pid:str,body:ProfileEdit,request:Request):
    native(request)
    try:
        edited=store().edit(pid,**body.model_dump())
        return safe_profile(store().read(),edited)
    except ValueError as e:raise HTTPException(400,str(e)) from None
    except RuntimeError as e:raise HTTPException(409,str(e)) from None
    except OSError:raise HTTPException(409,"Account manager unavailable or busy") from None

@router.post("/api/demo/accounts/{pid}/mark-real-read-only")
def mark_real_read_only(pid:str,body:Empty,request:Request):
    native(request)
    try:return store().mark_real_read_only(pid)
    except ValueError as e:raise HTTPException(404,str(e)) from None
    except RuntimeError as e:raise HTTPException(409,str(e)) from None

@router.post("/api/demo/accounts/{pid}/archive")
def archive_account(pid:str,body:Empty,request:Request):
    native(request)
    try:return store().archive(pid)
    except ValueError:raise HTTPException(404,"Unknown account") from None
    except RuntimeError:raise HTTPException(409,"Account is in use") from None

@router.post("/api/demo/accounts/{pid}/open-terminal")
def open_terminal(pid:str,body:Empty,request:Request):
    native(request); managed()
    try:return store().open_request(pid)
    except ValueError:raise HTTPException(404,"Unknown account") from None
    except RuntimeError as e:raise HTTPException(409,str(e)) from None

@router.get("/api/demo/accounts/open-requests/{rid}")
def open_status(rid:str):
    r=read_store()["opens"].get(rid)
    if not r:raise HTTPException(404,"Unknown request")
    return {"request_id":rid,"phase":r["phase"]}

@router.get("/api/demo/accounts/{pid}/history")
def historical(pid:str):
    d=read_store()
    if pid not in d["profiles"]:raise HTTPException(404,"Unknown account")
    p=d["profiles"][pid]
    if account_mode(p)==AccountMode.REAL_READ_ONLY:
        return {"label":"Market data only","profile":safe_profile(d,pid),"snapshot":None,"strategy_events":[]}
    ledger=IntentLedger()
    key=identity(p["server"],p["login"])
    snap=ledger.history(key)
    return {"label":"Historical","profile":safe_profile(d,pid),"snapshot":snap,"strategy_events":ledger.events(key)}

def switch_public(slot, r):
    if not r:return None
    v=state.read(slot,"status",{}) or {}
    result=dict(r)
    if v.get("storage_id")==state.storage_id() and v.get("switch_request_id")==r["request_id"]:
        reason=v.get("reason")
        result["runtime"]={"connection_state":v.get("connection_state") if v.get("connection_state") in (
            "CONNECTED_DEMO","CONNECTED_MARKET_DATA","ACCOUNT_MISMATCH","AUTH_REQUIRED",
            "PORTABLE_MISMATCH","MARKET_DATA_BLOCKED","DISCONNECTED","RECONNECTING") else None,
            "worker_reason":reason if reason in SESSION_CODES else None,
            "market_data_verified":v.get("market_data_verified") is True,
            "checks":safe_session_checks((v.get("diagnostic") or {}).get("checks"))}
    return result

@router.get("/api/demo/{slot}/account")
def slot_account(slot:str):
    known(slot);d=read_store()
    r=d["switches"].get(slot)
    return {"current":safe_profile(d,d["assignments"][slot]),"generation":d["generation"][slot],
            "switch":switch_public(slot,r)}

@router.post("/api/demo/{slot}/account-switch")
def switch_account(slot:str,body:Switch,request:Request):
    known(slot);native(request);managed()
    try:return store().request(slot,body.profile_id,body.expected_generation)
    except ValueError as e:raise HTTPException(400,str(e)) from None
    except (RuntimeError,OSError) as e:raise HTTPException(409,str(e) if isinstance(e,RuntimeError) else "Account state unavailable") from None

@router.get("/api/demo/{slot}/account-switch-status")
def switch_status(slot:str):
    known(slot);d=read_store();r=d["switches"].get(slot)
    return {"generation":d["generation"][slot],"switch":switch_public(slot,r)}
