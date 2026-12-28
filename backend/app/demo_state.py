"""Atomic local IPC for Windows demo workers and the native dashboard API."""
import hashlib
import json
import math
import os
import tempfile
import time
from pathlib import Path

from .advanced import IDS

ROOT = Path(os.getenv("STUDIO_STATE_DIR", str(Path(__file__).resolve().parents[1] / "data" / "demo"))).expanduser().resolve()
ROOT.mkdir(parents=True, exist_ok=True)


def storage_id():
    canonical = os.path.normcase(str(ROOT))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def path(slot, kind):
    if slot not in IDS or kind not in ("control", "status", "journal", "ledger"):
        raise ValueError("Invalid slot")
    return ROOT / f"{slot}.{kind}.json"


def read(slot, kind, default=None):
    try:
        return json.loads(path(slot, kind).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_strict(slot, kind, default=None):
    for attempt in range(6):
        try:
            return json.loads(path(slot, kind).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            if attempt == 5:
                raise RuntimeError("Local state unreadable; inspect before resuming") from None
            time.sleep(.02 * (attempt+1))


def write(slot, kind, data):
    dest = path(slot, kind)
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dest.parent, delete=False) as out:
            temp = out.name
            json.dump(data, out, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        for attempt in range(5):
            try:
                os.replace(temp, dest)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.02)
    finally:
        if temp:
            Path(temp).unlink(missing_ok=True)


def command(slot, enabled):
    if enabled:
        previous = read_strict(slot, "control", {})
        if not isinstance(previous, dict):
            raise RuntimeError("Local control state unreadable; inspect before resuming")
    write(slot, "control", {"enabled": bool(enabled), "changed_at": time.time()})
    return {"slot": slot, "enabled": bool(enabled)}


def _number(value, default=0):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else default


def status(slot, *, include_private=False):
    raw = read(slot, "status", {})
    v = raw if isinstance(raw, dict) else {}
    now = time.time()
    age = now - _number(v.get("heartbeat"))
    fresh = 0 <= age <= 10
    match = v.get("storage_id") == storage_id()
    tick_age = now - _number(v.get("tick_epoch")) if v.get("tick_epoch") is not None else None
    tick_limit = min(30, max(1, _number(v.get("tick_max_age_sec"), 10)))
    tick_fresh = tick_age is not None and 0 <= tick_age <= tick_limit
    mode=v.get("account_mode","DEMO")
    verified=(v.get("demo_verified") is True if mode=="DEMO" else
              mode=="REAL_READ_ONLY" and v.get("account_verified") is True and
              v.get("market_data_verified") is True and v.get("market_connected") is True)
    connected = bool(v.get("connected") and fresh and match and verified)
    if not v:
        state = "WAITING_FOR_WORKER"
    elif not match:
        state = "LEGACY" if not v.get("storage_id") else "STATE_MISMATCH"
    elif not fresh:
        state = "OFFLINE"
    else:
        state = v.get("state", "OFFLINE")
        if state in ("PAUSED", "RUNNING", "READ_ONLY") and not connected:
            state = "OFFLINE"
    if "market_state" in v:
        tick_fresh = bool(tick_fresh and connected)
    if connected and not tick_fresh:
        state = "STALE_FEED"
    # Only publish known telemetry. Never pass through paths or account credentials.
    fields = ("armed", "symbol", "timeframe", "source", "account_alias", "equity", "balance",
              "currency", "drawdown_pct", "bid", "ask", "spread_points", "tick_time",
              "candles", "events", "target", "positions", "floating_pnl", "last_bar",
              "history", "risk", "reason", "instrument", "trade_ready", "reconciliation_required",
              "account_details", "positions_data", "orders_data", "history_data", "strategy_history_data", "generation", "stream_id", "bar_open_time_msc", "stream_epoch", "connection_state",
              "market_state", "strategy_state", "catalog_state", "diagnostic", "entry_allowed", "bar_open_time_msc", "terminal_process",
              "broker_server", "masked_login", "portfolio_state", "portfolio_updated_at", "bot_market_state", "bot_time_verification",
              "time_verification", "terminal_verified", "quote_available", "native_permissions")
    result = {k: v[k] for k in fields if k in v}
    control = read(slot, "control", {})
    result.update(account_mode=mode,account_verified=bool(connected and (v.get("account_verified") or v.get("demo_verified"))),
                  market_data_verified=bool(connected and (v.get("market_data_verified") or v.get("demo_verified"))),
                  market_connected=connected,execution_mode="READ_ONLY" if mode=="REAL_READ_ONLY" else "DEMO")
    if mode=="REAL_READ_ONLY":
        portfolio_age=now-_number(v.get("portfolio_updated_at"))
        portfolio_ready=(connected and v.get("portfolio_state")=="READY" and 0<=portfolio_age<=10)
        if not portfolio_ready:
            for k in ("equity","balance","currency","floating_pnl","positions","account_details",
                      "positions_data","orders_data"):
                result.pop(k,None)
        for k in ("drawdown_pct","history","history_data","strategy_history_data","risk","instrument"):
            result.pop(k,None)
        result["portfolio_state"]="READY" if portfolio_ready else "UNAVAILABLE"
        result.update(armed=False,trade_ready=False,entry_allowed=False,demo_verified=False)
    result.update(slot=slot, connected=connected, state=state, storage_match=match,
                  demo_verified=v.get("demo_verified") is True, tick_fresh=tick_fresh,
                  tick_age_sec=round(tick_age, 2) if tick_age is not None else None,
                  heartbeat_age_sec=round(age, 2) if v else None,
                  runtime_mode=v.get("runtime_mode", "UNKNOWN") if match else "UNKNOWN",
                  requested=bool(mode=="DEMO" and isinstance(control, dict) and control.get("enabled", False)))
    if include_private:
        result["_account_key"] = v.get("account_key")
        result["_login_key"] = v.get("login_key")
        result["_configured_key"] = v.get("configured_key")
    return result
