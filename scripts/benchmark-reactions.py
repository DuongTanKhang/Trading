"""Four-process synthetic load test. Does not connect to MT5 or place orders."""
import argparse
import ctypes
import json
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.advanced import analyze_with_insight
from app.data import synthetic
from app.price_reaction import Observation, ReactionEngine
from app.reaction_replay import latency
from app.reaction_store import ReactionStore
from app.strategies import validate_params
from app.strategy_zones import ReactionScope


def peak_memory():
    if sys.platform != "win32":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[("cb",wintypes.DWORD),("PageFaultCount",wintypes.DWORD)]+[
            (n,ctypes.c_size_t) for n in ("PeakWorkingSetSize","WorkingSetSize","QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage","QuotaPeakNonPagedPoolUsage","QuotaNonPagedPoolUsage",
            "PagefileUsage","PeakPagefileUsage")]
    c=Counters();c.cb=ctypes.sizeof(c)
    current=ctypes.windll.kernel32.GetCurrentProcess
    current.restype=wintypes.HANDLE
    query=ctypes.windll.psapi.GetProcessMemoryInfo
    query.argtypes=(wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD)
    query.restype=wintypes.BOOL
    if not query(current(),ctypes.byref(c),c.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return c.PeakWorkingSetSize


def worker(args):
    slot,path,count,opening=args
    cpu=time.process_time();start=time.perf_counter()
    original=synthetic(300)
    end=datetime.fromtimestamp(opening/1000,timezone.utc)
    bars=[replace(b,time=(end-timedelta(hours=len(original)-i)).isoformat().replace("+00:00","Z"))
          for i,b in enumerate(original)]
    p=validate_params(slot,{})
    scope=ReactionScope(slot,"benchmark","SYNTHETIC","H1","benchmark-"+slot,1,1)
    e=ReactionEngine(scope,p,.00001,ReactionStore(Path(path)))
    a=analyze_with_insight(bars,slot,p)
    e.refresh_zones(bars,a,opening)
    planning=(time.perf_counter()-start)*1000
    visible=[r.zone for r in e.zones.values() if not r.zone.context.get("hidden")]
    z=visible[0] if visible else None
    base=(z.low+z.high)/2 if z else bars[-1].close
    amplitude=max(.00001,(z.high-z.low) if z else .0002)
    samples=[]
    for i in range(count):
        stamp=opening+100+i*250
        price=base+([0,.1,1,2,.2,-1][i%6])*amplitude
        t=time.perf_counter_ns()
        e.observe(Observation(scope,opening,stamp,stamp,i+1,price,"bid",True,True,{"tick_volume":1000}))
        samples.append((time.perf_counter_ns()-t)/1e6)
    return {"slot":slot,"visible_zones":len(visible),"planning_ms":round(planning,3),
            "worker_processing":latency(samples),"cpu_seconds":round(time.process_time()-cpu,3),
            "peak_working_set_mib":round(peak_memory()/1024**2,1)}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ticks",type=int,default=1000)
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    if not 1<=args.ticks<=100000:p.error("--ticks must be 1..100000")
    opening=int(time.time()*1000)
    start=time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp, ProcessPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(worker,[(s,str(Path(tmp)/"load.sqlite"),args.ticks,opening)
                                   for s in ("wyckoff","smc","elliott","hybrid")]))
    report={"source":"SYNTHETIC_FOUR_PROCESS","ticks_per_slot":args.ticks,
            "wall_seconds":round(time.perf_counter()-start,3),"slots":rows,
            "note":"Processing includes transition journal writes. Browser, SSE and MT5 latency are excluded."}
    text=json.dumps(report,indent=2)
    print(text)
    if args.output:args.output.write_text(text+"\n",encoding="utf-8")


if __name__=="__main__":main()
