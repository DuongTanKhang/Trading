"""Bounded worker-cycle metrics. Nested Compare Styles contributes to its parent."""
from collections import deque
from contextvars import ContextVar
from functools import wraps
from math import ceil
from time import perf_counter

_cycles=ContextVar("shadow_cycles",default=())


def increment(name):
    for counters in _cycles.get():
        counters[name]=counters.get(name,0)+1


class CountingEstimator:
    def __init__(self,inner):self.inner=inner
    def __getattr__(self,name):
        value=getattr(self.inner,name)
        if name in ("order_calc_profit","order_calc_margin") and callable(value):
            def call(*args,**kwargs):
                increment("mt5_calculations")
                return value(*args,**kwargs)
            return call
        return value


def measure_cycle(fn):
    @wraps(fn)
    def wrapped(self,*args,**kwargs):
        counters={}
        previous=_cycles.get()
        token=_cycles.set((*previous,counters))
        read=kwargs.get("read")
        if read and not previous:
            def counted_read(*a,**kw):
                increment("mt5_bar_reads")
                return read(*a,**kw)
            kwargs["read"]=counted_read
        if kwargs.get("mt") is not None and not previous:kwargs["mt"]=CountingEstimator(kwargs["mt"])
        base=kwargs.get("base")
        if base and base.get("_shadow_history") and not previous:
            history=base["_shadow_history"]
            def counted_history(*a,**kw):
                increment("mt5_tick_history_reads")
                return history(*a,**kw)
            kwargs["base"]={**base,"_shadow_history":counted_history}
        start=perf_counter()
        try:return fn(self,*args,**kwargs)
        finally:
            _cycles.reset(token)
            if not hasattr(self,"cycle_metrics"):self.cycle_metrics=deque(maxlen=256)
            self.cycle_metrics.append({"ms":(perf_counter()-start)*1000,**counters})
    return wrapped


def summary(runtime):
    rows=list(getattr(runtime,"cycle_metrics",()))
    if not rows:return None
    times=sorted(r["ms"] for r in rows)
    def percentile(p):return round(times[max(0,ceil(len(times)*p)-1)],2)
    totals={k:sum(r.get(k,0) for r in rows) for k in
            ("mt5_bar_reads","mt5_tick_history_reads","mt5_calculations","db_writes")}
    size=0
    for suffix in ("","-wal","-shm"):
        try:size+=runtime.store.path.with_name(runtime.store.path.name+suffix).stat().st_size
        except OSError:pass
    return {"samples":len(rows),"p50_ms":percentile(.5),"p95_ms":percentile(.95),
            "counts":totals,"database_bytes":size,"includes_comparisons":bool(runtime.comparisons)}
