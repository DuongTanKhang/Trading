"""Generate synthetic, explicitly labelled lifecycle snapshots for visual acceptance."""
import json
import math
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.price_reaction import Observation, ReactionEngine, Runtime
from app.reaction_store import ReactionStore
from app.strategy_zones import ReactionScope, SignalZone


def fixtures():
    opening=1735689600000
    bars=[]
    for i in range(40):
        o=104+2*math.sin(i/4)
        c=104+2*math.sin((i+1)/4)
        bars.append({"time":opening-(40-i)*60000,"open":o,"close":c,
                     "high":max(o,c)+.6,"low":min(o,c)-.6})
    output={}
    with tempfile.TemporaryDirectory() as tmp:
        for phase in ("WATCHING","TESTING","TRIGGERED","CONFIRMED","INVALIDATED",
                      "EXPIRED","SUPERSEDED","INTERRUPTED"):
            s=ReactionScope("smc","fixture","DEMO","M1","fixture-"+phase,1,1)
            e=ReactionEngine(s,{"period":30,"confirm":3,"hold":12},.01,
                             ReactionStore(Path(tmp)/(phase+".sqlite")))
            known=datetime.fromtimestamp((opening-420000)/1000,timezone.utc).isoformat()
            z=SignalZone("fixture-zone","smc","FVG","BUY",100,102,known,
                         opening-360000,("fixture",),"fixture",3,100,102,"0.3.0","reaction-1.0",
                         {"period":30},{"median_range":10,"median_tick_volume":100})
            rt=Runtime(z);e.zones[z.id]=rt;e._bar_interval=60000
            e._event(rt,"WATCHING",s,opening-360000,0,None,"ZONE_CREATED",[])
            prices=[104]
            if phase!="WATCHING":prices += [101]
            if phase not in ("WATCHING","TESTING"):prices += [106]
            if phase=="INVALIDATED":prices += [102]
            for n,p in enumerate(prices,1):
                e.observe(Observation(s,opening,opening+n*100,opening+n*100,n,p,"bid",True,True,
                                      {"tick_volume":100}))
            if phase in ("CONFIRMED","EXPIRED"):
                e.reconcile_closed_bar({"time":opening,"close":106},opening+60000)
            if phase=="EXPIRED":
                for n in (1,2):
                    e.reconcile_closed_bar({"time":opening+n*60000,"close":106},opening+(n+1)*60000)
            if phase=="SUPERSEDED":
                e._event(rt,"SUPERSEDED",s,opening+500,opening,106,"STRUCTURE_CHANGED",[])
                del e.zones[z.id]
            if phase=="INTERRUPTED":
                e.suspend(opening+500,"OBSERVATION_GAP")
            forming={"time":opening,"open":104,"high":max([104]+prices),"low":min([104]+prices),
                     "close":prices[-1]}
            chart=bars+[forming]
            if phase in ("CONFIRMED","EXPIRED"):
                forming["close"]=106;forming["high"]=max(forming["high"],106)
                extra=3 if phase=="EXPIRED" else 1
                for i in range(1,extra+1):
                    chart.append({"time":opening+i*60000,"open":106,"high":106.4,"low":105.6,"close":106})
            output[phase]={"snapshot":e.snapshot(opening),"bars":chart}
    return output


if __name__=="__main__":
    print(json.dumps(fixtures(),allow_nan=False))
