"""One verified MT5 session per slot. SDK calls are serialized in this process."""
import math
import os
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from . import demo_state as state, quad_market as market


def fields(obj, names):
    result = {}
    for name in names.split():
        value = getattr(obj, name, None)
        if isinstance(value, (str, bool, int)) or value is None:
            result[name] = value
        elif isinstance(value, float):
            result[name] = value if math.isfinite(value) else None
        else:
            result[name] = market.finite(value)
    return result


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
        row["time_utc"] = datetime.fromtimestamp(stamp/1000,timezone.utc).isoformat() if stamp else None
        result.append(row)
    return result


def history(mt):
    end = datetime.now(timezone.utc)
    rows = mt.history_deals_get(end-timedelta(days=30), end)
    if rows is None:return None
    result = []
    for x in rows:
        row = fields(x, "ticket order time time_msc type entry magic position_id reason volume price commission swap profit fee symbol")
        stamp = row.get("time_msc") or (row["time"]*1000 if row.get("time") else None)
        row["time_utc"] = datetime.fromtimestamp(stamp/1000,timezone.utc).isoformat() if stamp else None
        result.append(row)
    return result


def tick_data(tick, now):
    if tick is None:return None
    return {"bid": market.finite(getattr(tick, "bid", None)),
            "ask": market.finite(getattr(tick, "ask", None)),
            "last": market.finite(getattr(tick, "last", None)),
            "source_time_msc": int(getattr(tick, "time_msc", 0)) or None,
            "received_at_msc": int(now*1000)}


def run(slot, base, armed):
    import MetaTrader5 as mt
    from . import demo_worker as w
    from .demo_ledger import IntentLedger
    from .strategies import validate_params

    state.command(slot, False)
    ledger = state.read_strict(slot, "ledger", {}) or {}
    identity = f"{base['server']}:{base['login']}"
    if ledger.get("identity") not in (None, identity):raise RuntimeError("Ledger account mismatch")
    ledger["identity"] = identity
    intents = IntentLedger()
    key = intents.account_key(base["server"], base["login"])
    stream_id = uuid.uuid4().hex
    sequence = 0
    initialized = False
    selected = None
    catalog = []
    catalog_at = 0
    refresh_token = None
    last_account = last_history = last_publish = last_status = 0
    last_market = None
    account_data = {}
    chart = None
    forming_time = None
    signals = bars = None
    last_closed = None
    failures = 0
    try:
        poll = max(.2, min(1., float(os.getenv("STUDIO_MARKET_POLL_SEC", ".25"))))
    except ValueError:poll = .25

    try:
        while not w.stop_requested():
            now = time.time()
            snap = {"heartbeat": now, "storage_id": state.storage_id(), "runtime_mode": "WINDOWS_MT5_DEMO",
                    "connected": False, "state": "OFFLINE", "armed": armed, "source": "mt5_demo"}
            try:
                if not initialized:
                    initialized = bool(mt.initialize(path=base["terminal_path"], timeout=10000, portable=True))
                    if not initialized:raise RuntimeError("MT5 initialization failed")
                    w.verify_portable(mt, base)
                    w.require_demo(mt, base)
                    if w.reconcile(mt, slot, base, intents):state.command(slot, False)
                    catalog_at = last_account = last_history = last_status = 0
                    selected = None
                account = w.require_demo(mt, base)
                w.verify_portable(mt, base)
                token = market.read(slot, "catalog-refresh", {}) or {}
                if not catalog_at or now-catalog_at >= 600 or token.get("id") != refresh_token:
                    catalog = market.catalog(mt)
                    catalog_at = now
                    symbols = {s["symbol"]: s for s in catalog}
                    refresh_token = token.get("id")
                    market.write(slot, "catalog", {"account_key": key, "stream_id": stream_id,
                                 "updated_at": now, "symbols": catalog})
                if selected is None:
                    saved = market.read_strict(slot, "active", {}) or {}
                    if saved.get("account_key") == key and saved.get("symbol") in symbols and saved.get("timeframe") in market.TIMEFRAMES:
                        selected = (saved["symbol"], saved["timeframe"], saved["generation"])
                    else:
                        selected = (base["symbol"], base["timeframe"], 0)
                    if selected[0] not in symbols or selected[1] not in market.TIMEFRAMES or not mt.symbol_select(selected[0], True):
                        raise RuntimeError("Configured symbol unavailable")
                    chart = None
                    forming_time = last_closed = None
                    last_market = None
                    last_account = last_history = last_status = 0
                req = market.read(slot, "selection", {}) or {}
                ack = market.read(slot, "selection-ack", {}) or {}
                if req and (ack.get("generation"), ack.get("request_id")) != (req.get("generation"), req.get("request_id")):
                    state.command(slot, False)
                    try:
                        w.verify_portable(mt, base)
                        w.require_demo(mt, base)
                        sym, tf = req.get("symbol"), req.get("timeframe")
                        if req.get("generation", 0) <= selected[2] or sym not in symbols or tf not in market.TIMEFRAMES:
                            raise RuntimeError("Invalid or stale selection")
                        positions, orders = mt.positions_get(), mt.orders_get()
                        if positions is None or orders is None or positions or orders or intents.outstanding(slot, key) or ledger.get("blocked"):
                            raise RuntimeError("Positions, orders or reconciliation prevent switching")
                        if not mt.symbol_select(sym, True):raise RuntimeError("Symbol unavailable")
                        info = mt.symbol_info(sym)
                        if not info:raise RuntimeError("Symbol metadata unavailable")
                        tf_id = getattr(mt, "TIMEFRAME_"+tf)
                        closed = market.rates(mt.copy_rates_from_pos(sym, tf_id, 1, 300))
                        forming = market.rates(mt.copy_rates_from_pos(sym, tf_id, 0, 1))
                        if not closed or not forming or closed[-1]["time"] >= forming[0]["time"]:
                            raise RuntimeError("History unavailable for selection")
                        mt.symbol_info_tick(sym)
                        if market.acknowledge(slot, req, "applied", account_key=key):
                            selected = (sym, tf, req["generation"])
                            chart = None
                            forming_time = last_closed = None
                            last_market = None
                            last_account = last_history = last_status = 0
                    except (RuntimeError, AttributeError) as e:
                        market.acknowledge(slot, req, "rejected", str(e) if type(e) is RuntimeError else "Unsupported timeframe", key)

                symbol, tf, generation = selected
                tf_id = getattr(mt, "TIMEFRAME_"+tf)
                info = mt.symbol_info(symbol)
                if not info:raise RuntimeError("Symbol metadata unavailable")
                tick = mt.symbol_info_tick(symbol)
                td = tick_data(tick, time.time())
                raw = mt.copy_rates_from_pos(symbol, tf_id, 0, 1)
                raw_forming = market.rates(raw) if raw is not None else []
                forming = raw_forming[0] if raw_forming else None
                if (forming and (chart is None or forming["time"] != forming_time)) or (not forming and chart is None):
                    raw = mt.copy_rates_from_pos(symbol, tf_id, 1, 300)
                    raw_closed = market.rates(raw) if raw is not None else []
                    if forming and raw_closed and raw_closed[-1]["time"] >= forming["time"]:
                        raise RuntimeError("MT5 bar boundaries overlap")
                    prior_forming = forming_time
                    if prior_forming is not None and forming and (not raw_closed or raw_closed[-1]["time"] < prior_forming):
                        time.sleep(poll)
                        continue
                    forming_time = forming["time"] if forming else None
                    if len(raw_closed) >= 60:
                        bars = w.bars_from_mt(mt, symbol, tf_id, 300, info)
                        p = validate_params(slot, base.get("params", {}))
                        if int(datetime.fromisoformat(bars[-1].time.replace("Z", "+00:00")).timestamp()*1000) != raw_closed[-1]["time"]:
                            raise RuntimeError("Closed-bar history changed during read")
                        signals, events = w.analyze(bars, slot, p)
                        last_closed = bars[-1].time
                    else:
                        bars, signals, events = [], [], []
                        last_closed = None
                    chart = {"slot": slot, "symbol": symbol, "timeframe": tf, "generation": generation,
                             "stream_id": stream_id, "chart_revision": forming_time,
                             "closed_bars": raw_closed, "events": [asdict(e) for e in events[-30:]]}
                    market.write(slot, "chart", chart)
                    # Never replay a signal at startup or after a selection/reconnect.
                    if forming and prior_forming is not None and raw_closed and raw_closed[-1]["time"] == prior_forming and tf != "D1" and signals and len(signals)>1:
                        ctl = state.read_strict(slot, "control", {}) or {}
                        cfg = market.risk_config(base, symbol)
                        seconds = market.TIMEFRAMES[tf]
                        if armed and ctl.get("enabled") and cfg and signals[-1] != signals[-2] and signals[-1]:
                            w.verify_config({**cfg, "timeframe": tf})
                            end = (datetime.fromisoformat(bars[-1].time.replace("Z", "+00:00")).timestamp()+seconds
                                   if seconds else forming["time"]/1000)
                            if 0 <= now-end <= 30 and float(ctl.get("changed_at", 0)) <= end:
                                try:w.attempt_open(mt, slot, {**cfg, "timeframe": tf}, bars, signals[-1], account, tick, info, ledger)
                                except RuntimeError:state.command(slot, False)
                if now-last_account >= 2:
                    w.require_demo(mt, base)
                    positions = mt.positions_get()
                    orders = mt.orders_get()
                    account_data = {"account_details": fields(account, "balance equity profit margin margin_free margin_level leverage currency"),
                        "positions_data": rows_or_none(positions, "ticket symbol type volume price_open price_current sl tp profit swap time time_msc magic"),
                        "orders_data": rows_or_none(orders, "ticket symbol type volume_initial volume_current price_open price_current sl tp time_setup time_setup_msc magic")}
                    if ledger.get("day") != datetime.now(timezone.utc).date().isoformat():
                        ledger["day"] = datetime.now(timezone.utc).date().isoformat()
                        ledger["day_start_equity"] = float(account.equity)
                        state.write(slot, "ledger", ledger)
                    if float(account.equity) > float(ledger.get("peak", 0)):
                        ledger["peak"] = float(account.equity)
                        state.write(slot, "ledger", ledger)
                    last_account = now
                if now-last_history >= 30:
                    w.require_demo(mt, base)
                    rows = history(mt)
                    market.write(slot, "history", {"account_key": key, "stream_id": stream_id,
                                 "strategy_magic": base["magic"], "rows": rows})
                    last_history = now
                cfg = market.risk_config(base, symbol)
                if cfg:
                    try:w.verify_config({**cfg, "timeframe": tf})
                    except ValueError:cfg = None
                outstanding = bool(intents.outstanding(slot, key)) or bool(ledger.get("blocked"))
                ctl = state.read_strict(slot, "control", {}) or {}
                if outstanding and ctl.get("enabled"):
                    state.command(slot, False)
                    ctl = {}
                requested = bool(ctl.get("enabled"))
                trade_ready = False
                instrument = None
                risk_reason = None
                if not cfg:
                    risk_reason = "No verified risk profile for this symbol"
                elif not tick:
                    risk_reason = "Quote unavailable"
                else:
                    try:
                        instrument = w.instrument_settings(mt, cfg, info)
                        w.guard(mt, cfg, tick, info, account, ledger, now)
                        interval = market.close_time(tf, forming, chart["closed_bars"] if chart else [])
                        if outstanding:risk_reason = "Reconciliation required"
                        elif account_data.get("positions_data") != [] or account_data.get("orders_data") != []:
                            risk_reason = "Positions or orders present or unavailable"
                        elif interval is None:risk_reason = "Bar interval or session close unverified"
                        elif not all(instrument[k] for k in ("fill_supported", "volume_valid", "stops_valid")):
                            risk_reason = "Broker instrument settings do not match profile"
                        else:trade_ready = True
                    except RuntimeError as e:risk_reason = str(e)
                if requested and not trade_ready:
                    state.command(slot, False)
                    requested = False
                bid = td.get("bid") if td else None
                ask = td.get("ask") if td else None
                age = now-td["source_time_msc"]/1000 if td and td["source_time_msc"] else None
                fresh = age is not None and 0 <= age <= base["max_tick_age_sec"] and bid and ask and 0 < bid <= ask
                basis = {0: "bid", 1: "last"}.get(getattr(info, "chart_mode", None), "unknown")
                close = market.close_time(tf, forming, chart["closed_bars"] if chart else [])
                if not fresh:close = None
                market_state = "live" if fresh and forming else "stale" if td else "waiting"
                payload = {"slot": slot, "symbol": symbol, "timeframe": tf, "generation": generation,
                    "stream_id": stream_id, "chart_revision": chart["chart_revision"] if chart else None,
                    "digits": int(info.digits), "point": market.finite(info.point), "price_basis": basis,
                    "max_tick_age_sec": base["max_tick_age_sec"],
                    "forming_bar": forming, "tick": td, "market_state": market_state,
                    "bar_open_time_msc": forming["time"] if forming else None,
                    "expected_bar_close_time_msc": close, "time_basis": "utc_epoch" if close else None}
                comparable = {**payload, "tick": {k:v for k,v in td.items() if k != "received_at_msc"} if td else None}
                if comparable != last_market or now-last_publish >= 2:
                    sequence += 1
                    market.write(slot, "market", {**payload, "sequence": sequence, "worker_published_at_ms": int(time.time()*1000)})
                    last_market, last_publish = comparable, now
                if now-last_status >= 2:
                    peak = max(float(ledger.get("peak", 0)), float(account.equity), 1)
                    snap.update(connected=True, demo_verified=True, account_key=key,
                        login_key=intents.account_key("", base["login"]),
                        state="RUNNING" if armed and requested else "PAUSED" if armed else "READ_ONLY",
                        symbol=symbol, timeframe=tf, generation=generation, stream_id=stream_id,
                        bar_open_time_msc=forming["time"] if forming else None, account_alias=f"Demo {w.IDS.index(slot)+1:02}",
                        balance=float(account.balance), equity=float(account.equity), currency=account.currency,
                        floating_pnl=float(account.profit), drawdown_pct=round(100*(peak-account.equity)/peak, 2),
                        bid=bid, ask=ask, spread_points=round((ask-bid)/info.point, 2) if bid and ask else None,
                        tick_epoch=td["source_time_msc"]/1000 if td and td["source_time_msc"] else None,
                        tick_time=w.utc(td["source_time_msc"]/1000) if td and td["source_time_msc"] else None,
                        tick_max_age_sec=base["max_tick_age_sec"], trade_ready=trade_ready, instrument=instrument,
                        candles=[asdict(b) for b in (bars or [])[-100:]],
                        events=chart["events"] if chart else [], target=signals[-1] if signals else None,
                        positions=len(account_data["positions_data"]) if account_data.get("positions_data") is not None else None,
                        last_bar=last_closed, reconciliation_required=outstanding,
                        risk={"profile_verified": bool(cfg), "blocked_reason": risk_reason,
                              **({k:cfg[k] for k in ("volume","max_spread_points","max_tick_age_sec","stop_points","take_points","fill_mode")} if cfg else {}), "bar_interval_observed": market.close_time(tf, forming, chart["closed_bars"] if chart else []) is not None, "max_drawdown_pct": base["max_drawdown_pct"],
                              "max_loss_pct": cfg["max_loss_pct"] if cfg else None,
                              "max_daily_loss_pct": base.get("max_daily_loss_pct", 2),
                              "max_daily_entries": base.get("max_daily_entries", 5),
                              "day_start_equity": ledger.get("day_start_equity")}, **account_data)
                    state.write(slot, "status", snap)
                    last_status = now
                failures = 0
            except Exception as e:
                state.command(slot, False)
                snap.update(state="BLOCKED", reason=str(e)[:180] if type(e) is RuntimeError else "Worker exception; inspect local configuration")
                state.write(slot, "status", snap)
                if initialized:mt.shutdown()
                initialized = False
                selected = chart = forming_time = last_closed = last_market = None
                failures += 1
            time.sleep(poll if not failures else (2, 5, 10, 30)[min(failures-1, 3)])
    finally:
        state.command(slot, False)
        state.write(slot, "status", {"heartbeat": time.time(), "storage_id": state.storage_id(),
                    "runtime_mode": "WINDOWS_MT5_DEMO", "connected": False, "state": "OFFLINE"})
        if initialized:mt.shutdown()
