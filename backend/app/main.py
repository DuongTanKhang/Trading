from contextlib import asynccontextmanager
import asyncio
import os
import re
import sqlite3
import time
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import text
from . import db
from .data import Candle, parse_csv
from .strategies import STRATEGIES
from .backtest import BacktestConfig, run_backtest

@asynccontextmanager
async def lifespan(app):
    db.init()
    yield

app=FastAPI(title="Forex Trading Studio – demo only",version="0.3.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["http://localhost:3000","http://127.0.0.1:3000","http://localhost:3100","http://127.0.0.1:3100"],allow_methods=["GET","POST"],allow_headers=["Content-Type","X-Studio-Control"],allow_credentials=False)
@app.middleware("http")
async def size_limit(request:Request,call_next):
    length=request.headers.get("content-length")
    if length and length.isdigit() and int(length)>12*1024*1024:return JSONResponse({"detail":"Request exceeds 12 MB."},status_code=413)
    return await call_next(request)
class Upload(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str=Field(min_length=1,max_length=100)
    symbol:str=Field(min_length=2,max_length=20,pattern=r"^[A-Za-z0-9._/-]+$")
    quote_currency:str=Field(default="USD",min_length=3,max_length=10,pattern=r"^[A-Za-z]+$")
    offset_minutes:int=Field(default=0,ge=-840,le=840)
    csv_text:str=Field(min_length=1,max_length=10_485_760)
    point:float|None=Field(default=None,gt=0,le=1e6)
    price_basis:str=Field(default="unknown",pattern=r"^(mid|bid|unknown)$")
    volume_kind:str=Field(default="unknown",pattern=r"^(tick|real|unknown)$")

@app.get("/health")
def health():
    try:
        with db.engine.connect() as c:c.execute(text("SELECT 1"))
    except Exception:raise HTTPException(503,"Database unavailable.") from None
    return {"status":"ok","mode":"WINDOWS_MT5_DEMO" if demo_control_enabled() else "RESEARCH_ONLY","live_execution":False,"database":"postgresql" if db.URL.startswith("postgresql") else "sqlite"}
@app.get("/api/datasets")
def dataset_list():return db.dataset_list()
@app.get("/api/datasets/{dataset_id}")
def dataset_detail(dataset_id:str,limit:int=200):
    row=db.load_dataset(dataset_id)
    if not row:raise HTTPException(404,"Dataset không tồn tại.")
    if not 1<=limit<=1000:raise HTTPException(422,"limit phải trong khoảng 1-1000.")
    return {**row,"candles":row["candles"][-limit:]}
@app.post("/api/datasets",status_code=201)
def upload(body:Upload):
    try:candles=parse_csv(body.csv_text,body.offset_minutes,body.point)
    except ValueError as e:raise HTTPException(422,str(e)) from None
    return db.save_dataset(body.name.strip(),body.symbol.upper(),body.quote_currency.upper(),candles,{"price_basis":body.price_basis,"volume_kind":body.volume_kind,"point":body.point,"offset_minutes":body.offset_minutes})
@app.get("/api/strategies")
def strategies():return STRATEGIES
@app.post("/api/backtests",status_code=201)
def backtest(cfg:BacktestConfig):
    record=db.load_dataset(cfg.dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    try:
        result=run_backtest([Candle(**c) for c in record["candles"]],cfg,record["source"],record["symbol"],record["quote_currency"])
    except (ValueError,OverflowError) as e:raise HTTPException(422,str(e)) from None
    return db.save_run(result)
@app.get("/api/backtests")
def backtests():return db.list_runs()
@app.get("/api/backtests/{id}")
def detail(id:str):
    row=db.get_run(id)
    if not row:raise HTTPException(404,"Backtest không tồn tại.")
    return row
@app.websocket("/ws/status")
async def status(ws:WebSocket):
    # Research telemetry only; does not stream or fabricate broker price data.
    await ws.accept()
    try:
        while True:
            await ws.send_json({"mode":"WINDOWS_MT5_DEMO" if demo_control_enabled() else "RESEARCH_ONLY","connected":True,"live_execution":False})
            await asyncio.sleep(5)
    except (WebSocketDisconnect,RuntimeError):
        return

from .advanced import IDS, analyze
from .strategies import validate_params
from . import demo_state
from .account_manager import managed_status
from . import quad_market as qm
from dataclasses import asdict
from datetime import datetime, timezone

def demo_control_enabled():
    return os.name == "nt" and os.getenv("STUDIO_RUNTIME_MODE") == "WINDOWS_MT5_DEMO"

@app.get("/api/demo/runtime")
def demo_runtime():
    return {"runtime_mode":"WINDOWS_MT5_DEMO" if demo_control_enabled() else "RESEARCH_ONLY",
            "storage_id":demo_state.storage_id(),"demo_control_enabled":demo_control_enabled(),
            "real_account_enabled":False,"real_market_data_enabled":demo_control_enabled(),"real_execution_enabled":False}

@app.get("/api/runtime/launcher-status")
def launcher_status():
    # Read-only, sanitized. Never expose process identities or filesystem paths.
    from .process_lock import identity_state
    import json
    file=demo_state.ROOT.parent/"launcher"/"runtime.json"
    try:
        data=json.loads(file.read_text(encoding="utf-8"))
        age=time.time()-float(data["heartbeat"])
        if data.get("version")!=1 or data.get("storage_id")!=demo_state.storage_id():
            return {"mode":"Manual","state":"UNVERIFIED"}
        if not 0<=age<=15 or identity_state(data.get("supervisor",{}))!="alive":
            return {"mode":"Manual","state":"RECOVERY_REQUIRED"}
        phase=data.get("phase")
        allowed=("PREFLIGHT","STARTING_DATABASE","STARTING_API","STARTING_WEB","STARTING_WORKERS","READY","DEGRADED","STOPPING","STOPPED")
        return {"mode":"Managed","state":phase if phase in allowed else "UNKNOWN","heartbeat_age_sec":round(age,1)}
    except (OSError,ValueError,KeyError,TypeError):
        return {"mode":"Manual","state":"OFFLINE"}

@app.get("/api/research/annotations/{dataset_id}")
def annotations(dataset_id:str):
    record=db.load_dataset(dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    bars=[Candle(**x) for x in record["candles"][-500:]]
    return {"source":record["source"],"panels":[{"strategy":s,"events":[asdict(e) for e in analyze(bars,s,validate_params(s,{}))[1][-30:]]} for s in IDS]}

@app.post("/api/research/compare")
def compare(cfg:BacktestConfig):
    record=db.load_dataset(cfg.dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    bars=[Candle(**x) for x in record["candles"]]
    try:
        return [db.save_run(run_backtest(bars,cfg.model_copy(update={"strategy":s,"params":{}}),record["source"],record["symbol"],record["quote_currency"])) for s in IDS]
    except ValueError as e:raise HTTPException(422,str(e)) from None

@app.get("/api/demo/status")
def demo_status():
    views=[managed_status(s,include_private=True) for s in IDS]
    synced=aligned(views)
    ready=[demo_control_enabled() and can_start(v) for v in views]
    panels=[{**{k:x for k,x in v.items() if k not in ("_account_key","_login_key","_configured_key")},"start_ready":r} for v,r in zip(views,ready)]
    return {"mode":"DEMO_AND_MARKET_DATA","server_time":time.time(),"panels":panels,"synchronized":synced,
            "start_all_ready":all(ready) and synced and independent(views)}

def independent(views):
    return len({v.get("_account_key") for v in views})==4 and all(v.get("_account_key") for v in views)

def valid_market(v):
    symbol=v.get("symbol")
    timeframe=v.get("timeframe")
    last=v.get("last_bar")
    seconds=qm.TIMEFRAMES
    if not isinstance(symbol,str) or not symbol.strip() or len(symbol)>64 or not isinstance(timeframe,str) or timeframe not in seconds or not isinstance(last,str):
        return False
    try:
        opened=datetime.fromisoformat(last.replace("Z","+00:00"))
        if opened.tzinfo is None or opened.utcoffset().total_seconds()!=0:return False
        if seconds[timeframe] is None:
            boundary=v.get("bar_open_time_msc")
            return isinstance(boundary,(int,float)) and opened.timestamp()*1000<boundary<=time.time()*1000
        return opened.timestamp()+seconds[timeframe]<=datetime.now(timezone.utc).timestamp()
    except (ValueError,OverflowError,OSError):
        return False

def can_start(v):
    return bool(v.get("account_mode","DEMO")=="DEMO" and v.get("connected") and v.get("storage_match") and v.get("demo_verified")
                and v.get("source")=="mt5_demo" and v.get("runtime_mode")=="WINDOWS_MT5_DEMO"
                and v.get("connection_state")=="CONNECTED_DEMO" and v.get("market_state")=="LIVE"
                and isinstance(v.get("stream_epoch"),int) and v["stream_epoch"]>0 and v.get("stream_id")
                and v.get("armed") and v.get("state")=="PAUSED" and v.get("tick_fresh")
                and v.get("trade_ready") and v.get("reconciliation_required") is False
                and not v.get("requested") and selection_stable(v["slot"],v.get("generation")) and valid_market(v)
                and all(isinstance(v.get(k),str) and re.fullmatch(r"[0-9a-f]{64}",v[k]) for k in ("_account_key","_login_key")))

def aligned(views):
    return bool(views and all(p.get("connected") and p.get("market_state")=="LIVE" and
                              p.get("stream_epoch") and valid_market(p) for p in views)
                and len({(p["symbol"],p["timeframe"],p["last_bar"]) for p in views})==1)

class Control(BaseModel):
    model_config=ConfigDict(extra="forbid")
    enabled:bool

def local_mutation(request):
    if request.headers.get("origin") not in ("http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:3100", "http://127.0.0.1:3100") or request.headers.get("x-studio-control")!="local-demo":
        raise HTTPException(403,"Local dashboard only")


def scoped_selection(slot):
    from .account_manager import AccountStore, profile_key
    store=AccountStore()
    selection=qm.selection(slot)
    if store.path.exists():
        d=store.read();p=d["profiles"][d["assignments"][slot]]
        key=profile_key(p)
        req=qm.read(slot,"selection",{}) or {}
        if req and req.get("account_key")!=key:
            return {"generation":selection["generation"],"state":"default","request_id":None}
    return selection

def selection_stable(slot, generation=None):
    from .account_manager import AccountStore, profile_key
    store=AccountStore()
    if store.path.exists() and store.pending(slot):return False
    selection=scoped_selection(slot)
    active=qm.read(slot,"active",{}) or {}
    if store.path.exists():
        d=store.read();p=d["profiles"][d["assignments"][slot]]
        if active.get("account_key")!=profile_key(p):active={}
    return selection["state"]!="pending" and (not active or active.get("generation")==generation)


@app.post("/api/demo/{slot}/control")
def control(slot:str,body:Control,request:Request):
    local_mutation(request)
    if slot not in (*IDS,"all"):raise HTTPException(404,"Unknown slot")
    slots=IDS if slot=="all" else (slot,)
    locks=[]
    try:
        if body.enabled:
            from .account_manager import AccountStore
            store=AccountStore()
            if store.path.exists():
                guard=__import__("app.process_lock",fromlist=["FileLock"]).FileLock(store.root/"accounts.guard")
                if not guard.acquire():raise HTTPException(409,"Account manager busy")
                locks.append(guard)
                from .account_manager import account_mode, AccountMode
                d=store.read()
                if any(account_mode(d["profiles"][d["assignments"][s]])!=AccountMode.DEMO for s in slots):
                    raise HTTPException(403,"Market-data profiles are read-only")
                if any(store.pending(s) for s in slots):raise HTTPException(409,"Account switch pending")
            if not demo_control_enabled():raise HTTPException(403,"MT5 demo requires native Windows runtime")
            from .process_lock import FileLock
            for s in slots:
                lock=FileLock(demo_state.ROOT/f"{s}.selection.guard")
                if not lock.acquire():raise HTTPException(409,"Selection busy")
                locks.append(lock)
            views=[managed_status(s,include_private=True) for s in slots]
            from .bot_store import BotStore
            for s,v in zip(slots,views):
                if v.get("_account_key") and v.get("symbol") and BotStore().config(v["_account_key"],s,v["symbol"])["policy"]!="LEGACY_FIXED":
                    raise HTTPException(409,"Use the autonomous bot controls for dynamic policy")
            if not all(can_start(v) for v in views):
                raise HTTPException(409,"Workers must be connected, matched, armed, fresh, paused and reconciled")
            if slot=="all":
                if not independent(views):raise HTTPException(409,"Four independent demo accounts required")
                if not aligned(views):raise HTTPException(409,"All workers must have aligned bars")
        try:return [demo_state.command(s,body.enabled) for s in slots]
        except (RuntimeError,OSError):
            if body.enabled:
                for s in slots:
                    try:demo_state.command(s,False)
                    except OSError:pass
            raise HTTPException(409,"Local control state could not be updated") from None
    finally:
        for lock in reversed(locks):lock.release()

@app.get("/api/demo/{slot}/journal")
def demo_journal(slot:str):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
    from .account_manager import AccountStore, identity
    from .demo_ledger import IntentLedger
    store=AccountStore()
    if store.path.exists():
        d=store.read();p=d["profiles"][d["assignments"][slot]]
        if p.get("account_mode","DEMO")!="DEMO":return []
        return IntentLedger().events(identity(p["server"],p["login"]),slot)
    return demo_state.read(slot,"journal",[]) or []

from .bracket import BracketConfig,run_bracket
from .advanced import VERSION as ENGINE_VERSION

def verify_price_basis(record,cfg):
    declared=record.get("summary",{}).get("provenance",{}).get("price_basis")
    if declared in ("mid","bid") and declared!=cfg.price_basis:raise ValueError("Declare the same candle basis as dataset metadata.")

@app.get("/api/research/engine")
def engine_spec():
    return {"version":ENGINE_VERSION,"mode":"DEMO_RESEARCH","strategy_ids":IDS,
            "execution_models":["target_state_legacy","bracket_v1"],
            "limitations":["OHLC bracket model approximates execution","No account currency conversion","Discretionary methodologies approximated"]}

@app.post("/api/research/bracket",status_code=201)
def bracket(cfg:BracketConfig):
    record=db.load_dataset(cfg.dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    try:
        verify_price_basis(record,cfg)
        return db.save_run(run_bracket([Candle(**c) for c in record["candles"]],cfg,record["source"],record["symbol"],record["quote_currency"]))
    except (ValueError,OverflowError) as e:raise HTTPException(422,str(e)) from None

@app.post("/api/research/bracket/compare")
def compare_brackets(cfg:BracketConfig):
    record=db.load_dataset(cfg.dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    bars=[Candle(**c) for c in record["candles"]]
    try:
        verify_price_basis(record,cfg)
        results=[run_bracket(bars,cfg.model_copy(update={"strategy":s,"params":{}}),record["source"],record["symbol"],record["quote_currency"]) for s in IDS]
        return [db.save_run(r) for r in results]
    except (ValueError,OverflowError) as e:raise HTTPException(422,str(e)) from None


from .demo_ledger import IntentLedger

@app.get("/api/demo/{slot}/intents")
def demo_intents(slot:str,limit:int=100):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
    if not 1<=limit<=500:raise HTTPException(422,"Invalid limit")
    from .account_manager import AccountStore, identity
    store=AccountStore()
    key=None
    if store.path.exists():
        d=store.read();p=d["profiles"][d["assignments"][slot]]
        key=identity(p["server"],p["login"])
    if store.path.exists() and p.get("account_mode","DEMO")!="DEMO":
        raise HTTPException(403,"Market-data profiles have no execution ledger")
    return IntentLedger().rows(slot,limit,key)


class WalkConfig(BracketConfig):
    train_bars:int=Field(default=500,ge=100,le=10000)
    test_bars:int=Field(default=150,ge=30,le=5000)
    max_folds:int=Field(default=6,ge=1,le=12)

@app.post("/api/research/walk-forward")
def walk_forward(cfg:WalkConfig):
    record=db.load_dataset(cfg.dataset_id)
    if not record:raise HTTPException(404,"Dataset không tồn tại.")
    bars=[Candle(**c) for c in record["candles"]]
    folds=[]
    try:
        verify_price_basis(record,cfg)
        # Fixed parameters, chronological disjoint evaluation windows. No tuning on test folds.
        for start in range(cfg.train_bars,len(bars)-cfg.test_bars+1,cfg.test_bars):
            if len(folds)>=cfg.max_folds:break
            segment=bars[start-cfg.train_bars:start+cfg.test_bars]
            result=[]
            for s in IDS:
                r=run_bracket(segment,cfg.model_copy(update={"strategy":s,"params":{}}),record["source"],record["symbol"],record["quote_currency"],bounds=(cfg.train_bars,len(segment)))
                result.append({"strategy":s,"metrics":r["metrics"]})
            folds.append({"train_start":segment[0].time,"train_end":segment[cfg.train_bars-1].time,"test_start":segment[cfg.train_bars].time,"test_end":segment[-1].time,"results":result})
        if not folds:raise ValueError("Not enough bars for the requested fold")
        return {"model":"bracket_v1","parameter_selection":"fixed_no_optimization","capital":"reset_per_fold","folds":folds}
    except (ValueError,OverflowError) as e:raise HTTPException(422,str(e)) from None

@app.get("/api/demo/{slot}/history")
def demo_history(slot:str):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
    v=managed_status(slot)
    return {"slot":slot,"source":"mt5_demo","connected":v.get("connected",False),"as_of":v.get("heartbeat"),"history":v.get("history")}

# Market data is supplied only by the independently verified native workers.
from fastapi import Query
from fastapi.responses import StreamingResponse
import json
import uuid


def known_slot(slot):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")


def catalog_view(slot):
    view=managed_status(slot,include_private=True)
    data=qm.cached_catalog(slot)
    same=bool(view.get("_configured_key") and data.get("account_key")==view["_configured_key"])
    live=bool(view.get("connected") and isinstance(view.get("stream_epoch"),int) and view["stream_epoch"]>0
              and view.get("stream_id") and view.get("_account_key") and
              data.get("account_key")==view["_account_key"] and data.get("stream_id")==view.get("stream_id")
              and data.get("stream_epoch")==view.get("stream_epoch"))
    if live and view.get("account_mode")=="REAL_READ_ONLY":
        live=bool(view.get("market_data_verified") and view.get("market_connected")
                  and 0<=time.time()-data.get("updated_at",0)<=900)
    if live:return data,view,"ready"
    connection=view.get("connection_state")
    if not view.get("connected"):
        cached=same and connection in ("DISCONNECTED","RECONNECTING","CONNECTED_DEMO")
        return data if cached else {},view,"cached" if cached else "connection_required"
    return {},view,"error" if view.get("catalog_state")=="error" else "loading"


def verified_catalog(slot):
    data,view,kind=catalog_view(slot)
    if kind!="ready":raise HTTPException(409,"Verified broker catalog is not ready")
    return data,view


@app.get("/api/demo/{slot}/symbols")
def symbols(slot:str,query:str=Query("",max_length=128),category:str=Query("",max_length=32),
            limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0)):
    known_slot(slot)
    data,view,kind=catalog_view(slot)
    page=qm.filter_symbols(data,query,category,limit,cursor)
    return {**page,"catalog_state":kind,"selectable":kind=="ready","version":data.get("refresh_id"),
            "stream_epoch":view.get("stream_epoch"),"retry_after_ms":3000,
            "reason":None if kind=="ready" else view.get("reason") or "Waiting for verified MT5 connection"}


@app.get("/api/demo/{slot}/symbol-info")
def symbol_info(slot:str,symbol:str=Query(...,min_length=1,max_length=128)):
    known_slot(slot)
    data,_=verified_catalog(slot)
    row=next((x for x in data["symbols"] if x["symbol"]==symbol),None)
    if row is None:raise HTTPException(404,"Symbol not in broker catalog")
    return row


@app.post("/api/demo/{slot}/catalog-refresh")
def refresh_catalog(slot:str,request:Request):
    local_mutation(request)
    known_slot(slot)
    if not demo_control_enabled():raise HTTPException(403,"Native demo runtime required")
    verified_catalog(slot)
    token=uuid.uuid4().hex
    qm.write(slot,"catalog-refresh",{"id":token},durable=True)
    return {"requested":True,"version":token}


@app.post("/api/demo/{slot}/reconnect")
def reconnect_worker(slot:str,request:Request):
    local_mutation(request)
    known_slot(slot)
    if not demo_control_enabled():raise HTTPException(403,"Native demo runtime required")
    from .account_manager import AccountStore
    store=AccountStore()
    if store.path.exists() and store.pending(slot):raise HTTPException(409,"Account switch pending")
    import json
    from .process_lock import identity_state, FileLock
    guard=FileLock(demo_state.ROOT/f"{slot}.reconnect.guard")
    if not guard.acquire():raise HTTPException(409,"Reconnect already requested")
    try:
        runtime=demo_state.ROOT.parent/"launcher"/"runtime.json"
        try:
            managed=json.loads(runtime.read_text(encoding="utf-8"))
            worker=json.loads((demo_state.ROOT/f"{slot}.lock").read_text(encoding="utf-8"))
            status=demo_state.read_strict(slot,"status",{})
            role=managed["roles"][slot]
            owned=(managed.get("storage_id")==demo_state.storage_id() and
                   identity_state(managed["supervisor"])=="alive" and identity_state(role)=="alive" and
                   identity_state(worker)=="alive" and role["pid"] in (worker["pid"],status.get("worker_parent_pid")))
        except (OSError,ValueError,KeyError,TypeError):
            owned=False
        if not owned:raise HTTPException(409,"Managed worker ownership could not be verified")
        previous=qm.read_strict(slot,"reconnect",{}) or {}
        if time.time()-previous.get("requested_at",0)<30:
            raise HTTPException(429,"Wait 30 seconds before retrying")
        demo_state.command(slot,False)
        qm.write(slot,"reconnect",{"id":uuid.uuid4().hex,"requested_at":time.time()},durable=True)
        return {"requested":True,"read_only":True}
    finally:guard.release()


class Selection(BaseModel):
    model_config=ConfigDict(extra="forbid")
    symbol:str=Field(min_length=1,max_length=128)
    timeframe:str=Field(min_length=1,max_length=8)
    expected_generation:int=Field(ge=0,strict=True)


@app.get("/api/demo/{slot}/selection")
def get_selection(slot:str):
    known_slot(slot)
    v=managed_status(slot)
    return {**scoped_selection(slot),"active_symbol":v.get("symbol"),"active_timeframe":v.get("timeframe"),
            "active_generation":v.get("generation",0)}


@app.post("/api/demo/{slot}/selection")
def set_selection(slot:str,body:Selection,request:Request):
    local_mutation(request)
    known_slot(slot)
    if not demo_control_enabled():raise HTTPException(403,"Native demo runtime required")
    if body.timeframe not in qm.TIMEFRAMES or any(ord(c)<32 for c in body.symbol):
        raise HTTPException(422,"Invalid symbol or timeframe")
    data,view=verified_catalog(slot)
    if not any(x["symbol"]==body.symbol for x in data["symbols"]):
        raise HTTPException(404,"Symbol not in broker catalog")
    if view.get("account_mode")=="REAL_READ_ONLY":
        if not (view.get("market_data_verified") and view.get("market_connected")):
            raise HTTPException(409,"Verified market-data session required")
    from .bot_store import BotStore
    display_only=bool(view.get("_account_key") and body.symbol==view.get("symbol") and
        (view.get("account_mode")=="REAL_READ_ONLY" or
         BotStore().config(view["_account_key"],slot,body.symbol)["policy"]=="DYNAMIC_RISK_V1"))
    if not display_only and view.get("account_mode")!="REAL_READ_ONLY" and (view.get("positions_data")!=[] or view.get("orders_data")!=[] or view.get("reconciliation_required") is not False):
        raise HTTPException(409,"Positions, orders or reconciliation prevent switching")
    try:return qm.request_selection(slot,body.symbol,body.timeframe,body.expected_generation,view.get("_account_key"),view.get("stream_id"),display_only)
    except (RuntimeError,OSError):raise HTTPException(409,"Selection changed or busy; refresh and retry") from None


def public_snapshot(slot, message, view):
    if not message or not view.get("connected") or message.get("stream_id")!=view.get("stream_id") or \
       message.get("stream_epoch")!=view.get("stream_epoch") or message.get("generation")!=view.get("generation"):
        return None
    if not selection_stable(slot,message.get("generation")):return None
    message=dict(message)
    tick=message.get("tick") or {}
    source=tick.get("source_time_msc")
    limit=message.get("max_tick_age_sec",10)
    fresh=isinstance(source,(int,float)) and 0<=time.time()-source/1000<=limit
    message["worker_connected"]=True
    message["tick_fresh"]=bool(fresh and message.get("market_state")=="LIVE")
    if not message["tick_fresh"]:message["expected_bar_close_time_msc"]=None
    message["api_published_at_ms"]=int(time.time()*1000)
    return message


@app.get("/api/demo/{slot}/chart")
def chart_data(slot:str):
    known_slot(slot)
    view=managed_status(slot)
    return public_snapshot(slot,qm.chart_snapshot(slot),view)


@app.get("/api/demo/stream")
async def demo_stream(request:Request):
    async def events():
        previous={s:None for s in IDS}
        next_heartbeat=0
        views={}
        telemetry={}
        reaction_views={}
        reaction_keys={}
        bot_views={}
        bot_parts={}
        from .quad_diagnostics import Diagnostics, StageError
        diagnostics={s:Diagnostics(s) for s in IDS}
        def encode(message):
            return "data: "+json.dumps(message,allow_nan=False,separators=(",",":"))+"\n\n"
        while not await request.is_disconnected():
            now=time.time()
            heartbeat=now>=next_heartbeat
            if heartbeat:
                views={s:managed_status(s,include_private=True) for s in IDS}
                from .signal_api import scope as reaction_scope
                reaction_keys={s:reaction_scope(s)[0] for s in IDS}
                next_heartbeat=now+2
                ready=[demo_control_enabled() and can_start(views[s]) for s in IDS]
                yield encode({"type":"summary","synchronized":aligned(list(views.values())),
                              "start_all_ready":all(ready) and aligned(list(views.values())) and independent(list(views.values()))})
            for slot in IDS:
                from .bot_api import snapshot as bot_snapshot
                view=views.get(slot,{})
                key=reaction_keys.get(slot)
                bot=bot_snapshot(slot,(key,slot,view.get("symbol")),view) if key and view.get("connected") else None
                comparable={k:v for k,v in bot.items() if k!="updated_at_msc"} if bot else None
                if bot_views.get(slot,False)!=comparable:
                    bot_views[slot]=comparable
                    context={k:view.get(k) for k in ("symbol","timeframe","stream_id","stream_epoch","generation")}
                    yield encode({"type":"bot_status","slot":slot,**context,"data":bot})
                    for kind,part in (("entry_update","scanner"),("risk_preview","risk")):
                        value=bot.get(part) if bot else None
                        if bot_parts.get((slot,kind),False)!=value:
                            bot_parts[(slot,kind)]=value
                            yield encode({"type":kind,"slot":slot,**context,"data":value})
                if heartbeat and key and view.get("connected") and view.get("symbol"):
                    from .bot_store import BotStore
                    from .demo_state import ROOT
                    path=ROOT/("bots-real.sqlite" if view.get("account_mode")=="REAL_READ_ONLY" else "bots.sqlite")
                    if path.exists():
                        store=BotStore(path)
                        for kind,record in (("trade_update","review"),("learning_update","evaluation")):
                            try:rows=store.page(key,slot,view["symbol"],record,1)["rows"]
                            except (OSError,RuntimeError,ValueError,sqlite3.Error):
                                continue  # A research journal failure must not interrupt market SSE.
                            value=rows[0] if rows else None
                            if bot_parts.get((slot,kind),False)!=value:
                                bot_parts[(slot,kind)]=value
                                yield encode({"type":kind,"slot":slot,"data":value,
                                    **{k:view.get(k) for k in ("symbol","timeframe","stream_id","stream_epoch","generation")}})
                from .reaction_api import current as current_reaction, update as reaction_update
                reaction=current_reaction(slot, views.get(slot, {}), reaction_keys.get(slot))
                change=reaction_update(reaction_views.get(slot), reaction)
                if change:
                    reaction_views[slot]=reaction
                    yield encode({"slot":slot, **change, "api_published_at_ms":int(time.time()*1000)})
                try:
                    message,key=qm.stream_update(slot,previous[slot])
                    if message:
                        public=public_snapshot(slot,message,views.get(slot,{}))
                        if public:
                            payload=encode(public)
                            previous[slot]=key
                            yield payload
                except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
                    diagnostics[slot].record(StageError("SSE_PUBLISH",kind=type(exc).__name__))
                    previous[slot]=None
                if heartbeat:
                    view=views[slot]
                    context={"slot":slot,"symbol":view.get("symbol"),"timeframe":view.get("timeframe"),
                             "generation":view.get("generation",0),"stream_id":view.get("stream_id"),
                             "stream_epoch":view.get("stream_epoch",0),"api_published_at_ms":int(now*1000)}
                    selection=scoped_selection(slot)
                    for kind,value in (("selection_ack",selection),
                        ("market_status",{k:view.get(k) for k in ("connection_state","market_state","strategy_state","tick_fresh")})):
                        marker=(slot,kind)
                        if telemetry.get(marker)!=value:
                            telemetry[marker]=value
                            yield encode({**context,"type":kind,"data":value})
                    yield encode({**context,"type":"heartbeat","connected":view.get("connected"),
                                  "tick_fresh":view.get("tick_fresh"),"selection":selection})
                    panel={k:v for k,v in view.items() if k not in ("_account_key","_login_key","_configured_key",
                           "candles","events","history","history_data","strategy_history_data")}
                    from .signal_api import current as current_signal
                    signal=current_signal(slot)
                    marker=(slot,"signal_update")
                    if telemetry.get(marker,False)!=signal:
                        telemetry[marker]=signal
                        yield encode({**context,"type":"signal_update","data":signal})
                    panel["start_ready"]=demo_control_enabled() and can_start(view)
                    if telemetry.get(slot)!=panel:
                        telemetry[slot]=panel
                        yield encode({**context,"type":"account","data":panel})
            await asyncio.sleep(.2)
    return StreamingResponse(events(),media_type="text/event-stream",
        headers={"Cache-Control":"no-cache, no-transform","X-Accel-Buffering":"no","Connection":"keep-alive"})


@app.get("/api/demo/timeframes")
def demo_timeframes():
    return [{"name":name,"seconds":seconds} for name,seconds in qm.TIMEFRAMES.items()]


@app.get("/api/demo/{slot}/broker-history")
def broker_history_page(slot:str,scope:str=Query("account",pattern="^(account|strategy)$"),
                 symbol:str=Query("",max_length=128),limit:int=Query(50,ge=1,le=200),
                 cursor:int=Query(0,ge=0)):
    known_slot(slot)
    view=managed_status(slot,include_private=True)
    if view.get("account_mode","DEMO")!="DEMO":raise HTTPException(403,"Market-data profiles have no broker history")
    data=qm.read(slot,"history",{}) or {}
    if not view.get("connected") or data.get("account_key")!=view.get("_account_key") or data.get("stream_id")!=view.get("stream_id") or data.get("rows") is None:
        raise HTTPException(503,"Broker history unavailable")
    if view.get("account_mode","DEMO")!="DEMO":raise HTTPException(403,"Market-data profiles have no broker history")
    rows=data["rows"]
    if scope=="strategy":rows=[r for r in rows if r.get("magic")==data.get("strategy_magic")]
    if symbol:rows=[r for r in rows if r.get("symbol")==symbol]
    rows=sorted(rows,key=lambda r:(r.get("time_msc") or 0,r.get("ticket") or 0),reverse=True)
    return {"rows":rows[cursor:cursor+limit],"next_cursor":cursor+limit if cursor+limit<len(rows) else None,
            "total":len(rows),"scope":scope}

from .account_routes import router as account_router
app.include_router(account_router)

from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse

@app.exception_handler(RequestValidationError)
async def redact_account_validation(request:Request, exc:RequestValidationError):
    if "/accounts" in request.url.path or "/account-switch" in request.url.path:
        return JSONResponse(status_code=422,content={"detail":"Invalid account request fields"})
    return await request_validation_exception_handler(request,exc)

from .signal_api import router as signal_router
app.include_router(signal_router)
from .reaction_api import router as reaction_router
app.include_router(reaction_router)
from .bot_api import router as bot_router
app.include_router(bot_router)
