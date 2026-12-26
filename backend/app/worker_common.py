"""Shared process ownership and market-data primitives. No execution APIs."""
import json
import os
import math
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
from .process_lock import FileLock, process_identity
from .advanced import IDS
from .data import Candle
from . import demo_state as state

def utc(t):return datetime.fromtimestamp(float(t),timezone.utc).isoformat().replace("+00:00","Z")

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
    slot_path=os.getenv("STUDIO_SLOT_STOP_FILE")
    return bool((path and Path(path).is_file()) or (slot_path and Path(slot_path).is_file()))

def bars_from_rates(raw,info):
    if raw is None or len(raw)<60:raise RuntimeError("Insufficient closed bars")
    bars=[Candle(utc(v["time"]),float(v["open"]),float(v["high"]),float(v["low"]),float(v["close"]),float(v["tick_volume"]),
        float(v["spread"])*float(info.point)/float(v["close"])*10000) for v in raw]
    if any(a.time>=b.time for a,b in zip(bars,bars[1:])):raise RuntimeError("Invalid bar order")
    for b in bars:
        if not all(math.isfinite(v) and v>0 for v in (b.open,b.high,b.low,b.close)) or b.high<max(b.open,b.close,b.low) or b.low>min(b.open,b.close,b.high):
            raise RuntimeError("Invalid closed-bar OHLC")
        if not math.isfinite(b.volume) or b.volume<0:raise RuntimeError("Invalid closed-bar volume")
        if b.spread_bps is None or not math.isfinite(b.spread_bps) or not 0<=b.spread_bps<=1000:
            raise RuntimeError("Historical spread exceeds strategy validation limits")
    return bars
