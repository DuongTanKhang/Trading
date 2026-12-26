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
    ipc=[];end_to_end=[];http=[];types={};size=0;first=None
    with urllib.request.urlopen("http://127.0.0.1:3100/backend/api/demo/stream",timeout=8) as response:
        if response.status!=200 or "text/event-stream" not in response.headers.get("Content-Type",""):
            raise RuntimeError("SSE rewrite unavailable")
        while time.perf_counter()-started<args.seconds:
            line=response.readline()
            size+=len(line)
            if not line:raise RuntimeError("SSE ended early")
            if not line.startswith(b"data: "):continue
            if first is None:first=round((time.perf_counter()-started)*1000,1)
            data=json.loads(line[6:])
            kind=data.get("type")
            types[kind]=types.get(kind,0)+1
            now=time.time()*1000
            if kind not in ("tick","forming_bar","closed_bar"):continue
            published=data.get("published_at_ms")
            worker=data.get("worker_published_at_ms")
            received=(data.get("tick") or {}).get("received_at_msc")
            if published and worker and published>=worker:ipc.append(published-worker)
            if published and now>=published:http.append(now-published)
            if received and now>=received:end_to_end.append(now-received)
    print(json.dumps({"first_event_ms":first,"bytes":size,"types":types,
          "worker_publish_to_api":summary(ipc),"api_to_http_client":summary(http),
          "worker_receive_to_http_client":summary(end_to_end),
          "note":"HTTP client timing is not browser rendering or broker tick latency"},indent=2))


if __name__=="__main__":main()
