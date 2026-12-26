"""Windows-only demo terminal bridge. Never import MT5 on the web server.
Each slot runs in a separate process with a distinct portable terminal and account.
Defaults to read only; no live money path. No blind retry of an ambiguous order.
"""
from __future__ import annotations
import argparse,json,math,time,sys,os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager
from .process_lock import FileLock, process_identity, same_process
from .advanced import IDS,analyze
from .strategies import validate_params
from .data import Candle
from . import demo_state as state
from .demo_ledger import IntentLedger

def utc(t):return datetime.fromtimestamp(float(t),timezone.utc).isoformat().replace("+00:00","Z")
def require_demo(mt, cfg):
    a=mt.account_info()
    if not a or a.trade_mode!=mt.ACCOUNT_TRADE_MODE_DEMO or int(a.login)!=int(cfg["login"]) or a.server!=cfg["server"]:
        raise RuntimeError("Account is not the explicitly configured demo account")
    return a

def guard(mt,cfg,tick,info,account,ledger,now):
    if not all(math.isfinite(float(v)) for v in [tick.bid,tick.ask,account.equity,account.margin_free]):raise RuntimeError("Invalid market/account value")
    if not 0<tick.bid<=tick.ask or not 0<=now-tick.time_msc/1000<=cfg["max_tick_age_sec"]:raise RuntimeError("Stale or invalid tick")
    if not math.isfinite(info.point) or info.point<=0 or (tick.ask-tick.bid)/info.point>cfg["max_spread_points"]:raise RuntimeError("Spread limit")
    if not account.trade_allowed or not account.trade_expert:raise RuntimeError("Trading disabled at terminal/account")
    peak=max(float(ledger.get("peak",0)),float(account.equity))
    if peak<=0 or account.equity<=0 or 100*(peak-account.equity)/peak>=cfg["max_drawdown_pct"]:raise RuntimeError("Drawdown limit")
    if account.margin_free<cfg["min_free_margin"]:raise RuntimeError("Free margin limit")
    start_eq=float(ledger.get("day_start_equity",account.equity))
    if start_eq<=0 or (start_eq-account.equity)*100/start_eq>=cfg.get("max_daily_loss_pct",2):raise RuntimeError("Daily loss limit")
    return peak

def bars_from_mt(mt,symbol,tf,count,info):
    raw=mt.copy_rates_from_pos(symbol,tf,1,count)
    if raw is None or len(raw)<60:raise RuntimeError("Insufficient closed bars")
    bars=[Candle(utc(v["time"]),float(v["open"]),float(v["high"]),float(v["low"]),float(v["close"]),float(v["tick_volume"]),
        float(v["spread"])*float(info.point)/float(v["close"])*10000) for v in raw]
    if any(a.time>=b.time for a,b in zip(bars,bars[1:])):raise RuntimeError("Invalid bar order")
    for b in bars:
        if not all(math.isfinite(v) and v>0 for v in (b.open,b.high,b.low,b.close)) or b.high<max(b.open,b.close,b.low) or b.low>min(b.open,b.close,b.high) or not math.isfinite(b.volume) or b.volume<0 or b.spread_bps is None or not 0<=b.spread_bps<=1000:
            raise RuntimeError("Invalid OHLC, volume or spread")
    return bars

def verify_config(c):
    required=("terminal_path","login","server","symbol","timeframe","volume","max_spread_points","max_tick_age_sec","max_drawdown_pct","min_free_margin","stop_points","take_points","magic","fill_mode","max_loss_pct")
    if any(k not in c for k in required):raise ValueError("Missing required config keys")
    if c["timeframe"] not in ("M5","M15","M30","H1","H4"):raise ValueError("Unsupported timeframe")
    for k,lo,hi in [("volume",.01,.1),("max_spread_points",1,1000),("max_tick_age_sec",1,30),("max_drawdown_pct",.1,10),("max_loss_pct",.01,1),("min_free_margin",0,1e9),("stop_points",1,100000),("take_points",1,100000),("magic",1,2147483647)]:
        if not isinstance(c[k],(int,float)) or isinstance(c[k],bool) or not math.isfinite(c[k]) or not lo<=c[k]<=hi:raise ValueError(f"Invalid {k}")
    for k,default,lo,hi in [("max_daily_loss_pct",2,.1,10),("max_daily_entries",5,1,100)]:
        v=c.get(k,default)
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi or k=="max_daily_entries" and int(v)!=v:raise ValueError(f"Invalid {k}")
    if c["fill_mode"] not in ("FOK","IOC","RETURN"):raise ValueError("Select broker-supported fill mode")
    if not c["terminal_path"] or not str(c["login"]).isdigit() or int(c["login"])<=0 or not c["server"] or "DEMO_SERVER_NAME" in c["server"]:raise ValueError("Configure dedicated terminal, demo login, server")
    if not isinstance(c["symbol"],str) or not c["symbol"].strip():raise ValueError("Configure broker symbol")
    return c

def instrument_settings(mt,cfg,info):
    """Validate broker specifications without submitting an order."""
    point=float(info.point);step=float(info.volume_step)
    if not all(math.isfinite(x) and x>0 for x in (point,step,info.volume_min,info.volume_max)):
        raise RuntimeError("Invalid broker instrument specification")
    flags=int(info.filling_mode)
    fill=cfg["fill_mode"]
    supported=(bool(flags & 1) if fill=="FOK" else bool(flags & 2) if fill=="IOC"
               else info.trade_exemode!=getattr(mt,"SYMBOL_TRADE_EXECUTION_MARKET",2))
    volume=float(cfg["volume"])
    volume_ok=info.volume_min<=volume<=info.volume_max and abs(volume/step-round(volume/step))<=1e-7
    stops_ok=min(cfg["stop_points"],cfg["take_points"])>=max(info.trade_stops_level,1)
    return {"point":point,"volume_step":step,"volume_min":float(info.volume_min),
            "volume_max":float(info.volume_max),"trade_stops_level":int(info.trade_stops_level),
            "fill_mode":fill,"fill_supported":supported,"volume_valid":volume_ok,"stops_valid":stops_ok}

def verify_portable(mt,cfg):
    terminal=mt.terminal_info()
    expected=Path(cfg["terminal_path"]).resolve().parent
    if not terminal or not getattr(terminal,"data_path",None) or Path(terminal.data_path).resolve()!=expected:
        raise RuntimeError("Terminal must use its dedicated portable data folder")

@contextmanager
def worker_lock(slot):
    if slot not in IDS:raise ValueError("Invalid slot")
    lock=state.ROOT/f"{slot}.lock"
    guard=FileLock(state.ROOT/f"{slot}.guard")
    if not guard.acquire():raise RuntimeError("Worker already running")
    token=None
    try:
        if lock.exists():
            raw=lock.read_text(encoding="utf-8").strip()
            try:
                record=json.loads(raw)
                if isinstance(record,int):
                    if process_identity(record) is not None:raise RuntimeError("Legacy worker lock still active")
                elif isinstance(record,dict):
                    identity=process_identity(record["pid"])
                    if identity is not None and (identity==record or identity["created"]==record["created"]):
                        raise RuntimeError("Worker lock still active")
                else:raise ValueError()
            except (ValueError,KeyError,OSError,TypeError):
                raise RuntimeError("Worker lock ownership cannot be verified") from None
            lock.unlink()
        token=json.dumps(process_identity(os.getpid()),sort_keys=True)
        try:
            with lock.open("x",encoding="utf-8") as out:out.write(token)
        except FileExistsError:raise RuntimeError("Worker already running") from None
        yield
    finally:
        if token and lock.exists() and lock.read_text(encoding="utf-8")==token:
            lock.unlink()
        guard.release()

def stop_requested():
    path=os.getenv("STUDIO_WORKER_STOP_FILE")
    return bool(path and Path(path).is_file())

def append_log(slot,event):
    # Retain last 500 events for dashboard; append-only records in JSONL file for audit.
    with (state.ROOT/f"{slot}.audit.jsonl").open("a",encoding="utf-8") as f:
        f.write(json.dumps(event,allow_nan=False)+"\n");f.flush()
    current=state.read(slot,"journal",[]) or []
    state.write(slot,"journal",(current+[event])[-500:])

def attempt_open(mt,slot,cfg,bars,target,account,tick,info,ledger):
    # A single account is dedicated to its strategy. Never alter another position/order.
    if not target or stop_requested():return
    account=require_demo(mt,cfg)
    guard(mt,cfg,tick,info,account,ledger,time.time())
    if not (state.read_strict(slot,"control",{}) or {}).get("enabled"):return
    if ledger.get("blocked"):raise RuntimeError("Previous order outcome needs manual reconciliation")
    if ledger.get("last_bar")==bars[-1].time:return
    intents=IntentLedger()
    key=intents.account_key(cfg["server"],cfg["login"])
    day_start=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    if intents.outstanding(slot,key):raise RuntimeError("Unreconciled intent")
    if intents.count_today(slot,key,day_start)>=cfg.get("max_daily_entries",5):raise RuntimeError("Daily order cap")
    positions=mt.positions_get();orders=mt.orders_get()
    if positions is None or orders is None:raise RuntimeError("Unable to reconcile positions/orders")
    if positions or orders:return
    volume=float(cfg["volume"])
    if volume<info.volume_min or volume>info.volume_max or abs(volume/info.volume_step-round(volume/info.volume_step))>1e-7:raise RuntimeError("Unsupported lot step")
    if min(cfg["stop_points"],cfg["take_points"])<max(info.trade_stops_level,1):raise RuntimeError("Stops below broker minimum")
    price=tick.ask if target>0 else tick.bid
    typ=mt.ORDER_TYPE_BUY if target>0 else mt.ORDER_TYPE_SELL
    margin=mt.order_calc_margin(typ,cfg["symbol"],volume,price)
    if margin is None or margin<0 or margin>account.margin_free-cfg["min_free_margin"]:raise RuntimeError("Margin insufficient")
    sl=round(price-target*cfg["stop_points"]*info.point,info.digits)
    tp=round(price+target*cfg["take_points"]*info.point,info.digits)
    projected=mt.order_calc_profit(typ,cfg["symbol"],volume,price,sl)
    if projected is None or not math.isfinite(projected) or projected>=0 or -projected>account.equity*cfg["max_loss_pct"]/100:raise RuntimeError("Estimated stop loss exceeds demo risk cap")
    req={"action":mt.TRADE_ACTION_DEAL,"symbol":cfg["symbol"],"volume":volume,"type":typ,"price":price,"sl":sl,"tp":tp,"deviation":10,
         "magic":int(cfg["magic"]),"comment":f"DEMO-{slot}","type_time":mt.ORDER_TIME_GTC,"type_filling":getattr(mt,"ORDER_FILLING_"+cfg["fill_mode"])}
    # Unique journal intent is committed before check or send, never blindly retry.
    uid=intents.reserve(slot,key,bars[-1].time,cfg["symbol"],target,req)
    if not uid:return
    req["comment"]="D"+uid[:22]
    ledger["last_bar"]=bars[-1].time
    state.write(slot,"ledger",ledger)
    try:
        check=mt.order_check(req)
        if check is None or check.retcode!=0:
            intents.transition(uid,"RESERVED","CHECK_REJECTED",{"retcode":getattr(check,"retcode",None)})
            append_log(slot,{"time":utc(time.time()),"event":"REJECTED_CHECK","retcode":getattr(check,"retcode",None),"intent":uid})
            return
        a=require_demo(mt,cfg);latest=mt.symbol_info_tick(cfg["symbol"])
        if not latest:raise RuntimeError("No tick")
        guard(mt,cfg,latest,info,a,ledger,time.time())
        if stop_requested() or not (state.read_strict(slot,"control",{}) or {}).get("enabled"):raise RuntimeError("Paused before send")
        positions=mt.positions_get();orders=mt.orders_get()
        if positions is None or orders is None or positions or orders:raise RuntimeError("Position state changed; reconcile")
        live_price=latest.ask if target>0 else latest.bid
        if abs(live_price-price)/info.point>10:raise RuntimeError("Quote moved since order_check")
        # Reread account immediately before request, then make only one demo send.
        require_demo(mt,cfg)
    except Exception:
        intents.transition(uid,"RESERVED","CANCELLED")
        raise
    intents.transition(uid,"RESERVED","SENDING")
    begin=time.monotonic()
    try:result=mt.order_send(req)
    except Exception:
        intents.transition(uid,"SENDING","UNKNOWN",{"reason":"exception"})
        raise RuntimeError("Demo request outcome unknown; reconcile") from None
    elapsed=round((time.monotonic()-begin)*1000,1)
    accepted=result is not None and result.retcode==mt.TRADE_RETCODE_DONE and bool(getattr(result,"deal",0))
    ev={"time":utc(time.time()),"bar":bars[-1].time,"event":"DEMO_FILLED" if accepted else "DEMO_RESULT_RECONCILE","retcode":getattr(result,"retcode",None),"order":getattr(result,"order",None),"deal":getattr(result,"deal",None),"volume":volume,"requested_price":price,"fill_price":getattr(result,"price",None),"latency_ms":elapsed,"side":"BUY" if target==1 else "SELL","sl":sl,"tp":tp,"intent":uid}
    intents.transition(uid,"SENDING","FILLED" if accepted else "UNKNOWN",ev)
    append_log(slot,ev)
    if not accepted:raise RuntimeError("Demo request outcome uncertain; reconcile")

def reconcile(mt,slot,cfg,intents):
    """Read-only evidence. Never unlock negative/ambiguous results or issue a retry."""
    account=require_demo(mt,cfg);key=intents.account_key(cfg["server"],cfg["login"])
    for row in intents.outstanding(slot,key):
        if row["status"]=="RESERVED":
            # Exclusive process lock: RESERVED means order_send was never entered.
            intents.transition(row["id"],"RESERVED","CANCELLED",{"reason":"restart before send"})
            continue
        begin=datetime.fromtimestamp(row["created"]-60,timezone.utc)
        deals=mt.history_deals_get(begin,datetime.now(timezone.utc))
        if deals is None:continue
        comment="D"+row["id"][:22]
        matches=[d for d in deals if str(d.comment)==comment and int(d.magic)==cfg["magic"] and d.symbol==row["symbol"] and d.entry==mt.DEAL_ENTRY_IN]
        if len(matches)==1:
            d=matches[0];requested=json.loads(row["request"])
            if abs(d.volume-requested["volume"])<1e-9:
                intents.transition(row["id"],row["status"],"RECONCILED",{"deal":int(d.ticket),"volume":float(d.volume),"fill_price":float(d.price),"time":utc(d.time)})
    return bool(intents.outstanding(slot,key))

def broker_history(mt,cfg,days=30):
    from datetime import timedelta
    end=datetime.now(timezone.utc);deals=mt.history_deals_get(end-timedelta(days=days),end)
    if deals is None:return None
    matched=[d for d in deals if d.symbol==cfg["symbol"] and d.magic==cfg["magic"]]
    net=sum(float(d.profit+d.commission+d.swap+d.fee) for d in matched)
    # Deal exits are not complete round trips if partially filled/closed; label correctly.
    exits=[d for d in matched if d.entry in (mt.DEAL_ENTRY_OUT,mt.DEAL_ENTRY_OUT_BY)]
    return {"period_days":days,"net_deal_pnl":round(net,4),"exit_deals":len(exits),"positive_exit_deals":sum(d.profit+d.commission+d.swap+d.fee>0 for d in exits),
            "recent":[{"ticket":int(d.ticket),"time":utc(d.time),"entry":int(d.entry),"volume":float(d.volume),"price":float(d.price),"net":round(float(d.profit+d.commission+d.swap+d.fee),4)} for d in matched[-100:]]}

def run(slot,cfg,armed):
    # Optional dependency on Windows; no credential values passed or logged. Login via terminal UI.
    import MetaTrader5 as mt
    state.command(slot,False) # never automatically resume on restart
    tf=getattr(mt,"TIMEFRAME_"+cfg["timeframe"])
    ledger=state.read_strict(slot,"ledger",{}) or {}
    if ledger.get("identity") not in (None,f"{cfg['server']}:{cfg['login']}"):raise RuntimeError("Ledger account mismatch")
    ledger["identity"]=f"{cfg['server']}:{cfg['login']}"
    initialized=False
    intents=IntentLedger();key=intents.account_key(cfg["server"],cfg["login"]);last_history=0;history=None;was_initialized=False
    try:
        failures=0
        while not stop_requested():
            snap={"heartbeat":time.time(),"storage_id":state.storage_id(),"runtime_mode":"WINDOWS_MT5_DEMO","connected":False,"state":"OFFLINE","armed":armed,"symbol":cfg["symbol"],"timeframe":cfg["timeframe"],"source":"mt5_demo"}
            try:
                if not initialized:
                    initialized=bool(mt.initialize(path=cfg["terminal_path"],timeout=10000,portable=True))
                    if not initialized:raise RuntimeError("MT5 initialization failed")
                    verify_portable(mt,cfg)
                account=require_demo(mt,cfg)
                snap.update(demo_verified=True,account_key=key,login_key=intents.account_key("",cfg["login"]))
                if not was_initialized:
                    was_initialized=True
                    if reconcile(mt,slot,cfg,intents):state.command(slot,False)
                if not mt.symbol_select(cfg["symbol"],True):raise RuntimeError("Symbol unavailable")
                info=mt.symbol_info(cfg["symbol"]);tick=mt.symbol_info_tick(cfg["symbol"])
                if not info or not tick:raise RuntimeError("No instrument/tick")
                instrument=instrument_settings(mt,cfg,info)
                bars=bars_from_mt(mt,cfg["symbol"],tf,300,info)
                p=validate_params(slot,cfg.get("params",{}));signals,events=analyze(bars,slot,p)
                pos=mt.positions_get()
                if pos is None:raise RuntimeError("Position reconciliation unavailable")
                today=datetime.now(timezone.utc).date().isoformat()
                if ledger.get("day")!=today:
                    ledger["day"]=today;ledger["day_start_equity"]=float(account.equity)
                ledger["peak"]=max(float(ledger.get("peak",0)),float(account.equity))
                state.write(slot,"ledger",ledger)
                ctl=state.read_strict(slot,"control",{}) or {};requested=ctl.get("enabled")
                outstanding=bool(intents.outstanding(slot,key)) or bool(ledger.get("blocked"))
                if outstanding:
                    state.command(slot,False);requested=False
                if time.monotonic()-last_history>=30:
                    history=broker_history(mt,cfg);last_history=time.monotonic()
                trade_ready=False
                try:
                    guard(mt,cfg,tick,info,account,ledger,time.time())
                    trade_ready=all(instrument[k] for k in ("fill_supported","volume_valid","stops_valid"))
                except RuntimeError:
                    pass
                snap.update(connected=True,state="RUNNING" if armed and requested else "PAUSED" if armed else "READ_ONLY",
                    account_alias=f"Demo {IDS.index(slot)+1:02}",equity=float(account.equity),balance=float(account.balance),
                    currency=account.currency,drawdown_pct=round(100*(ledger["peak"]-account.equity)/max(ledger["peak"],1),2),
                    bid=float(tick.bid),ask=float(tick.ask),spread_points=round((tick.ask-tick.bid)/info.point,2),tick_time=utc(tick.time),tick_epoch=tick.time_msc/1000,tick_max_age_sec=cfg["max_tick_age_sec"],instrument=instrument,trade_ready=trade_ready,
                    candles=[asdict(b) for b in bars[-100:]],events=[asdict(e) for e in events[-30:]],target=signals[-1],
                    positions=len(pos),floating_pnl=float(account.profit),last_bar=bars[-1].time,history=history,reconciliation_required=outstanding,
                    risk={"max_drawdown_pct":cfg["max_drawdown_pct"],"max_loss_pct":cfg["max_loss_pct"],"max_daily_loss_pct":cfg.get("max_daily_loss_pct",2),"max_daily_entries":cfg.get("max_daily_entries",5),"day_start_equity":ledger.get("day_start_equity")})
                if armed and requested:
                    guard(mt,cfg,tick,info,account,ledger,time.time())
                    if not all(instrument[k] for k in ("fill_supported","volume_valid","stops_valid")):
                        raise RuntimeError("Broker instrument settings do not match configuration")
                    # Only fresh signal transitions, not stale state repeated after reconnect.
                    if signals[-1]!=signals[-2] and signals[-1]:
                        interval={"M5":300,"M15":900,"M30":1800,"H1":3600,"H4":14400}[cfg["timeframe"]]
                        end=datetime.fromisoformat(bars[-1].time.replace("Z","+00:00")).timestamp()+interval
                        if 0<=time.time()-end<=30 and float(ctl.get("changed_at",0))<=end:
                            attempt_open(mt,slot,cfg,bars,signals[-1],account,tick,info,ledger)
                snap["reconciliation_required"]=bool(ledger.get("blocked")) or bool(intents.outstanding(slot,key))
            except Exception as e:
                # Keep messages generic; never echo paths, raw API errors or credentials.
                snap["state"]="BLOCKED";snap["reason"]=str(e) if isinstance(e,RuntimeError) and type(e) is RuntimeError else "Worker exception; inspect local configuration"
                snap["reason"]=snap["reason"][:180]
                state.command(slot,False)
                if not snap.get("connected"):
                    if initialized:mt.shutdown()
                    initialized=False;was_initialized=False
            snap["heartbeat"]=time.time();state.write(slot,"status",snap)
            failures=0 if snap.get("connected") else failures+1
            delay=(2,5,10,30)[min(max(failures-1,0),3)] if failures else 2
            for _ in range(delay):
                if stop_requested():break
                time.sleep(1)
    finally:
        state.command(slot,False)
        state.write(slot,"status",{"heartbeat":time.time(),"storage_id":state.storage_id(),"runtime_mode":"WINDOWS_MT5_DEMO","connected":False,"state":"OFFLINE"})
        if initialized:mt.shutdown()

def main():
    if os.name!="nt" or os.getenv("STUDIO_RUNTIME_MODE")!="WINDOWS_MT5_DEMO":
        raise SystemExit("MT5 workers require native Windows demo runtime; use scripts/run-windows.ps1")
    ap=argparse.ArgumentParser();ap.add_argument("--slot",required=True,choices=IDS);ap.add_argument("--config",required=True);ap.add_argument("--arm-demo",action="store_true")
    args=ap.parse_args();all_cfg=json.loads(Path(args.config).read_text(encoding="utf-8"))
    entries=[verify_config(all_cfg[k]) for k in IDS]
    paths=[Path(c["terminal_path"]).resolve() for c in entries]
    if any(p.name.lower()!="terminal64.exe" or not p.is_file() for p in paths):
        raise SystemExit("Four existing terminal64.exe installations required")
    if len({str(p.parent).casefold() for p in paths})!=4 or len({int(c["login"]) for c in entries})!=4:
        raise SystemExit("Four distinct terminal installations and demo identities required")
    try:
        with worker_lock(args.slot):
            run(args.slot,all_cfg[args.slot],args.arm_demo)
    except RuntimeError as e:raise SystemExit(str(e)) from None
if __name__=="__main__":main()
