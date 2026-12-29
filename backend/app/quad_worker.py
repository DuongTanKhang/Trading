"""One verified MT5 session per slot. All SDK calls run on its worker thread."""
import math
import os
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from . import demo_state as state, quad_market as market
from .quad_diagnostics import Diagnostics, REASONS, StageError, sdk
from .time_basis_verification import TimeMappedTick, mapped_rates, resolve_entry_time, bot_market_state
from .process_lock import terminal_process_running

class SavedLoginRequired(RuntimeError):
    pass

def fields(obj, names):
    out = {}
    for name in names.split():
        v = getattr(obj, name, None)
        out[name] = v if isinstance(v, (str, bool, int)) or v is None else market.finite(v)
    return out

def rows_or_none(rows, names):
    if rows is None:return None
    result = []
    sides = {0:"BUY",1:"SELL",2:"BUY LIMIT",3:"SELL LIMIT",4:"BUY STOP",5:"SELL STOP",
             6:"BUY STOP LIMIT",7:"SELL STOP LIMIT"}
    for item in rows:
        row = fields(item, names)
        row["side"] = sides.get(row.get("type"), "OTHER")
        stamp = row.get("time_msc") or row.get("time_setup_msc")
        if not stamp:
            seconds = row.get("time") or row.get("time_setup")
            stamp = seconds*1000 if seconds else None
        row["time_utc"] = datetime.fromtimestamp(stamp/1000, timezone.utc).isoformat() if stamp else None
        result.append(row)
    return result

def history(mt):
    end = datetime.now(timezone.utc)
    rows = sdk(mt, "HISTORY_READ", mt.history_deals_get, end-timedelta(days=30), end)
    result = []
    for item in rows:
        row = fields(item, "ticket order time time_msc type entry magic position_id reason volume price commission swap profit fee symbol comment")
        stamp = row.get("time_msc") or (row["time"]*1000 if row.get("time") else None)
        row["time_utc"] = datetime.fromtimestamp(stamp/1000, timezone.utc).isoformat() if stamp else None
        result.append(row)
    return result

def tick_data(tick, now):
    if tick is None:return None
    return {"bid": market.finite(getattr(tick, "bid", None)),
            "ask": market.finite(getattr(tick, "ask", None)),
            "last": market.finite(getattr(tick, "last", None)),
            "source_time_msc": int(getattr(tick, "time_msc", 0)) or None,
            "received_at_msc": int(now*1000)}

def verify_session(mt, base, w):
    terminal = sdk(mt, "VERIFY_PORTABLE", mt.terminal_info)
    try:w.verify_portable(mt, base, terminal)
    except RuntimeError:raise StageError("VERIFY_PORTABLE") from None
    if not getattr(terminal, "connected", False):
        raise StageError("VERIFY_DEMO_ACCOUNT", reason="MT5 broker connection unavailable")
    account = sdk(mt, "VERIFY_DEMO_ACCOUNT", mt.account_info)
    try:w.require_demo(mt, base, account)
    except RuntimeError:raise StageError("VERIFY_DEMO_ACCOUNT",reason="Account identity mismatch or non-demo account") from None
    return account

def connect_saved_demo(mt,base,w):
    # Check the portable folder before any login attempt.
    try:w.verify_portable(mt,base)
    except RuntimeError:raise StageError("VERIFY_PORTABLE") from None
    current=mt.account_info()
    if current is None:raise SavedLoginRequired()
    if current and current.trade_mode==getattr(mt,"ACCOUNT_TRADE_MODE_REAL",2):
        raise StageError("VERIFY_DEMO_ACCOUNT",reason="Real session present; log in to the intended demo account in MT5")
    if current and int(current.login)==int(base["login"]) and current.server==base["server"]:
        if current.trade_mode!=mt.ACCOUNT_TRADE_MODE_DEMO:
            raise StageError("VERIFY_DEMO_ACCOUNT",reason="Account identity mismatch or non-demo account")
    else:
        if os.getenv("STUDIO_NO_AUTO_LOGIN") == "1":
            raise SavedLoginRequired()
        if not mt.login(int(base["login"]),server=base["server"],timeout=10000):
            raise SavedLoginRequired()
    return verify_session(mt,base,w)

def validate_switch_account(mt,base,w,intents,slot,key,ledger):
    try:
        verify_session(mt,base,w)
        positions=mt.positions_get()
        orders=mt.orders_get()
        return (positions is not None and orders is not None and not positions and not orders
                and not intents.outstanding(slot,key) and not ledger.get("blocked"))
    except Exception:
        return False

def run(slot, base, armed):
    import MetaTrader5 as mt
    from . import demo_worker as w
    from .demo_ledger import IntentLedger
    from .strategies import validate_params

    state.command(slot, False)
    intents = IntentLedger()
    account_key = intents.account_key(base["server"], base["login"])
    if base.get("_allow_saved_login"):
        ledger = intents.risk(slot,account_key,base)
        base = {**base, **ledger.get("limits",{})}
    else:
        ledger = state.read_strict(slot, "ledger", {}) or {}
        identity = f"{base['server']}:{base['login']}"
        if ledger.get("identity") not in (None, identity):raise RuntimeError("Ledger account mismatch")
        ledger["identity"] = identity
    diag = Diagnostics(slot)
    from .reaction_adapter import AsyncReactionAdapter
    from .strategy_zones import ReactionScope
    from .autonomous_bot import BotRuntime
    reactions = AsyncReactionAdapter()
    bot = BotRuntime()
    from .time_basis_verification import TimeVerifier, entry_time_check
    time_verifier = TimeVerifier()
    time_check = {}
    from .instrument_profile import ProfileMonitor, resolved_risk
    profile_monitor=ProfileMonitor()
    research_profile=None
    research_at=0
    telemetry_at=0
    research_request=None
    calendar_published_at=0
    calendar_identity=None
    last_deals=[]
    history_verified_at=0
    def write_market(kind, data):
        try:market.write(slot, kind, data)
        except OSError as exc:raise StageError("STATE_WRITE", kind=type(exc).__name__) from None

    def write_state(kind, data):
        try:state.write(slot, kind, data)
        except OSError as exc:raise StageError("STATE_WRITE", kind=type(exc).__name__) from None

    initialized = False
    epoch, stream = market.new_session(slot)
    selected = chart = forming_time = last_market = None
    chart_offset = 0
    bars, signals, events = [], [], []
    catalog_at = account_at = history_at = status_at = history_retry = history_next = 0
    refresh_id = None
    account_data, symbols = {}, {}
    sequence = failures = 0
    market_state, strategy_state = "WAITING_FOR_TICK", "READ_ONLY"
    dynamic=True
    market_error = strategy_error = catalog_error = strategy_issue = None
    catalog_state = "loading"
    pending_signal = None
    reconnect_seen = (market.read(slot, "reconnect", {}) or {}).get("id")
    try:poll = max(.2, min(1., float(os.getenv("STUDIO_MARKET_POLL_SEC", ".25"))))
    except ValueError:poll = .25

    def publish_status(connection, account=None, reason=None, diagnostic=None):
        nonlocal status_at
        connected = connection == "CONNECTED_DEMO"
        ctl = state.read_strict(slot, "control", {}) or {}
        requested = bool(ctl.get("enabled")) if connected else False
        try:running = True if connected else terminal_process_running(base["terminal_path"])
        except (OSError, ValueError):running = None
        snap = {"heartbeat":time.time(), "storage_id":state.storage_id(), "runtime_mode":"WINDOWS_MT5_DEMO",
                "source":"mt5_demo", "worker_parent_pid":os.getppid(), "connected":connected, "demo_verified":connected,
                "switch_request_id":base.get("_switch_request_id"), "connection_state":connection, "terminal_process":"RUNNING" if running is True else "STOPPED" if running is False else "UNKNOWN",
                "market_state":market_state if connected else "WAITING_FOR_TICK",
                "strategy_state":strategy_state if connected else "READ_ONLY",
                "state":("RUNNING" if requested else "PAUSED" if armed else "READ_ONLY") if connected else "OFFLINE" if connection=="DISCONNECTED" else "BLOCKED",
                "armed":bot.armed if dynamic else armed, "stream_id":stream, "stream_epoch":epoch, "configured_key":account_key,
                "catalog_state":catalog_state if connected else "connection_required", "reason":reason,
                "diagnostic":diagnostic, "trade_ready":False,
                "generation":status_extra.get("generation",0), "symbol":status_extra.get("symbol"),
                "timeframe":status_extra.get("timeframe")}
        if connected:
            snap.update(account_key=account_key, login_key=intents.account_key("", base["login"]),
                        account_alias=f"Demo {w.IDS.index(slot)+1:02}", **account_data)
            snap.update(status_extra)
        write_state("status", snap)
        status_at = time.time()

    status_extra = {}
    try:
        while not w.stop_requested():
            now = time.time()
            token = (market.read(slot, "reconnect", {}) or {}).get("id")
            if token != reconnect_seen:
                reconnect_seen = token
                bot.interrupt(slot)
                reactions.disconnect(int(time.time()*1000))
                state.command(slot, False)
                publish_status("RECONNECTING", reason="Reconnect requested")
                if initialized:mt.shutdown()
                initialized = False
                selected = chart = forming_time = last_market = None
                pending_signal = None
            try:
                if not initialized:
                    sdk(mt, "MT5_INITIALIZE", mt.initialize, path=base["terminal_path"], timeout=10000, portable=True)
                    initialized = True
                    account = connect_saved_demo(mt,base,w) if base.get("_allow_saved_login") else verify_session(mt,base,w)
                    epoch, stream = market.new_session(slot)
                    sequence = 0
                    selected = chart = forming_time = last_market = None
                    bars, signals, events = [], [], []
                    catalog_at = account_at = history_at = history_retry = history_next = status_at = 0
                    refresh_id = None
                    account_data, status_extra, symbols = {}, {}, {}
                    catalog_state, catalog_error = "loading", None
                    market_error = strategy_error = strategy_issue = pending_signal = None
                    market_state, strategy_state = "WAITING_FOR_TICK", "READ_ONLY"
                    publish_status("CONNECTED_DEMO", account)
                    try:
                        if not base.get("_switch_request_id") and w.reconcile(mt, slot, base, intents):state.command(slot, False)
                    except Exception as exc:
                        state.command(slot, False)
                        strategy_error = diag.record(exc)
                account = verify_session(mt, base, w)
                failures = 0
            except Exception as exc:
                detail = diag.record(exc)
                bot.interrupt(slot)
                reactions.disconnect(int(time.time()*1000))
                state.command(slot, False)
                if initialized:mt.shutdown()
                initialized = False
                selected = chart = forming_time = last_market = pending_signal = None
                reason = exc.reason if isinstance(exc, StageError) else "MT5 session verification failed"
                connection = ("AUTH_REQUIRED" if isinstance(exc,SavedLoginRequired) else "PORTABLE_MISMATCH" if isinstance(exc, StageError) and exc.stage=="VERIFY_PORTABLE"
                    else "ACCOUNT_MISMATCH" if isinstance(exc, StageError) and exc.stage=="VERIFY_DEMO_ACCOUNT"
                    and "mismatch" in exc.reason else "AUTH_REQUIRED" if isinstance(exc, StageError)
                    and exc.stage=="VERIFY_DEMO_ACCOUNT" and exc.code is not None else "DISCONNECTED")
                publish_status(connection, reason=reason, diagnostic=detail)
                failures += 1
                time.sleep((2, 5, 10, 30)[min(failures-1, 3)])
                continue

            # The live worker alone can attest that its exact account is flat.
            from .account_manager import AccountStore, atomic
            store=AccountStore()
            if base.get("_allow_saved_login"):
                switch=store.pending(slot)
                if switch and switch["phase"]=="VALIDATING_OLD_ACCOUNT":
                    ack_path=state.ROOT/(slot+".switch-validation.json")
                    state.command(slot,False)
                    ok=validate_switch_account(mt,base,w,intents,slot,account_key,ledger)
                    atomic(ack_path,{"request_id":switch["request_id"],"generation":switch["generation"],
                                     "ok":ok,"time":time.time()})
            refresh = (market.read(slot, "catalog-refresh", {}) or {}).get("id")
            if not catalog_at or now-catalog_at >= 600 or refresh != refresh_id:
                try:
                    raw_symbols = sdk(mt, "CATALOG_LOAD", mt.symbols_get)
                    catalog = market.catalog(mt, raw_symbols)
                    if not catalog:raise StageError("CATALOG_LOAD")
                    symbols = {s["symbol"]:s for s in catalog}
                    write_market("catalog", {"account_key":account_key, "stream_id":stream,
                        "stream_epoch":epoch, "updated_at":now, "refresh_id":refresh, "symbols":catalog})
                    catalog_at, refresh_id, catalog_state, catalog_error = now, refresh, "ready", None
                    publish_status("CONNECTED_DEMO", account)
                except Exception as exc:
                    catalog_error = diag.record(exc)
                    catalog_state = "error" if not symbols else "ready"
                    # Retry without cycling the terminal.
                    catalog_at, refresh_id = now-590, refresh
            if not symbols:
                if now-status_at >= 2:
                    publish_status("CONNECTED_DEMO", account, "Broker catalog unavailable", catalog_error)
                time.sleep(poll)
                continue

            if selected is None:
                saved = market.read_strict(slot, "active", {}) or {}
                if saved.get("account_key")==account_key and saved.get("symbol") in symbols and saved.get("timeframe") in market.TIMEFRAMES:
                    selected = (saved["symbol"], saved["timeframe"], saved["generation"])
                else:selected = (base["symbol"], base["timeframe"], 0)
            req = market.read(slot, "selection", {}) or {}
            ack = market.read(slot, "selection-ack", {}) or {}
            if req and req.get("account_key")==account_key and (ack.get("generation"), ack.get("request_id")) != (req.get("generation"), req.get("request_id")):
                try:
                    # A pending request may survive a reconnect. Revalidate it against
                    # this session's account, catalog and positions before acknowledging.
                    sym, tf = req.get("symbol"), req.get("timeframe")
                    if req.get("account_key") != account_key or req.get("generation", 0)<=selected[2] or sym not in symbols or tf not in market.TIMEFRAMES:
                        raise RuntimeError("Invalid or stale selection")
                    from .bot_store import BotStore
                    display_only=(req.get("display_only") is True and sym==selected[0] and
                        BotStore().config(account_key,slot,sym)["policy"]=="DYNAMIC_RISK_V1")
                    if not display_only:
                        state.command(slot, False)
                        positions = sdk(mt, "POSITIONS_READ", mt.positions_get)
                        orders = sdk(mt, "POSITIONS_READ", mt.orders_get)
                        if positions is None or orders is None or positions or orders or intents.outstanding(slot, account_key) or ledger.get("blocked"):
                            raise RuntimeError("Positions, orders or reconciliation prevent switching")
                    sdk(mt, "SYMBOL_SELECT", mt.symbol_select, sym, True)
                    sdk(mt, "SYMBOL_INFO", mt.symbol_info, sym)
                    if market.acknowledge(slot, req, "applied", account_key=account_key):
                        selected = (sym, tf, req["generation"])
                        chart = forming_time = last_market = pending_signal = None
                        bars, signals, events = [], [], []
                        strategy_issue = None
                        account_at = history_retry = history_next = status_at = 0
                except Exception as exc:
                    diag.record(exc)
                    reason = str(exc) if type(exc) is RuntimeError else (exc.reason if isinstance(exc, StageError) else "Selection unavailable")
                    market.acknowledge(slot, req, "rejected", reason, account_key)

            symbol, tf, generation = selected
            info = tick = raw_tick = td = forming = None
            offset = 0
            bot_time={"status":"UNAVAILABLE","reason":"M1_TIME_EVIDENCE_UNAVAILABLE"}
            market_error = None
            strategy_error = strategy_issue
            market_state = "WAITING_FOR_TICK"
            time_check={"status":"UNAVAILABLE","reason":"DISPLAY_TIME_EVIDENCE_UNAVAILABLE"}
            new_closed = False
            try:
                if symbol not in symbols:raise StageError("SYMBOL_INFO")
                sdk(mt, "SYMBOL_SELECT", mt.symbol_select, symbol, True)
                info = sdk(mt, "SYMBOL_INFO", mt.symbol_info, symbol)
                try:
                    raw_tick = sdk(mt, "TICK_LOAD", mt.symbol_info_tick, symbol)
                except StageError as exc:market_error = diag.record(exc)
                terminal=mt.terminal_info()
                bot_time=resolve_entry_time(time_verifier,
                    lambda:mt.copy_rates_from_pos(symbol,mt.TIMEFRAME_M1,0,2),
                    account_key=account_key,login=base["login"],server=base["server"],
                    terminal_path=base["terminal_path"],data_path=getattr(terminal,"data_path",""),
                    build=getattr(terminal,"build",None),symbol=symbol,
                    tick_ms=int(getattr(raw_tick,"time_msc",0)) or None,max_age_ms=base["max_tick_age_sec"]*1000)
                offset=bot_time.get("time_offset_ms") or 0
                if chart is not None and chart_offset!=offset:
                    chart=forming_time=pending_signal=None
                    history_next=history_retry=0
                chart_offset=offset
                tick=TimeMappedTick(raw_tick,offset) if raw_tick else None
                td=tick_data(tick,time.time())
                if td:td["raw_source_time_msc"]=int(getattr(raw_tick,"time_msc",0)) or None
                tf_id = getattr(mt, "TIMEFRAME_"+tf)
                try:
                    raw_forming = sdk(mt, "FORMING_BAR_LOAD", mt.copy_rates_from_pos, symbol, tf_id, 0, 1)
                    forming_rows, bad_forming = market.available_rates(mapped_rates(raw_forming,offset))
                    forming = forming_rows[0] if forming_rows and not bad_forming else None
                    if not forming:raise StageError("FORMING_BAR_LOAD")
                except StageError as exc:market_error = diag.record(exc)
                current_open = forming["time"] if forming else None
                needs_history = chart is None or current_open != forming_time or now >= history_retry > 0
                if needs_history and now >= history_next:
                    raw = mapped_rates(sdk(mt, "CLOSED_BAR_LOAD", mt.copy_rates_from_pos, symbol, tf_id, 1, 300),offset)
                    closed, rejected = market.available_rates(raw)
                    if forming and closed and closed[-1]["time"] >= forming["time"]:
                        closed, rejected = [], rejected+1
                    old_forming = forming_time
                    forming_time = current_open
                    new_closed = current_open is not None and old_forming is not None and bool(closed) and closed[-1]["time"] == old_forming
                    bars, signals, events = [], [], []
                    strategy_error = None
                    if rejected:
                        strategy_error = {"stage":"STRATEGY_ANALYSIS", "reason":"Invalid OHLC or bar order", "rejected":rejected}
                    elif len(closed)<60:
                        strategy_error = {"stage":"STRATEGY_ANALYSIS", "reason":"Fewer than 60 closed bars"}
                    else:
                        try:
                            bars = w.bars_from_rates(raw, info)
                            params = validate_params(slot, base.get("params", {}))
                            analysis = w.analyze_with_insight(bars, slot, params)
                            signals, events = analysis.states, analysis.events
                            reactions.safe_closed(ReactionScope(slot, account_key, symbol, tf, stream, epoch, generation),
                                params, market.finite(info.point), bars, analysis, forming_time, new_closed)
                            from .signal_insights import build, SignalStore
                            insight, records = build(analysis,bars,slot=slot,account_key=account_key,
                                symbol=symbol,timeframe=tf,params=params,seconds=market.TIMEFRAMES[tf],
                                forming_time=w.utc(forming_time/1000) if forming_time else None,new_bar=new_closed)
                            if insight:
                                try:
                                    write_market("insight",{**insight,"account_key":account_key,"stream_id":stream,
                                        "stream_epoch":epoch,"generation":generation})
                                    SignalStore(state.ROOT/"signals.sqlite").save(account_key,slot,symbol,tf,records)
                                except Exception as exc:
                                    diag.record(exc)  # Observation storage must not alter strategy targets.
                        except Exception as exc:
                            safe_reasons = ("Invalid closed-bar OHLC", "Invalid closed-bar volume",
                                            "Historical spread exceeds strategy validation limits")
                            reason = str(exc) if type(exc) is RuntimeError and str(exc) in safe_reasons else "Strategy analysis unavailable"
                            strategy_error = {**diag.record(StageError("STRATEGY_ANALYSIS", kind=type(exc).__name__)),
                                              "reason":reason}
                            bars, signals, events = [], [], []
                    if strategy_error:
                        from .signal_insights import unavailable
                        write_market("insight",{**unavailable(slot,symbol,tf,strategy_error.get("reason","Analysis unavailable")),
                            "account_key":account_key,"stream_id":stream,"stream_epoch":epoch,"generation":generation})
                    strategy_issue = strategy_error
                    chart = {"slot":slot, "symbol":symbol, "timeframe":tf, "generation":generation,
                        "stream_id":stream, "stream_epoch":epoch, "chart_revision":forming_time or (closed[-1]["time"] if closed else 0),
                        "closed_bars":closed, "events":[asdict(e) for e in events[-30:]]}
                    write_market("chart", chart)
                    history_retry = now+10 if strategy_error or not forming else 0
                    history_next = now+2
                    if new_closed and not strategy_error and len(signals)>1 and signals[-1]!=signals[-2] and signals[-1]:
                        pending_signal = (forming_time, bars, signals[-1])
                observed_now=time.time()
                age = observed_now-td["source_time_msc"]/1000 if td and td["source_time_msc"] else None
                sane = bool(age is not None and age>=0 and forming and forming["time"]<=td["source_time_msc"])
                terminal = mt.terminal_info()
                previous = (chart["closed_bars"][-1]["time"] if chart and chart["closed_bars"] else None)
                time_check = time_verifier.check(account_key=account_key,login=base["login"],server=base["server"],
                    terminal_path=base["terminal_path"],data_path=getattr(terminal,"data_path",""),
                    build=getattr(terminal,"build",None),symbol=symbol,timeframe=tf,now_ms=int(observed_now*1000),
                    tick_ms=int(getattr(raw_tick,"time_msc",0)) or None,
                    forming_ms=forming["time"]+offset if forming else None,
                    previous_ms=previous+offset if previous is not None else None,
                    interval=market.TIMEFRAMES.get(tf),max_age_ms=base["max_tick_age_sec"]*1000)
                basis_verified = time_check["status"]=="VERIFIED" and sane
                fresh = bool(sane and age<=base["max_tick_age_sec"] and td["bid"] and td["ask"] and 0<td["bid"]<=td["ask"])
                market_state = ("WAITING_FOR_TICK" if not td or td["source_time_msc"] is None
                    else "HISTORY_UNAVAILABLE" if not forming else "TIME_BASIS_UNVERIFIED" if not sane else "STALE" if not fresh
                    else "LIVE" if basis_verified else "TIME_BASIS_UNVERIFIED")
                close = market.close_time(tf, forming, chart["closed_bars"] if chart else []) if fresh and basis_verified else None
                payload = {"slot":slot, "symbol":symbol, "timeframe":tf, "generation":generation,
                    "stream_id":stream, "stream_epoch":epoch, "chart_revision":chart["chart_revision"] if chart else None,
                    "digits":int(info.digits), "point":market.finite(info.point),
                    "price_basis":{0:"bid",1:"last"}.get(getattr(info,"chart_mode",None),"unknown"),
                    "max_tick_age_sec":base["max_tick_age_sec"], "forming_bar":forming, "tick":td,
                    "market_state":market_state, "bar_open_time_msc":forming["time"] if forming else None,
                    "expected_bar_close_time_msc":close, "time_basis":"verified" if basis_verified else None,
                    "time_verification":time_check,"account_verified":True,"terminal_verified":True,
                    "quote_available":bool(td and td.get("bid") and td.get("ask")),"tick_fresh":fresh}
                comparable = {**payload, "tick":{k:v for k,v in td.items() if k!="received_at_msc"} if td else None}
                reactions.safe_update({**payload, "basis_verified":basis_verified, "sequence":sequence+1,
                    "worker_published_at_ms":int(time.time()*1000)})
                if comparable != last_market or now-last_market_at>=2:
                    sequence += 1
                    write_market("market", {**payload, "sequence":sequence,
                        "worker_published_at_ms":int(time.time()*1000),
                        "new_tick":bool(last_market and comparable["tick"]!=last_market.get("tick"))})
                    last_market, last_market_at = comparable, now
            except Exception as exc:
                market_error = diag.record(exc)
                reactions.safe_update({"market_state":"WAITING_FOR_TICK", "worker_published_at_ms":int(time.time()*1000),
                    "slot":slot,"symbol":symbol,"timeframe":tf,"generation":generation,"stream_id":stream,"stream_epoch":epoch})
                if isinstance(exc, StageError) and exc.stage=="CLOSED_BAR_LOAD":history_next=now+10
                market_state = "HISTORY_UNAVAILABLE" if exc and isinstance(exc, StageError) and exc.stage in ("FORMING_BAR_LOAD","CLOSED_BAR_LOAD") else "WAITING_FOR_TICK"
                pending_signal = None
            bot_live=bool(bot_time["status"]=="VERIFIED" and td and td["bid"] and td["ask"] and 0<td["bid"]<=td["ask"])
            if last_market is None:last_market_at = 0

            if now-account_at>=2 or pending_signal:
                try:
                    account = verify_session(mt, base, w)
                    positions = sdk(mt, "POSITIONS_READ", mt.positions_get)
                    orders = sdk(mt, "POSITIONS_READ", mt.orders_get)
                    account_data = {"account_details":fields(account, "balance equity profit margin margin_free margin_level leverage currency"),
                        "positions_data":rows_or_none(positions, "ticket identifier comment symbol type volume price_open price_current sl tp profit swap time time_msc magic"),
                        "orders_data":rows_or_none(orders, "ticket symbol type volume_initial volume_current price_open price_current sl tp time_setup time_setup_msc magic")}
                    day = datetime.now(timezone.utc).date().isoformat()
                    changed = False
                    if ledger.get("day") != day:
                        ledger.update(day=day, day_start_equity=float(account.equity)); changed = True
                    if float(account.equity)>float(ledger.get("peak",0)):
                        ledger["peak"]=float(account.equity); changed = True
                    if changed:
                        if base.get("_allow_saved_login"):intents.save_risk(slot,account_key,ledger)
                        else:write_state("ledger", ledger)
                    if (market_state=="LIVE" or bot_live) and td and td.get("bid") and td.get("ask"):
                        try:
                            from .broker_journal import observe
                            from .bot_store import BotStore
                            observe(BotStore(),intents,scope=account_key,slot=slot,symbol=symbol,magic=base["magic"],
                                positions=account_data.get("positions_data"),bid=td["bid"],ask=td["ask"],
                                at=int(now*1000),writer=bot.writer)
                        except Exception as exc:diag.record(exc)
                    account_at = now
                except Exception as exc:
                    diag.record(exc)
                    account_data = {}
                    status_extra = {}
                    pending_signal = None
                    state.command(slot, False)
            if now-history_at>=30:
                try:
                    rows = history(mt)
                    last_deals=rows
                    history_verified_at=int(time.time()*1000)
                    if base.get("_allow_saved_login"):intents.snapshot(account_key,rows)
                    try:
                            from .broker_journal import reconcile
                            from .bot_store import BotStore
                            saved=intents.history(account_key) if base.get("_allow_saved_login") else None
                            reconcile(BotStore(),intents,scope=account_key,slot=slot,symbol=symbol,
                                magic=base["magic"],deals=saved["rows"] if saved else rows,
                                positions=account_data.get("positions_data"),mt=mt,writer=bot.writer)
                    except Exception as exc:diag.record(exc)
                    write_market("history", {"account_key":account_key, "stream_id":stream,
                        "stream_epoch":epoch, "strategy_magic":base["magic"], "rows":rows})
                    history_at = now
                except Exception as exc:
                    history_verified_at=0
                    diag.record(exc)
                    write_market("history", {"account_key":account_key, "stream_id":stream,
                        "stream_epoch":epoch, "strategy_magic":base["magic"], "rows":None})
                    history_at = now-25

            # Discovery never requires an existing binding or submits an order.
            check=(market.read(slot,"research-check",{}) or {}).get("id")
            research_updated=False
            if info and (now-research_at>=30 or check!=research_request or not research_profile or
                         research_profile.get("symbol")!=symbol):
                try:
                    if check!=research_request:profile_monitor.cache.clear()
                    fills=[]
                    for item in intents.rows(slot,1000,account_key):
                        result=item.get("result") or {}
                        if item.get("symbol")==symbol and result.get("event")=="DEMO_FILLED":
                            fills.append({**result,"time_msc":int(item["created"]*1000)})
                    research_profile=profile_monitor.update(account_key=account_key,slot=slot,symbol=symbol,
                        server=base["server"],info=info,currency=getattr(account,"currency",None),base=base,
                        deals=last_deals,fills=fills,now_msc=int(now*1000),allow_demo_assumption=True)
                    research_profile["spread_observations"]=profile_monitor.observe_spread(
                        (account_key,slot,symbol),tick,getattr(info,"point",None),int(now*1000))
                    research_updated=True
                    research_at=now;research_request=check
                except Exception as exc:
                    research_profile=None;diag.record(exc)
            from .broker_calendar.native import publish_template
            calendar_key=(account_key,symbol,stream,epoch,generation,(research_profile or {}).get("fingerprint"))
            if calendar_key!=calendar_identity or now-calendar_published_at>=2:
                try:
                    publish_template(slot,account=account_key,server=base["server"],symbol=symbol,
                        stream=stream,epoch=epoch,generation=generation,fingerprint=calendar_key[-1],
                        data_path=getattr(terminal,"data_path",""),login=base["login"],
                        build=getattr(terminal,"build",None),time_proof=bot_time,now=int(now*1000))
                except (OSError,ValueError,TypeError) as exc:diag.record(exc)
                calendar_identity=calendar_key;calendar_published_at=now
            cfg = market.risk_config(base, symbol)
            from .bot_store import BotStore
            try:dynamic=BotStore().config(account_key,slot,symbol)["policy"]=="DYNAMIC_RISK_V1"
            except Exception:
                dynamic=True
                cfg=None  # A failed policy read must never fall back to legacy execution.
            dynamic_cfg=resolved_risk(base,research_profile)
            from .instrument_profile import session_telemetry
            telemetry=session_telemetry(profile_monitor,bot,(account_key,slot,symbol),tick,info,
                int(time.time()*1000),profile=research_profile,stream=stream,epoch=epoch,
                generation=generation,clock=bot_time,verified=bot_live)
            distribution=telemetry["qualified"]
            if dynamic_cfg:dynamic_cfg["spread_observations"]=distribution
            if dynamic_cfg and telemetry.get("grade")=="NATIVE_OBSERVED_DISTRIBUTION" and distribution:
                dynamic_cfg["_native_spread_evidence"]=distribution.get("evidence_id")
            if research_profile and (research_updated or now-telemetry_at>=2):
                market.write(slot,"research-profile",{**research_profile,"spread_distribution":distribution,
                    "spread_telemetry":telemetry,
                    "account_key":account_key,"symbol":symbol,"stream_id":stream,"stream_epoch":epoch,
                    "updated_at_msc":int(now*1000),"request_id":check})
                telemetry_at=now
            if dynamic:cfg=dynamic_cfg
            if cfg and not dynamic:
                try:w.verify_config({**cfg, "timeframe":tf})
                except ValueError:cfg = None
            outstanding = bool(intents.outstanding(slot, account_key)) or bool(ledger.get("blocked"))
            ctl = state.read_strict(slot, "control", {}) or {}
            requested = bool(ctl.get("enabled"))
            ready, instrument, risk_reason = False, None, None
            has_position = bool(account_data.get("positions_data") or account_data.get("orders_data"))
            if outstanding:risk_reason = "Reconciliation required"
            elif not cfg:risk_reason = "No verified risk profile for this symbol"
            elif (not bot_live if dynamic else market_state!="LIVE"):risk_reason = "Market feed or broker time basis unverified"
            elif not dynamic and (not bars or strategy_error or market_error):risk_reason = "Closed-bar strategy input unavailable"
            elif not info or not tick or not account_data:risk_reason = "Account or quote unavailable"
            elif not dynamic and market.close_time(tf, forming, chart["closed_bars"] if chart else []) is None:risk_reason = "Bar interval or session close unverified"
            else:
                try:
                    instrument = ({"fill_supported":bool(cfg.get("fill_mode"))} if dynamic
                                  else w.instrument_settings(mt, cfg, info))
                    w.guard(mt, cfg, tick, info, account, ledger, time.time())
                    required=("fill_supported",) if dynamic else ("fill_supported","volume_valid","stops_valid")
                    if not all(instrument[k] for k in required):
                        risk_reason = "Broker instrument settings do not match profile"
                    elif has_position:risk_reason = "Position or order open — no new entry"
                    else:ready = True
                except RuntimeError as exc:risk_reason = str(exc)
            if requested and not ready:
                if dynamic:
                    from .bot_control_state import classify,Action
                    code="POSITION_OPEN" if risk_reason=="Position or order open — no new entry" else risk_reason
                    if classify(code)!=Action.WAIT:
                        state.command(slot,False);bot.pause(slot,code or "RISK_STATE_UNAVAILABLE");requested=False
                elif not (has_position or risk_reason=="Market feed or broker time basis unverified"):
                    state.command(slot,False);requested=False
            if pending_signal:
                pending_signal = None
                # Legacy signals remain visible for research. New orders must pass
                # the versioned autonomous bot's approval, Arm and Start gates.
            try:
                def execute_plan(plan,size,riskcfg,valid):
                    verify_session(mt,base,w)
                    if (account_data.get("positions_data") is None or account_data.get("orders_data") is None or
                        account_data.get("positions_data") or account_data.get("orders_data")):
                        return "POSITION_OPEN"
                    return w.attempt_open(mt,slot,{**riskcfg,"timeframe":tf},bars,
                        1 if plan.direction=="BUY" else -1,account,tick,info,ledger,
                        plan=plan,size=size,valid=valid,normalize_tick=lambda q:time_verifier.live_tick(q,bot_time,
                            login=base["login"],server=base["server"],data_path=getattr(terminal,"data_path",""),
                            build=getattr(terminal,"build",None),symbol=symbol,max_age_ms=base["max_tick_age_sec"]*1000,
                            now_ms=int(time.time()*1000)))
                def native_permission(direction):
                    from .mt5_native_session import trade_permissions
                    try:
                        a=verify_session(mt,base,w)
                        term=mt.terminal_info()
                        spec=mt.symbol_info(symbol)
                        return trade_permissions(mt,a,term,spec,login=base["login"],server=base["server"],
                                                 direction=direction)
                    except Exception:
                        return "TRADE_MODE_UNVERIFIED"
                def daily_evidence(cfg,calendar,stamp,refresh=False):
                    from .daily_target import demo_evidence
                    deals=history(mt) if refresh else last_deals
                    positions=rows_or_none(mt.positions_get(),"ticket identifier symbol")
                    return demo_evidence(intents,key=(account_key,slot,symbol),cfg={**cfg,"magic":base["magic"]},
                        calendar=calendar,now=stamp,deals=deals,positions=positions,
                        offset=bot_time.get("time_offset_ms") if bot_time.get("mapping_verified") else None,
                        history_fresh=refresh or bool(history_verified_at and 0<=stamp-history_verified_at<60000))
                def intent_result(plan):
                    import json
                    with intents.db() as c:
                        row=c.execute("""SELECT i.id,i.status,i.result FROM intents i JOIN intent_links l
                            ON l.intent_id=i.id WHERE l.account_key=? AND l.slot=? AND l.symbol=? AND l.setup_id=?""",
                            (account_key,slot,symbol,plan.setup_id)).fetchone()
                    if not row:return {}
                    result=json.loads(row["result"]) if row["result"] else {}
                    return {"intent_id":row["id"],"status":row["status"],
                            "retcode":result.get("retcode"),"event":result.get("event")}
                from .shadow_recovery import read_mt5_ticks
                bot.step(slot=slot,account_key=account_key,symbol=symbol,stream=stream,epoch=epoch,
                    display_generation=generation,read=lambda frame,start,count: mapped_rates(
                        mt.copy_rates_from_pos(symbol,getattr(mt,"TIMEFRAME_"+frame),start,count),offset),
                    info=info,tick=tick,account=account,ledger=ledger,
                    base={**base,"research_profile":research_profile,"research_risk":dynamic_cfg,
                          "_shadow_history":lambda start,end: read_mt5_ticks(
                              mt,symbol,start,end,bot_time.get("time_offset_ms") if bot_time.get("mapping_verified") else None),
                          "_calendar_time_proof":bot_time,
                          "_native_permission":native_permission,
                          "_daily_evidence":daily_evidence,
                          "_intent_result":intent_result,
                          "_execution_state":{"account_flat":(not account_data.get("positions_data") and
                              not account_data.get("orders_data")) if account_data.get("positions_data") is not None
                              and account_data.get("orders_data") is not None else None,"reconciled":not outstanding},
                          "_time_offset_ms":bot_time.get("time_offset_ms") if bot_time.get("mapping_verified") else None},
                    live=bot_live if dynamic else market_state=="LIVE" and basis_verified,mt=mt,execute=execute_plan if cfg else None)
                # Management is authorized only during the same explicitly armed demo session.
                # Pausing leaves broker SL/TP in place and does not close positions.
                if bot.running and bot.armed and bot_live and bot.cfg and bot.cfg.get("active_style") and dynamic_cfg:
                    from .demo_position_adapter import manage_demo
                    from . import strategy_versions
                    from .bot_store import BotStore
                    def management_valid():
                        current=bot.store.config(account_key,slot,symbol)
                        command=bot.store.command(account_key,slot,symbol)
                        return bool(bot.running and bot.armed and current["revision"]==bot.cfg["revision"]
                            and current["mode"]=="DEMO_AUTO" and command and command["nonce"]==bot.nonce
                            and command["action"]=="START" and strategy_versions.demo_eligible(
                                bot.store,account_key,slot,symbol,current))
                    def normalized(q):
                        return time_verifier.live_tick(q,bot_time,login=base["login"],server=base["server"],
                            data_path=getattr(terminal,"data_path",""),build=getattr(terminal,"build",None),
                            symbol=symbol,max_age_ms=base["max_tick_age_sec"]*1000,now_ms=int(time.time()*1000))
                    bot.management_status=manage_demo(mt,cfg={**base,**dynamic_cfg,**bot.cfg},scope=account_key,
                        slot=slot,symbol=symbol,magic=base["magic"],frames=bot.frames,
                        calendar=bot.native_context if bot.cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1" else bot.calendar,
                        quote=tick,info=info,valid=management_valid,verify_session=lambda:verify_session(mt,base,w),
                        normalize_tick=normalized,store=bot.store,intents=intents,now=int(time.time()*1000))
            except Exception as exc:
                bot.interrupt(slot)
                diag.record(exc)  # Research failure must never authorize an order.
            if dynamic:
                requested=bot.running and bool((state.read_strict(slot,"control",{}) or {}).get("enabled"))
                snap=bot.last_snapshot or {}
                ready=bool(requested and bot.armed and snap.get("stream_id")==stream and
                    snap.get("stream_epoch")==epoch and snap.get("generation")==generation and
                    0<=int(time.time()*1000)-snap.get("updated_at_msc",0)<=10000 and
                    (snap.get("execution") or {}).get("entry_allowed"))
            strategy_state = ("RECONCILIATION_REQUIRED" if outstanding else "POSITION_OPEN" if has_position
                else "RUNNING_WAITING" if dynamic and requested and not ready
                else "ARMED" if dynamic and bot.armed and not requested
                else "ERROR" if strategy_error else "RUNNING" if requested and ready
                else "RISK_BLOCKED" if armed and risk_reason and not ready
                else "PAUSED" if armed else "READ_ONLY")
            if now-status_at>=2:
                equity = float(account.equity)
                peak = max(float(ledger.get("peak",0)), equity, 1)
                bid, ask = (td.get("bid"), td.get("ask")) if td else (None,None)
                source = td.get("source_time_msc") if td else None
                status_extra = {"symbol":symbol, "timeframe":tf, "generation":generation,
                    "balance":float(account.balance), "equity":equity, "currency":account.currency,
                    "floating_pnl":float(account.profit), "drawdown_pct":round(100*(peak-equity)/peak,2),
                    "bid":bid, "ask":ask, "spread_points":round((ask-bid)/info.point,2) if info and info.point and bid and ask else None,
                    "tick_epoch":source/1000 if source else None, "tick_time":w.utc(source/1000) if source else None,
                    "tick_max_age_sec":base["max_tick_age_sec"], "bar_open_time_msc":forming["time"] if forming else None, "trade_ready":ready, "entry_allowed":ready,
                    "time_verification":time_check,"bot_time_verification":bot_time,
                    "bot_market_state":bot_market_state(bot_time,bool(td and td.get("bid") and td.get("ask") and 0<td["bid"]<=td["ask"])),
                    "terminal_verified":True,"quote_available":bool(td and td.get("bid") and td.get("ask")),
                    "native_permissions":{"account_trade_allowed":getattr(account,"trade_allowed",None),
                        "account_trade_expert":getattr(account,"trade_expert",None),
                        "terminal_connected":getattr(terminal,"connected",None),
                        "terminal_trade_allowed":getattr(terminal,"trade_allowed",None),
                        "terminal_tradeapi_disabled":getattr(terminal,"tradeapi_disabled",None),
                        "symbol_trade_mode":getattr(info,"trade_mode",None)},
                    "user_requested":requested, "instrument":instrument, "candles": [asdict(b) for b in bars[-100:]],
                    "events":chart["events"] if chart else [], "target":signals[-1] if signals else None,
                    "positions":len(account_data["positions_data"]) if account_data.get("positions_data") is not None else None,
                    "last_bar":w.utc(chart["closed_bars"][-1]["time"]/1000) if chart and chart["closed_bars"] else None, "reconciliation_required":outstanding,
                    "risk":{"profile_verified":bool(cfg), "blocked_reason":risk_reason,
                        **({k:cfg[k] for k in ("volume","max_spread_points","max_tick_age_sec","stop_points","take_points","fill_mode") if k in cfg} if cfg else {}),
                        "bar_interval_observed":market.close_time(tf,forming,chart["closed_bars"] if chart else []) is not None,
                        "max_drawdown_pct":base["max_drawdown_pct"], "max_loss_pct":cfg["max_loss_pct"] if cfg else None,
                        "max_daily_loss_pct":base.get("max_daily_loss_pct",2), "max_daily_entries":base.get("max_daily_entries",5),
                        "day_start_equity":ledger.get("day_start_equity")}}
                publish_status("CONNECTED_DEMO", account,
                    ("Select an exact symbol from this broker's catalog" if symbol not in symbols else None) or
                    (strategy_error or {}).get("reason") or (REASONS.get(market_error.get("stage")) if market_error else None) or risk_reason,
                    strategy_error or market_error or catalog_error)
            time.sleep(poll)
    finally:
        bot.close(slot)
        reactions.close()
        state.command(slot, False)
        market_state = "WAITING_FOR_TICK"
        publish_status("DISCONNECTED", reason="Worker stopped")
        if initialized:mt.shutdown()
