from contextlib import asynccontextmanager
import asyncio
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

app=FastAPI(title="Forex Trading Studio – research only",version="0.3.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=["http://localhost:3000","http://127.0.0.1:3000"],allow_methods=["GET","POST"],allow_headers=["Content-Type"],allow_credentials=False)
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
    return {"status":"ok","mode":"RESEARCH_ONLY","live_execution":False,"database":"postgresql" if db.URL.startswith("postgresql") else "sqlite"}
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
            await ws.send_json({"mode":"RESEARCH_ONLY","connected":True,"live_execution":False})
            await asyncio.sleep(5)
    except (WebSocketDisconnect,RuntimeError):
        return

from .advanced import IDS, analyze
from .strategies import validate_params
from . import demo_state
from dataclasses import asdict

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
    panels=[demo_state.status(s) for s in IDS]
    return {"mode":"DEMO_ONLY","panels":panels,"synchronized":all(p.get("connected") for p in panels) and len({(p.get("symbol"),p.get("timeframe"),p.get("last_bar")) for p in panels})==1}

class Control(BaseModel):
    model_config=ConfigDict(extra="forbid")
    enabled:bool

@app.post("/api/demo/{slot}/control")
def control(slot:str,body:Control,request:Request):
    # Local-only dashboard mutation. Not an order endpoint, no real account support.
    origin=request.headers.get("origin")
    if origin not in ("http://localhost:3000","http://127.0.0.1:3000","http://localhost:3100","http://127.0.0.1:3100") or request.headers.get("x-studio-control")!="local-demo":
        raise HTTPException(403,"Local dashboard only")
    if slot not in (*IDS,"all"):raise HTTPException(404,"Unknown slot")
    slots=IDS if slot=="all" else (slot,)
    if body.enabled:
        views=[demo_state.status(s) for s in slots]
        if any(not (v.get("connected") and v.get("armed") and v.get("state")=="PAUSED") or v.get("reconciliation_required") or not 0<=v.get("tick_age_sec",1e9)<=30 for v in views):
            raise HTTPException(409,"Workers must be connected, armed, fresh, paused and reconciled")
        if slot=="all" and len({(v.get("symbol"),v.get("timeframe"),v.get("last_bar")) for v in views})!=1:
            raise HTTPException(409,"All workers must have aligned bars")
    return [demo_state.command(s,body.enabled) for s in slots]

@app.get("/api/demo/{slot}/journal")
def demo_journal(slot:str):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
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
    return IntentLedger().rows(slot,limit)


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
    v=demo_state.status(slot)
    return {"slot":slot,"source":"mt5_demo","connected":v.get("connected",False),"as_of":v.get("heartbeat"),"history":v.get("history")}
