"""Isolated fixture server for browser acceptance. Never connects to MT5."""
import runpy
import sys
import time
from pathlib import Path

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"backend"))
from app import main, signal_api, quad_market as market
from app.strategy_zones import ReactionScope
from fastapi.responses import JSONResponse
import socket
import uvicorn

fixture=runpy.run_path(str(root/"scripts/reaction-fixtures.py"))["fixtures"]()["TRIGGERED"]
now=int(time.time()*1000); opening=now//60000*60000
shift=opening-fixture["bars"][-1]["time"]
def shift_times(value):
    if isinstance(value,dict):return {k:shift_times(v) for k,v in value.items()}
    if isinstance(value,list):return [shift_times(v) for v in value]
    if isinstance(value,int) and value>1_000_000_000_000:return value+shift
    return value
bars=shift_times(fixture["bars"])
views={};charts={}
for slot in ("wyckoff","smc","elliott","hybrid"):
    s=ReactionScope(slot,"fixture","TEST-"+slot,"M1","fixture-"+slot,1,1)
    views[slot]={**s.public(),"connected":True,"tick_fresh":True,"storage_match":True,
                 "state":"READ_ONLY","account_mode":"REAL_READ_ONLY","requested":False,"start_ready":False,
                 "market_state":"LIVE","connection_state":"CONNECTED_MARKET_DATA"}
    snap=shift_times(fixture["snapshot"])
    snap.update(s.public());snap["chart_revision"]=opening
    market.write(slot,"reactions",{**snap,"account_key":"fixture","worker_published_at_ms":now})
    charts[slot]={**s.public(),"type":"snapshot","sequence":1,"chart_revision":opening,
                  "closed_bars":[{**b,"tick_volume":100,"real_volume":0} for b in bars[:-1]],
                  "forming_bar":{**bars[-1],"tick_volume":100,"real_volume":0},
                  "tick":{"bid":106,"ask":106.1,"last":106,"source_time_msc":now,"received_at_msc":now},
                  "digits":2,"point":.01,"price_basis":"bid","max_tick_age_sec":300,
                  "market_state":"LIVE","time_basis":"verified","events":[],
                  "expected_bar_close_time_msc":opening+60000,"worker_published_at_ms":now}

main.managed_status=lambda slot,**kw:views[slot]
main.selection_stable=lambda *a:True
main.scoped_selection=lambda slot:{"generation":1,"state":"applied"}
main.demo_control_enabled=lambda:False
main.aligned=lambda *a:False
main.independent=lambda *a:False
signal_api.scope=lambda slot:("fixture",views[slot])
signal_api.current=lambda *a,**kw:None
market.chart_snapshot=lambda slot:charts[slot]
def stream(slot,previous):
    return (charts[slot],1) if previous is None else (None,previous)
market.stream_update=stream

@main.app.middleware("http")
async def isolated(request,call_next):
    path=request.url.path
    if request.method=="GET" and path in ("/api/datasets","/api/backtests"):
        return JSONResponse([])
    if request.method=="GET" and path=="/health":
        return JSONResponse({"status":"ok","database":"fixture"})
    return await call_next(request)

if __name__=="__main__":
    # The production Next build rewrites /backend to port 8000.
    sock=socket.socket();sock.bind(("127.0.0.1",8000));sock.listen(128)
    print(sock.getsockname()[1],flush=True)
    uvicorn.Server(uvicorn.Config(main.app,log_level="error",lifespan="off")).run(sockets=[sock])
