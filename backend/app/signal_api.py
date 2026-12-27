"""Read-only signal and insight endpoints, fenced to the current account and stream."""
from fastapi import APIRouter, HTTPException, Query
from . import demo_state as state, quad_market as market
from .advanced import IDS
from .signal_insights import SignalStore

router=APIRouter()

PUBLIC_FIELDS=("slot","strategy","strategy_version","symbol","timeframe","analysis_id","bar_time",
               "signal","insight","market_bias","unavailable","stream_id","stream_epoch","generation","origin")
def public_record(row):
    return {k:row[k] for k in PUBLIC_FIELDS if k in row}

def scope(slot):
    if slot not in IDS:raise HTTPException(404,"Unknown slot")
    from .account_manager import AccountStore,profile_key
    from .main import managed_status
    view=managed_status(slot,include_private=True)
    store=AccountStore()
    if store.path.exists():
        d=store.read()
        if store.pending(slot):return None,view
        p=d["profiles"][d["assignments"][slot]]
        key=profile_key(p)
    else:key=view.get("_configured_key")
    return key,view

def execution(view,slot=None):
    if view.get("account_mode")=="REAL_READ_ONLY":
        return {"mode":"READ_ONLY","entry_allowed":False,"blocked_reason":"Market-data analysis only"}
    risk=view.get("risk") or {}
    reason=risk.get("blocked_reason")
    bot=market.read(slot,"bot",{}) if slot else None
    import time
    if (bot and bot.get("account_key")==view.get("_account_key") and
        all(bot.get(k)==view.get(k) for k in ("stream_id","stream_epoch","generation")) and
        0<=int(time.time()*1000)-bot.get("updated_at_msc",0)<=10000):
        reason=(bot.get("execution") or {}).get("reason")
        mode=("POSITION_OPEN" if view.get("positions_data") else
              "ELIGIBLE" if (bot.get("execution") or {}).get("entry_allowed") else
              "GUARD_BLOCKED" if bot.get("running") else
              "PAUSED" if bot.get("armed") else "READ_ONLY")
        return {"mode":mode,"entry_allowed":mode=="ELIGIBLE","blocked_reason":reason,
                "control_state":bot.get("control_state"),"entry_state":bot.get("entry_state"),
                "active_blockers":bot.get("active_blockers",[])}
    if view.get("positions") or view.get("positions_data"):
        mode="POSITION_OPEN"
    elif view.get("orders_data"):
        mode="GUARD_BLOCKED"
        reason=reason or "Pending order exists"
    elif not view.get("armed"):mode="READ_ONLY"
    elif not view.get("trade_ready"):mode="GUARD_BLOCKED"
    elif not view.get("requested"):mode="PAUSED"
    else:mode="ELIGIBLE"
    if not view.get("connected"):reason=reason or "Verified worker unavailable"
    return {"mode":mode,"entry_allowed":bool(mode=="ELIGIBLE" and view.get("trade_ready")),
            "blocked_reason":reason}

def current(slot,view=None,key=None):
    if view is None:key,view=scope(slot)
    if not key:return None
    raw=market.read(slot,"insight",{}) or {}
    if (raw.get("account_key")!=key or raw.get("stream_id")!=view.get("stream_id")
        or raw.get("stream_epoch")!=view.get("stream_epoch") or raw.get("generation")!=view.get("generation")
        or raw.get("symbol")!=view.get("symbol") or raw.get("timeframe")!=view.get("timeframe")):
        return None
    if raw.get("bar_time") and view.get("connected") and raw["bar_time"]!=view.get("last_bar"):
        return None
    from .main import selection_stable
    if not selection_stable(slot,view.get("generation")):return None
    out=public_record(raw)
    fresh=bool(view.get("connected") and view.get("tick_fresh") and view.get("market_state")=="LIVE")
    out["freshness"]="LIVE" if fresh else "LAST_KNOWN"
    out["execution"]=execution(view,slot)
    if not fresh:
        out["signal"]={**out["signal"]}
        if out["signal"]["lifecycle"]=="NEW":out["signal"]["lifecycle"]="ACTIVE"
        out["execution"]["entry_allowed"]=False
        if out["execution"]["mode"]=="ELIGIBLE":out["execution"]["mode"]="GUARD_BLOCKED"
        out["execution"]["blocked_reason"]=out["execution"]["blocked_reason"] or "Feed is not live"
    return out

@router.get("/api/demo/{slot}/signal")
def signal(slot:str):
    return current(slot)

@router.get("/api/demo/{slot}/insight")
def insight(slot:str):
    return current(slot)

def signal_path(slot):
    from .account_manager import AccountStore, account_mode, AccountMode
    store=AccountStore()
    if store.path.exists():
        p,_=store.profile_for(slot)
        if account_mode(p)==AccountMode.REAL_READ_ONLY:return state.ROOT/"signals-real.sqlite"
    return state.ROOT/"signals.sqlite"

def history_scope(slot,symbol,tf):
    key,view=scope(slot)
    symbol=symbol or view.get("symbol");tf=tf or view.get("timeframe")
    if tf and tf not in market.TIMEFRAMES:raise HTTPException(422,"Unsupported timeframe")
    return key,symbol,tf

@router.get("/api/demo/{slot}/signals")
def signals(slot:str,limit:int=Query(50,ge=1,le=200),cursor:int=Query(0,ge=0),
            symbol:str=Query("",max_length=128),timeframe:str=Query("",max_length=8)):
    key,sym,tf=history_scope(slot,symbol,timeframe)
    path=signal_path(slot)
    if not key or not sym or not tf or not path.exists():return {"rows":[],"next_cursor":None}
    page=SignalStore(path).page(key,slot,sym,tf,limit,cursor)
    return {**page,"rows":[public_record(r) for r in page["rows"]]}

@router.get("/api/demo/{slot}/signals/{sid}")
def signal_record(slot:str,sid:str,symbol:str=Query("",max_length=128),timeframe:str=Query("",max_length=8)):
    key,sym,tf=history_scope(slot,symbol,timeframe)
    path=signal_path(slot)
    row=SignalStore(path).get(key,slot,sym,tf,sid) if key and sym and tf and path.exists() else None
    if not row:raise HTTPException(404,"Signal not found in this scope")
    return public_record(row)
