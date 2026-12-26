"""Local-only test harness for the production SSE route with synthetic observations."""
import os
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app import main, signal_api
from app.price_reaction import Observation, Runtime
from app.reaction_adapter import ReactionAdapter
from app.strategy_zones import ReactionScope, SignalZone
from fastapi.responses import HTMLResponse
import uvicorn

SLOTS=("wyckoff","smc","elliott","hybrid")
SCOPES={s:ReactionScope(s,"synthetic","TEST","M1","bench-"+s,1,1) for s in SLOTS}
VIEWS={s:{**SCOPES[s].public(),"connected":True,"tick_fresh":True} for s in SLOTS}
main.managed_status=lambda slot,**kw:VIEWS[slot]
main.selection_stable=lambda *a:True
main.scoped_selection=lambda *a:None
main.demo_control_enabled=lambda:False
main.aligned=lambda *a:False
main.independent=lambda *a:False
main.can_start=lambda *a:False
signal_api.scope=lambda slot:("synthetic",VIEWS[slot])
signal_api.current=lambda *a,**kw:None


def produce():
    adapters={}
    for slot in SLOTS:
        a=ReactionAdapter()
        from app.price_reaction import ReactionEngine
        a.scope=SCOPES[slot]
        a.engine=ReactionEngine(a.scope,{"period":30,"confirm":3,"hold":12},.01,a.store)
        adapters[slot]=a
    for cycle in range(20):
        for slot,a in adapters.items():
            e,s=a.engine,a.scope
            now=int(time.time()*1000)
            z=SignalZone("bench-"+slot+"-"+str(cycle),"smc","FVG","BUY",100,102,
                "2025-01-01T00:00:00Z",now-1,("fixture",),"fixture",3,100,102,
                "0.3.0","reaction-1.0",{"period":30},{"median_range":10})
            rt=Runtime(z);e.zones[z.id]=rt;e._bar_interval=60000
            e._event(rt,"WATCHING",s,now-1,0,None,"ZONE_CREATED",[])
            for n,p in enumerate((101,106),1):
                time.sleep(.003)
                stamp=int(time.time()*1000)
                e.observe(Observation(s,now-1000,stamp,stamp,cycle*2+n,p,"bid",True,True,{}))
            a.publish({"chart_revision":1})
        time.sleep(.3)
    time.sleep(.5)


@main.app.get("/__reaction_benchmark",response_class=HTMLResponse)
def page():
    return """<!doctype html><meta charset=utf-8><title>Synthetic SSE benchmark</title>
    <h1>Synthetic reaction stream benchmark</h1><pre id="result">Waiting</pre>
    <script>
    window.samples=[];const seen=new Set();const s=new EventSource('/api/demo/stream');
    s.onopen=()=>fetch('/__reaction_start',{method:'POST'});
    s.onmessage=m=>{const d=JSON.parse(m.data);if(d.type!=='reaction_update'||!d.data)return;
      const events=d.snapshot?d.data.recent_events:d.data.events;
      for(const e of events||[]){if(e.phase!=='TRIGGERED'||seen.has(e.id)||!e.observed_at_msc)continue;
        seen.add(e.id);const received=Date.now(),worker=d.data.worker_published_at_ms,api=d.api_published_at_ms;
        requestAnimationFrame(()=>{window.samples.push({slot:d.slot,observed_to_worker:worker-e.observed_at_msc,
          worker_to_api:api-worker,api_to_browser:received-api,observed_to_paint:Date.now()-e.observed_at_msc});
          document.getElementById('result').textContent=window.samples.length+' events';});
      }
    };
    </script>"""


@main.app.post("/__reaction_start")
def start():
    threading.Thread(target=produce,daemon=True).start()
    return {"started":True}


if __name__=="__main__":
    sock=socket.socket()
    sock.bind(("127.0.0.1",0));sock.listen(128)
    print(sock.getsockname()[1],flush=True)
    uvicorn.Server(uvicorn.Config(main.app,log_level="error",lifespan="off")).run(sockets=[sock])
