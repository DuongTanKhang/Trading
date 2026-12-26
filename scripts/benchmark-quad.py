"""Read-only local SSE benchmark. Stale-feed measurements cannot validate broker latency."""
import argparse
import json
import math
import statistics
import time
import urllib.request


def summary(values):
    if not values:return None
    values=sorted(values)
    return {"n":len(values),"p50_ms":round(statistics.median(values),1),
            "p95_ms":round(values[math.ceil(.95*len(values))-1],1),"max_ms":round(values[-1],1)}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--seconds",type=int,default=20)
    args=parser.parse_args()
    if not 5<=args.seconds<=300:parser.error("seconds must be between 5 and 300")
    started=time.perf_counter()
    samples={k:{"worker_processing":[],"worker_to_api":[],"api_to_client":[],"worker_to_client":[]} for k in ("new_tick","other_market")}
    types={};size=0;first=None;last={};clock_mismatch=0
    with urllib.request.urlopen("http://127.0.0.1:3100/backend/api/demo/stream",timeout=8) as response:
        if response.status!=200 or "text/event-stream" not in response.headers.get("Content-Type",""):
            raise RuntimeError("SSE rewrite unavailable")
        while time.perf_counter()-started<args.seconds:
            line=response.readline();size+=len(line)
            if not line:raise RuntimeError("SSE ended early")
            if not line.startswith(b"data: "):continue
            if first is None:first=round((time.perf_counter()-started)*1000,1)
            data=json.loads(line[6:]);kind=data.get("type")
            types[kind]=types.get(kind,0)+1
            if kind not in ("snapshot","tick","forming_bar","closed_bar","market_heartbeat"):continue
            tick=data.get("tick") or {}
            identity=(data.get("stream_id"),data.get("generation"),tick.get("source_time_msc"),tick.get("bid"),tick.get("ask"),tick.get("last"))
            slot=data.get("slot")
            is_new=bool(data.get("new_tick") and slot in last and identity!=last[slot])
            last[slot]=identity
            group=samples["new_tick" if is_new else "other_market"]
            received=tick.get("received_at_msc");worker=data.get("worker_published_at_ms")
            api=data.get("api_published_at_ms");client=time.time()*1000
            for name,begin,end in (("worker_processing",received,worker),("worker_to_api",worker,api),
                                   ("api_to_client",api,client),("worker_to_client",received,client)):
                if begin is None or end is None:continue
                if end<begin:clock_mismatch+=1
                else:group[name].append(end-begin)
    print(json.dumps({"first_event_ms":first,"bytes":size,"types":types,"clock_mismatch":clock_mismatch,
          "timings":{k:{n:summary(v) for n,v in values.items()} for k,values in samples.items()},
          "note":"Only changed source quotes marked new_tick count as new ticks. Other market messages include heartbeats. Client timing depends on clock synchronization."},indent=2))


if __name__=="__main__":main()
