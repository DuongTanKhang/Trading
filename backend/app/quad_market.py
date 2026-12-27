"""Per-slot market IPC. Only the verified MT5 worker calls the SDK."""
import json
import math
import os
import time
import uuid

from . import demo_state as state
from .advanced import IDS
from .process_lock import FileLock

TIMEFRAMES = {"M1": 60, "M3": 180, "M5": 300, "M15": 900, "M30": 1800,
              "H1": 3600, "H4": 14400, "D1": None}
KINDS = ("real-verification", "market", "chart", "catalog", "selection", "selection-ack", "catalog-refresh", "active", "history", "session", "reconnect", "insight", "reactions", "bot", "research-profile", "research-check", "calendar-template")
FIAT = set("USD EUR GBP JPY CHF CAD AUD NZD NOK SEK DKK SGD HKD CNY CNH MXN ZAR TRY PLN HUF CZK".split())


def path(slot, kind):
    if slot not in IDS or kind not in KINDS:raise ValueError("Invalid market state")
    return state.ROOT / f"{slot}.{kind}.json"


def read(slot, kind, default=None):
    try:return json.loads(path(slot, kind).read_text(encoding="utf-8"))
    except (OSError, ValueError):return default


def read_strict(slot, kind, default=None):
    for attempt in range(6):
        try:return json.loads(path(slot, kind).read_text(encoding="utf-8"))
        except FileNotFoundError:return default
        except (OSError, ValueError):
            if attempt == 5:raise RuntimeError("Market state unreadable") from None
            time.sleep(.02 * (attempt+1))


def write(slot, kind, data, durable=False):
    dest = path(slot, kind)
    tmp = dest.with_name(dest.name + "." + uuid.uuid4().hex + ".tmp")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, allow_nan=False, separators=(",", ":"))
            if durable:f.flush(); os.fsync(f.fileno())
        for attempt in range(5):
            try:os.replace(tmp, dest); break
            except PermissionError:
                if attempt == 4:raise
                time.sleep(.01)
    finally:tmp.unlink(missing_ok=True)


CRYPTO_BASES = set("BTC XBT ETH XRP SOL LTC ADA DOGE BCH DOT AVAX BNB USDT USDC XLM TRX ETC EOS".split())

def category(s):
    """Use broker metadata. Tickers and descriptions alone do not establish asset class."""
    base = str(getattr(s, "currency_base", "") or "").upper()
    profit = str(getattr(s, "currency_profit", "") or "").upper()
    parts = str(getattr(s, "path", "") or "").replace("/", chr(92)).casefold().split(chr(92))
    if parts and parts[-1] == str(getattr(s, "name", "") or "").casefold():
        parts = parts[:-1]
    path = " ".join(parts)
    if any(x in path for x in ("etf", "stock", "share", "equity")):return "Stocks"
    if any(x in path for x in ("crypto", "bitcoin", "digital asset", "cryptocurrency")) or base in CRYPTO_BASES:return "Crypto"
    if base in ("XAU", "XAG", "XPT", "XPD") or any(x in path for x in ("metal", "gold", "silver")):return "Metals"
    if any(x in path for x in ("index", "indices")):return "Indices"
    if any(x in path for x in ("energy", "oil", "crude", "natural gas")):return "Energies"
    if any(x in path for x in ("forex", "fx", "currency")) or base in FIAT and profit in FIAT and base != profit:return "Forex"
    return "Other"


def catalog(mt, symbols=None):
    symbols = mt.symbols_get() if symbols is None else symbols
    if symbols is None:raise RuntimeError("MT5 symbol catalog unavailable")
    result = []
    for s in symbols:
        try:
            if not isinstance(s.name, str) or not s.name:continue
            point = finite(s.point)
            digits = int(s.digits)
            if point is None or point <= 0 or not 0 <= digits <= 16:continue
            result.append({"symbol": s.name, "description": str(s.description or ""), "category": category(s),
                           "path": str(getattr(s, "path", "") or ""),
                           "digits": digits, "point": point, "trade_mode": int(s.trade_mode),
                           "visible": bool(s.visible), "chart_mode": int(s.chart_mode),
                           "currency_base": str(s.currency_base or ""), "currency_profit": str(s.currency_profit or ""),
                           "volume_min": finite(getattr(s, "volume_min", None)),
                           "volume_max": finite(getattr(s, "volume_max", None)),
                           "volume_step": finite(getattr(s, "volume_step", None)),
                           "contract_size": finite(getattr(s, "trade_contract_size", None))})
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
    return sorted(result, key=lambda x: x["symbol"].casefold())


def finite(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):return None


def rate(row):
    values = {k: finite(row[k]) for k in ("open", "high", "low", "close")}
    o,h,l,c = (values[k] for k in ("open", "high", "low", "close"))
    if None in (o,h,l,c) or min(o,h,l,c) <= 0 or h < max(o,c,l) or l > min(o,c,h):
        raise RuntimeError("Invalid MT5 OHLC")
    return {"time": int(row["time"])*1000, **values, "tick_volume": int(row["tick_volume"]),
            "real_volume": int(row["real_volume"])}


def rates(raw):
    if raw is None:raise RuntimeError("MT5 history unavailable")
    bars = [rate(x) for x in raw]
    if any(a["time"] >= b["time"] for a,b in zip(bars, bars[1:])):
        raise RuntimeError("Invalid MT5 bar order")
    return bars


def available_rates(raw):
    """Keep only valid chart bars. Strategy must also check the rejected count."""
    if raw is None:return [], 0
    out, rejected = [], 0
    for row in raw:
        try:
            b = rate(row)
            if b["time"] <= 0 or b["tick_volume"] < 0 or b["real_volume"] < 0:
                raise ValueError()
            if out and b["time"] <= out[-1]["time"]:raise ValueError()
            out.append(b)
        except (RuntimeError, ValueError, TypeError, OverflowError, KeyError, IndexError):
            rejected += 1
    return out, rejected

def new_session(slot):
    previous = read_strict(slot, "session", {}) or {}
    epoch = int(previous.get("epoch", 0)) + 1
    write(slot, "session", {"epoch": epoch}, durable=True)
    return epoch, uuid.uuid4().hex

def close_time(tf, forming, closed):
    seconds = TIMEFRAMES.get(tf)
    # D1 session/DST boundaries cannot be inferred safely from UTC alone.
    if not seconds or not forming or not closed:return None
    if forming["time"] - closed[-1]["time"] != seconds*1000:return None
    return forming["time"] + seconds*1000


def risk_config(base, symbol):
    """Only explicitly verified symbol-specific profiles may authorize execution."""
    profile = (base.get("risk_profiles") or {}).get(symbol)
    if not isinstance(profile, dict) or profile.get("verified") is not True:
        return None
    keys = ("volume", "max_spread_points", "max_tick_age_sec", "stop_points", "take_points", "fill_mode", "max_loss_pct")
    if not all(k in profile for k in keys):return None
    # Account-level limits always come from the original configuration.
    return {**base, **{k: profile[k] for k in keys}, "symbol": symbol}


def selection(slot):
    req = read_strict(slot, "selection", {}) or {}
    ack = read_strict(slot, "selection-ack", {}) or {}
    return {"generation": req.get("generation", 0), "request_id": req.get("request_id"),
            "symbol": req.get("symbol"), "timeframe": req.get("timeframe"),
            "state": ack.get("state") if ack.get("generation") == req.get("generation") and req else "pending" if req else "default",
            "reason": ack.get("reason") if ack.get("generation") == req.get("generation") else None}


def request_selection(slot, symbol, timeframe, expected, account_key=None, stream_id=None, display_only=False):
    lock = FileLock(state.ROOT / f"{slot}.selection.guard")
    if not lock.acquire():raise RuntimeError("Selection busy")
    try:
        current = read_strict(slot, "selection", {}) or {}
        generation = int(current.get("generation", 0))
        if expected != generation:raise RuntimeError("Selection generation changed")
        req = {"slot": slot, "symbol": symbol, "timeframe": timeframe, "generation": generation+1,
               "request_id": uuid.uuid4().hex, "requested_at": time.time(),
               "account_key": account_key, "stream_id": stream_id, "display_only":bool(display_only)}
        if not display_only:state.command(slot, False)
        write(slot, "selection", req, durable=True)
        return selection(slot)
    finally:lock.release()


def acknowledge(slot, req, state_name, reason=None, account_key=None):
    lock = FileLock(state.ROOT / f"{slot}.selection.guard")
    if not lock.acquire():return False
    try:
        latest = read_strict(slot, "selection", {}) or {}
        if latest.get("generation") != req.get("generation") or latest.get("request_id") != req.get("request_id"):return False
        if state_name == "applied":
            write(slot, "active", {**req, "account_key": account_key}, durable=True)
        write(slot, "selection-ack", {**req, "state": state_name, "reason": reason,
                                      "account_key": account_key}, durable=True)
        return True
    finally:lock.release()


def chart_snapshot(slot):
    chart = read(slot, "chart", {}) or {}
    market = read(slot, "market", {}) or {}
    if not chart or not market or any(chart.get(k) != market.get(k) for k in ("generation", "stream_id", "stream_epoch", "symbol", "timeframe", "chart_revision")):
        return None
    return {**chart, **market, "type": "snapshot", "slot": slot, "published_at_ms": int(time.time()*1000)}


def stream_update(slot, previous):
    market = read(slot, "market", {}) or {}
    if not market:return None, previous
    forming = market.get("forming_bar") or {}
    fingerprint = tuple(forming.get(k) for k in ("time","open","high","low","close","tick_volume","real_volume"))
    key = (market.get("stream_id"), market.get("generation"), market.get("sequence"),
           market.get("chart_revision"), fingerprint, market.get("stream_epoch"))
    if key == previous:return None, previous
    contiguous = previous is not None and key[:2] == previous[:2] and key[5] == previous[5] and key[2] == previous[2]+1
    if not contiguous or key[3] != previous[3]:
        snapshot = chart_snapshot(slot)
        if not snapshot:return None, previous
        closed = snapshot.get("closed_bars") or []
        if contiguous and closed and closed[-1]["time"] == previous[3]:
            message = {**market, "type":"closed_bar", "slot":slot, "closed_bar":closed[-1],
                       "events":snapshot.get("events", []), "published_at_ms":int(time.time()*1000)}
            return message, key
        return snapshot, key
    kind = ("forming_bar" if key[4] != previous[4] else
            "market_heartbeat" if market.get("new_tick") is False else "tick")
    return {**market, "type":kind, "slot":slot, "published_at_ms":int(time.time()*1000)}, key


_catalog_cache = {}

def cached_catalog(slot):
    file = path(slot, "catalog")
    try:
        stat = file.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
        entry = _catalog_cache.get(str(file))
        if entry and entry[0] == signature:return entry[1]
        data = read(slot, "catalog", {}) or {}
        _catalog_cache[str(file)] = (signature, data)
        return data
    except OSError:return {}

def filter_symbols(data, query="", category_name="", limit=50, cursor=0):
    rows = data.get("symbols", [])
    q = query.casefold().strip()
    rows = [x for x in rows if (not category_name or category_name == "All" or x["category"] == category_name)
            and (not q or q in x["symbol"].casefold() or q in x["description"].casefold())]
    return {"symbols": rows[cursor:cursor+limit], "next_cursor": cursor+limit if cursor+limit < len(rows) else None,
            "total": len(rows), "updated_at": data.get("updated_at")}

def list_symbols(slot, query="", category_name="", limit=50, cursor=0):
    return filter_symbols(cached_catalog(slot), query, category_name, limit, cursor)
