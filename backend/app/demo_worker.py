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
from .advanced import IDS,analyze,analyze_with_insight
from .strategies import validate_params
from .data import Candle
from . import demo_state as state
from .demo_ledger import IntentLedger
from .quad_market import TIMEFRAMES

class PreflightQuoteChanged(RuntimeError):
    pass

def utc(t):return datetime.fromtimestamp(float(t),timezone.utc).isoformat().replace("+00:00","Z")

def broker_retcode_name(mt, code):
    """Preserve the numeric broker result alongside a readable reason."""
    for name in ("MARKET_CLOSED","TRADE_DISABLED","INVALID_STOPS","NO_MONEY","INVALID_FILL",
                 "REQUOTE","PRICE_CHANGED","PRICE_OFF","REJECT","DONE","PLACED"):
        if code is not None and code==getattr(mt,"TRADE_RETCODE_"+name,object()):
            return "BROKER_"+name
    return "BROKER_RESULT_UNKNOWN" if code is None else "BROKER_RETCODE_"+str(code)
def require_demo(mt, cfg, account=None):
    a=account if account is not None else mt.account_info()
    if not a or a.trade_mode!=mt.ACCOUNT_TRADE_MODE_DEMO or int(a.login)!=int(cfg["login"]) or a.server!=cfg["server"]:
        raise RuntimeError("Account is not the explicitly configured demo account")
    return a

def guard(mt,cfg,tick,info,account,ledger,now):
    if not all(math.isfinite(float(v)) for v in [tick.bid,tick.ask,account.equity,account.margin_free]):raise RuntimeError("Invalid market/account value")
    if not 0<tick.bid<=tick.ask or not 0<=now-tick.time_msc/1000<=cfg["max_tick_age_sec"]:raise RuntimeError("Stale or invalid tick")
    if not account.trade_allowed or not account.trade_expert:raise RuntimeError("TRADING_DISABLED")
    peak=max(float(ledger.get("peak",0)),float(account.equity))
    if peak<=0 or account.equity<=0 or 100*(peak-account.equity)/peak>=cfg["max_drawdown_pct"]:raise RuntimeError("DRAWDOWN_LIMIT")
    if account.margin_free<cfg["min_free_margin"]:raise RuntimeError("FREE_MARGIN_LIMIT")
    if cfg.get("broker_day_equity_required") and cfg.get("broker_day_start_equity") is None:
        raise RuntimeError("BROKER_DAY_EQUITY_UNVERIFIED")
    start_eq=max(float(ledger.get("day_start_equity",account.equity)),float(cfg.get("broker_day_start_equity") or 0))
    if start_eq<=0 or (start_eq-account.equity)*100/start_eq>=cfg.get("max_daily_loss_pct",2):raise RuntimeError("DAILY_LOSS_LIMIT")
    from .spread_policy import evaluate_spread
    spread=evaluate_spread(cfg,tick,info,int(now*1000),bool(cfg.get("spread_policy")))
    if not spread.passed:raise RuntimeError(spread.code)
    return peak

def bars_from_mt(mt,symbol,tf,count,info):
    raw=mt.copy_rates_from_pos(symbol,tf,1,count)
    return bars_from_rates(raw, info)

from .worker_common import bars_from_rates

def verify_config(c):
    required=("terminal_path","login","server","symbol","timeframe","volume","max_spread_points","max_tick_age_sec","max_drawdown_pct","min_free_margin","stop_points","take_points","magic","fill_mode","max_loss_pct")
    if any(k not in c for k in required):raise ValueError("Missing required config keys")
    if c["timeframe"] not in TIMEFRAMES:raise ValueError("Unsupported timeframe")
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

def verify_portable(mt,cfg,terminal=None):
    terminal=terminal if terminal is not None else mt.terminal_info()
    expected=Path(cfg["terminal_path"]).resolve().parent
    if not terminal or not getattr(terminal,"data_path",None) or Path(terminal.data_path).resolve()!=expected:
        raise RuntimeError("Terminal must use its dedicated portable data folder")

from .worker_common import worker_lock, stop_requested

def append_log(slot,event,key=None,symbol=None):
    # Retain the original audit file and index new events by account and slot.
    if key:
        import uuid
        IntentLedger().event(slot,key,symbol,event,uuid.uuid4().hex)
    with (state.ROOT/f"{slot}.audit.jsonl").open("a",encoding="utf-8") as f:
        f.write(json.dumps(event,allow_nan=False)+"\n");f.flush()
    current=state.read(slot,"journal",[]) or []
    state.write(slot,"journal",(current+[event])[-500:])

def attempt_open(mt,slot,cfg,bars,target,account,tick,info,ledger,*,plan=None,size=None,valid=None,normalize_tick=None):
    from .account_manager import AccountStore
    store=AccountStore()
    if store.path.exists():
        with store.locked():
            if store.pending(slot):return
            return _attempt_open(mt,slot,cfg,bars,target,account,tick,info,ledger,plan=plan,size=size,valid=valid,normalize_tick=normalize_tick)
    return _attempt_open(mt,slot,cfg,bars,target,account,tick,info,ledger,plan=plan,size=size,valid=valid,normalize_tick=normalize_tick)

def _attempt_open(mt,slot,cfg,bars,target,account,tick,info,ledger,*,plan=None,size=None,valid=None,normalize_tick=None):
    # A single account is dedicated to its strategy. Never alter another position/order.
    if ledger.get("virtual") is True:raise RuntimeError("VIRTUAL_ACCOUNT_FORBIDDEN_FOR_EXECUTION")
    if not target or stop_requested():return
    account=require_demo(mt,cfg)
    if plan:
        from .demo_cost_assumption import valid_execution
        if not valid_execution(cfg):raise RuntimeError("Demo cost assumption changed")
        policy_id=(cfg.get("spread_policy") or {}).get("id") or ""
        if policy_id and (getattr(plan,"spread_policy_id","")!=policy_id or
                           getattr(plan,"risk_profile_binding","")!=cfg.get("profile_binding")):
            raise RuntimeError("SPREAD_POLICY_SCOPE_CHANGED")
    if plan:
        from .position_sizing import profile_binding
        info=mt.symbol_info(cfg["symbol"]);tick=mt.symbol_info_tick(cfg["symbol"])
        if tick and normalize_tick:tick=normalize_tick(tick)
        if (not info or not tick or not cfg.get("profile_binding") or
            profile_binding(cfg,cfg["symbol"],plan.account_scope,info)!=cfg["profile_binding"]):
            raise RuntimeError("Broker risk profile changed")
    guard(mt,cfg,tick,info,account,ledger,time.time())
    if not (state.read_strict(slot,"control",{}) or {}).get("enabled"):return
    if ledger.get("blocked"):raise RuntimeError("Previous order outcome needs manual reconciliation")
    intent_bar=str(plan.entry_bar_msc) if plan else bars[-1].time
    if ledger.get("last_bar")==intent_bar:return "SKIPPED_DUPLICATE"
    intents=IntentLedger()
    key=intents.account_key(cfg["server"],cfg["login"])
    if plan and plan.trading_style:
        from .demo_position_adapter import pending_management
        from .bot_store import BotStore
        if pending_management(BotStore(),key,slot,cfg["symbol"]):
            raise RuntimeError("Position management reconciliation required")
    day_start=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    if intents.outstanding(slot,key):raise RuntimeError("Unreconciled intent")
    if intents.count_today(slot,key,day_start)>=cfg.get("max_daily_entries",5):raise RuntimeError("Daily order cap")
    positions=mt.positions_get();orders=mt.orders_get()
    if positions is None or orders is None:raise RuntimeError("Unable to reconcile positions/orders")
    if positions or orders:return "POSITION_OPEN"
    if plan:
        from .position_sizing import broker_size
        if (not valid or not valid() or not size or size.reason!="READY" or
            plan.account_scope!=IntentLedger.account_key(cfg["server"],cfg["login"]) or
            plan.slot!=slot or plan.symbol!=cfg["symbol"] or
            plan.direction!=("BUY" if target>0 else "SELL") or
            not plan.created_at_msc<=int(time.time()*1000)<plan.valid_until_msc):
            raise RuntimeError("Dynamic plan is no longer eligible")
        checked=broker_size(mt,plan,{**cfg,"volume":float(size.volume)},info,account,ledger)
        if checked.reason!="READY" or checked.volume!=size.volume:
            raise RuntimeError("Dynamic risk changed")
    volume=float(size.volume if plan else cfg["volume"])
    if volume<info.volume_min or volume>info.volume_max or abs(volume/info.volume_step-round(volume/info.volume_step))>1e-7:raise RuntimeError("Unsupported lot step")
    if not plan and min(cfg["stop_points"],cfg["take_points"])<max(info.trade_stops_level,1):raise RuntimeError("Stops below broker minimum")
    price=tick.ask if target>0 else tick.bid
    typ=mt.ORDER_TYPE_BUY if target>0 else mt.ORDER_TYPE_SELL
    margin=mt.order_calc_margin(typ,cfg["symbol"],volume,price)
    if margin is None or margin<0 or margin>account.margin_free-cfg["min_free_margin"]:raise RuntimeError("Margin insufficient")
    if plan:
        if price!=plan.expected_entry:
            if plan.scalp_variant:return "PREFLIGHT_QUOTE_CHANGED"
            raise RuntimeError("Quote changed since plan")
        sl,tp=plan.stop_loss,plan.take_profit
        if min((price-sl)*target,(tp-price)*target)<max(info.trade_stops_level,1)*info.point:
            raise RuntimeError("Stops below broker minimum")
    else:
        sl=round(price-target*cfg["stop_points"]*info.point,info.digits)
        tp=round(price+target*cfg["take_points"]*info.point,info.digits)
    projected=mt.order_calc_profit(typ,cfg["symbol"],volume,price,sl)
    if projected is None or not math.isfinite(projected) or projected>=0 or -projected>account.equity*cfg["max_loss_pct"]/100:raise RuntimeError("Estimated stop loss exceeds demo risk cap")
    req={"action":mt.TRADE_ACTION_DEAL,"symbol":cfg["symbol"],"volume":volume,"type":typ,"price":price,"sl":sl,"tp":tp,"deviation":10,
         "magic":int(cfg["magic"]),"comment":f"DEMO-{slot}","type_time":mt.ORDER_TIME_GTC,"type_filling":getattr(mt,"ORDER_FILLING_"+cfg["fill_mode"])}
    # Unique journal intent is committed before check or send, never blindly retry.
    link=None
    if plan:
        from dataclasses import asdict
        link={**asdict(plan),"cost_basis":"DEMO_SPREAD_ONLY" if (cfg.get("cost_model") or {}).get("demo_assumption") else "VERIFIED_COSTS",
              "size":{k:str(v) for k,v in asdict(size).items()},
              "tick_size":float(info.trade_tick_size),"entry_spread":float(tick.ask-tick.bid)}
    uid=intents.reserve(slot,key,intent_bar,cfg["symbol"],target,req,link=link)
    if not uid:return "SKIPPED_DUPLICATE"
    req["comment"]="D"+uid[:22]
    if not plan or not plan.scalp_variant:
        ledger["last_bar"]=intent_bar
        if cfg.get("_allow_saved_login"):intents.save_risk(slot,key,ledger)
        else:state.write(slot,"ledger",ledger)
    try:
        if plan:
            # Revalidate immediately before the broker check as well as before sending.
            a=require_demo(mt,cfg)
            q=mt.symbol_info_tick(cfg["symbol"])
            if q and normalize_tick:q=normalize_tick(q)
            spec=mt.symbol_info(cfg["symbol"])
            if q and (q.ask if target>0 else q.bid)!=plan.expected_entry and plan.scalp_variant:
                raise PreflightQuoteChanged()
            if (not q or not spec or not valid() or stop_requested() or
                not (state.read_strict(slot,"control",{}) or {}).get("enabled") or
                (q.ask if target>0 else q.bid)!=plan.expected_entry or
                int(time.time()*1000)>=plan.valid_until_msc or
                profile_binding(cfg,cfg["symbol"],plan.account_scope,spec)!=cfg["profile_binding"]):
                raise RuntimeError("Dynamic plan changed before check")
            guard(mt,cfg,q,spec,a,ledger,time.time())
            positions,orders=mt.positions_get(),mt.orders_get()
            if positions is None or orders is None or positions or orders:
                raise RuntimeError("Position state changed before check")
            current=broker_size(mt,plan,{**cfg,"volume":volume},spec,a,ledger)
            if current.reason!="READY" or current.volume!=size.volume:
                raise RuntimeError("Dynamic risk changed before check")
        check=mt.order_check(req)
        if check is None or check.retcode!=0:
            code=getattr(check,"retcode",None)
            reason=broker_retcode_name(mt,code)
            intents.transition(uid,"RESERVED","CHECK_REJECTED",{"retcode":code,"reason":reason})
            append_log(slot,{"time":utc(time.time()),"event":"REJECTED_CHECK","retcode":code,
                             "reason":reason,"intent":uid},key,cfg["symbol"])
            return reason
        a=require_demo(mt,cfg);latest=mt.symbol_info_tick(cfg["symbol"])
        if not latest:raise RuntimeError("No tick")
        if normalize_tick:latest=normalize_tick(latest)
        guard(mt,cfg,latest,info,a,ledger,time.time())
        if stop_requested() or not (state.read_strict(slot,"control",{}) or {}).get("enabled"):raise RuntimeError("Paused before send")
        positions=mt.positions_get();orders=mt.orders_get()
        if positions is None or orders is None or positions or orders:raise RuntimeError("Position state changed; reconcile")
        live_price=latest.ask if target>0 else latest.bid
        if plan:
            latest_info=mt.symbol_info(cfg["symbol"])
            if not latest_info or profile_binding(cfg,cfg["symbol"],plan.account_scope,latest_info)!=cfg["profile_binding"]:
                raise RuntimeError("Broker risk profile changed before send")
            guard(mt,cfg,latest,latest_info,a,ledger,time.time())
            if live_price!=plan.expected_entry and plan.scalp_variant:raise PreflightQuoteChanged()
            if not getattr(valid,"before_send",valid)() or int(time.time()*1000)>=plan.valid_until_msc or live_price!=plan.expected_entry:
                raise RuntimeError("Dynamic plan changed before send")
            refreshed=broker_size(mt,plan,{**cfg,"volume":volume},latest_info,a,ledger)
            if refreshed.reason!="READY" or refreshed.volume!=size.volume:
                raise RuntimeError("Dynamic risk changed before send")
            if plan.trading_style:
                from .position_sizing import style_cost_gate
                reason=style_cost_gate(mt,plan,cfg,latest_info,latest.bid,latest.ask,size.volume)
                if reason:raise RuntimeError(reason)
        elif abs(live_price-price)/info.point>10:raise RuntimeError("Quote moved since order_check")
        # Reread account immediately before request, then make only one demo send.
        require_demo(mt,cfg)
        if plan and not valid_execution(cfg):raise RuntimeError("Demo cost assumption changed")
        if plan and plan.scalp_variant:
            final_tick=mt.symbol_info_tick(cfg["symbol"])
            if final_tick and normalize_tick:final_tick=normalize_tick(final_tick)
            if not final_tick:raise RuntimeError("No tick")
            guard(mt,cfg,final_tick,info,a,ledger,time.time())
            if (final_tick.ask if target>0 else final_tick.bid)!=plan.expected_entry:
                raise PreflightQuoteChanged()
        if plan:
            require_demo(mt,cfg)
            if stop_requested() or not (state.read_strict(slot,"control",{}) or {}).get("enabled") or not valid():
                raise RuntimeError("Paused before send")
    except PreflightQuoteChanged:
        intents.transition(uid,"RESERVED","CANCELLED",{"reason":"QUOTE_CHANGED_BEFORE_SEND"})
        append_log(slot,{"time":utc(time.time()),"event":"PREFLIGHT_QUOTE_CHANGED","intent":uid},key,cfg["symbol"])
        return "PREFLIGHT_QUOTE_CHANGED"
    except Exception:
        intents.transition(uid,"RESERVED","CANCELLED")
        raise
    intents.transition(uid,"RESERVED","SENDING")
    if plan and plan.scalp_variant:
        ledger["last_bar"]=intent_bar
        if cfg.get("_allow_saved_login"):intents.save_risk(slot,key,ledger)
        else:state.write(slot,"ledger",ledger)
    begin=time.monotonic()
    try:result=mt.order_send(req)
    except Exception:
        intents.transition(uid,"SENDING","UNKNOWN",{"reason":"exception"})
        raise RuntimeError("Demo request outcome unknown; reconcile") from None
    elapsed=round((time.monotonic()-begin)*1000,1)
    accepted=result is not None and result.retcode==mt.TRADE_RETCODE_DONE and bool(getattr(result,"deal",0))
    ev={"time":utc(time.time()),"bar":intent_bar,"event":"DEMO_FILLED" if accepted else "DEMO_RESULT_RECONCILE","retcode":getattr(result,"retcode",None),"order":getattr(result,"order",None),"deal":getattr(result,"deal",None),"volume":volume,"requested_price":price,"fill_price":getattr(result,"price",None),"latency_ms":elapsed,"side":"BUY" if target==1 else "SELL","sl":sl,"tp":tp,"intent":uid}
    if not accepted:ev["reason"]=broker_retcode_name(mt,getattr(result,"retcode",None))
    intents.transition(uid,"SENDING","FILLED" if accepted else "UNKNOWN",ev)
    append_log(slot,ev,key,cfg["symbol"])
    if not accepted:raise RuntimeError("Demo request outcome uncertain; reconcile")
    return "FILLED"

def reconcile(mt,slot,cfg,intents):
    """Read-only evidence. Never unlock negative/ambiguous results or issue a retry."""
    account=require_demo(mt,cfg);key=intents.account_key(cfg["server"],cfg["login"])
    for row in intents.outstanding(slot,key):
        if row["slot"]!=slot:continue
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
    if cfg.get("_account_mode","DEMO")!="DEMO":raise RuntimeError("Demo worker requires a DEMO profile")
    from .quad_worker import run as run_quad
    return run_quad(slot,cfg,armed)

def main():
    if os.name!="nt" or os.getenv("STUDIO_RUNTIME_MODE")!="WINDOWS_MT5_DEMO":
        raise SystemExit("MT5 workers require native Windows demo runtime; use scripts/run-windows.ps1")
    ap=argparse.ArgumentParser();ap.add_argument("--slot",required=True,choices=IDS);ap.add_argument("--config",required=True);ap.add_argument("--arm-demo",action="store_true");ap.add_argument("--profile-store");ap.add_argument("--candidate-request")
    args=ap.parse_args();all_cfg=json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.arm_demo:raise SystemExit("Use Bot Control to Arm and Start an approved demo version")
    entries=[verify_config(all_cfg[k]) for k in IDS]
    if not args.profile_store and (state.ROOT/"accounts.json").exists():
        args.profile_store=str(state.ROOT)
    if args.profile_store:
        from .account_manager import AccountStore, terminal_path
        store=AccountStore(args.profile_store)
        cfg,pid=store.config(args.slot,all_cfg[args.slot],args.candidate_request)
        terminal_path(cfg["terminal_path"])
        if cfg.get("_account_mode","DEMO")!="DEMO":raise SystemExit("Demo worker requires a DEMO profile")
        cfg["_allow_saved_login"]=True
        cfg["_switch_request_id"]=args.candidate_request
        verify_config(cfg)
        if args.candidate_request and args.arm_demo:raise SystemExit("Switch must be read-only")
        with worker_lock(args.slot):
            run(args.slot,cfg,args.arm_demo)
        return
    paths=[Path(c["terminal_path"]).resolve() for c in entries]
    if any(p.name.lower()!="terminal64.exe" or not p.is_file() for p in paths):
        raise SystemExit("Four existing terminal64.exe installations required")
    if len({str(p.parent).casefold() for p in paths})!=4 or len({IntentLedger.account_key(c["server"],c["login"]) for c in entries})!=4:
        raise SystemExit("Four distinct terminal installations and demo identities required")
    try:
        with worker_lock(args.slot):
            run(args.slot,all_cfg[args.slot],args.arm_demo)
    except RuntimeError as e:raise SystemExit(str(e)) from None
if __name__=="__main__":main()
