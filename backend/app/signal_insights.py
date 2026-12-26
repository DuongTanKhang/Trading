"""Presentation of causal strategy decisions. Signals never authorize execution."""
from datetime import datetime, timedelta
from .advanced import VERSION
from .analysis_trace import stable_id

METHODS={
 "wyckoff":("Range sweeps with relative tick activity, followed by a closed-price SOS or SOW.",
            ["Tick volume represents broker feed activity, not total market volume.",
             "Patterns are candidates and cannot establish institutional intent."]),
 "smc":("Confirmed range sweep followed by a matching FVG, displacement and a close beyond the level.",
        ["BOS, CHoCH and order blocks provide context and are not required by the entry rule.",
         "Price action cannot establish institutional order flow."]),
 "elliott":("Strict six-pivot impulse and simple ABC correction candidates, using confirmed pivots.",
            ["Pivots are known only after the configured right-side bars close.",
             "Alternate counts may exist. Diagonals and triangles are not supported."]),
 "hybrid":("At least two method targets must agree, with no opposing target.",
           ["Votes are rule agreement, not probability or expected return.",
            "All three methods use the Hybrid parameter set and the same closed bars."])
}
DIRECTIONS={1:"BUY",-1:"SELL",0:"WAIT"}
BIASES={1:"Bullish",-1:"Bearish",0:"Neutral"}

def close_time(bar_time, next_time, seconds):
    if not seconds or not next_time:return None
    try:
        a=datetime.fromisoformat(bar_time.replace("Z","+00:00"))
        b=datetime.fromisoformat(next_time.replace("Z","+00:00"))
        return next_time if (b-a).total_seconds()==seconds else None
    except (TypeError,ValueError):return None

def explain(row,strategy,params,close_times=None):
    method,caveats=METHODS[strategy]
    close_times=close_times or {}
    evidence=[{**e,"confirmed_at":close_times.get(e["time"])} for e in row["evidence"]]
    pivots=[{**p,"confirmed_at":close_times.get(p["confirmed_bar_time"])} for p in row.get("pivots",[])]
    return {"summary":row["summary"],"setup_stage":row["setup_stage"],"methodology":method,
            "conditions":row["conditions"],"evidence":evidence,"levels":row["levels"],
            "missing_conditions":[c["label"] for c in row["conditions"] if c["required_for_signal"] and c["status"]!="PASS"],
            "caveats":caveats,"params":params,"votes":row.get("votes",[]),"pivots":pivots}

def build(result,bars,*,slot,account_key,symbol,timeframe,params,seconds,forming_time=None,new_bar=False):
    context={"slot":slot,"strategy":slot,"strategy_version":VERSION,"symbol":symbol,"timeframe":timeframe}
    records=[];active=None
    close_times={b.time:close_time(b.time,bars[i+1].time if i+1<len(bars) else forming_time,seconds)
                 for i,b in enumerate(bars)}
    for i,(bar,row) in enumerate(zip(bars,result.decisions)):
        target=row["target"];previous=row["previous_target"]
        if target!=previous:
            if active:
                end=row.get("termination") or "INVALIDATED"
                active["signal"].update(lifecycle=end,ended_bar_time=bar.time,
                    invalidation_reason=row.get("termination_reason",row["summary"]) if row.get("termination") else "Engine target changed")
                active=None
            if target:
                next_time=bars[i+1].time if i+1<len(bars) else forming_time
                sid=stable_id("signal",account_key,slot,VERSION,params,symbol,timeframe,bar.time,target)
                sig={"id":sid,"direction":DIRECTIONS[target],"target":target,"lifecycle":"ACTIVE",
                     "confirmed_bar_time":bar.time,"confirmed_at":close_time(bar.time,next_time,seconds),
                     "reference_price":bar.close,"trigger":row.get("trigger"),
                     "ended_bar_time":None,"invalidation_reason":None}
                analysis_id=stable_id("analysis",account_key,slot,VERSION,params,symbol,timeframe,bar.time)
                origin="OBSERVED" if new_bar and i==len(bars)-1 else "HISTORICAL_RECONSTRUCTION"
                active={**context,"analysis_id":analysis_id,"bar_time":bar.time,"origin":origin,
                        "signal":sig,"insight":explain(row,slot,params,close_times)}
                records.append(active)
    if not result.decisions:return None,[]
    last=result.decisions[-1];target=last["target"]
    if target and active:
        signal=dict(active["signal"])
        if new_bar and signal["confirmed_bar_time"]==bars[-1].time:signal["lifecycle"]="NEW"
        insight=dict(active["insight"])
        insight["current_conditions"]=last["conditions"]
        insight["current_summary"]=last["summary"]
    else:
        signal={"id":None,"direction":"WAIT","target":0,"lifecycle":last.get("termination") or "NONE",
                "confirmed_bar_time":None,"confirmed_at":None,"reference_price":None,"trigger":None,
                "ended_bar_time":bars[-1].time if last.get("termination") else None,
                "invalidation_reason":last.get("termination_reason",last["summary"]) if last.get("termination") else None}
        insight=explain(last,slot,params,close_times)
    aid=stable_id("analysis",account_key,slot,VERSION,params,symbol,timeframe,bars[-1].time)
    return {**context,"analysis_id":aid,"bar_time":bars[-1].time,"signal":signal,"insight":insight,
            "market_bias":BIASES.get(last.get("bias",target),"Neutral")},records

def unavailable(slot,symbol,timeframe,reason):
    return {"slot":slot,"strategy":slot,"strategy_version":VERSION,"symbol":symbol,"timeframe":timeframe,
      "analysis_id":None,"bar_time":None,"market_bias":"Neutral","unavailable":True,
      "signal":{"id":None,"direction":"WAIT","target":0,"lifecycle":"NONE","confirmed_bar_time":None,
                "confirmed_at":None,"reference_price":None,"trigger":None,"invalidation_reason":None},
      "insight":{"summary":reason,"setup_stage":"Unavailable","methodology":METHODS[slot][0],
                 "conditions":[],"evidence":[],"levels":[],"missing_conditions":[],"votes":[],
                 "pivots":[],"params":{},"caveats":METHODS[slot][1]}}

class SignalStore:
    def __init__(self,path):
        import sqlite3
        self.path=path
        self.sqlite=sqlite3
    def connect(self):
        c=self.sqlite.connect(self.path,timeout=5)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS signal_records (
          id TEXT PRIMARY KEY, account_key TEXT NOT NULL, slot TEXT NOT NULL, symbol TEXT NOT NULL,
          timeframe TEXT NOT NULL, confirmed TEXT NOT NULL, lifecycle TEXT NOT NULL, payload TEXT NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS signal_scope ON signal_records(account_key,slot,symbol,timeframe,confirmed)")
        return c
    def save(self,key,slot,symbol,tf,records):
        import json
        c=self.connect()
        try:
            with c:
                for r in records:
                    sig=r["signal"];payload=__import__("json").dumps(r,allow_nan=False)
                    c.execute("INSERT OR IGNORE INTO signal_records VALUES (?,?,?,?,?,?,?,?)",
                        (sig["id"],key,slot,symbol,tf,sig["confirmed_bar_time"],sig["lifecycle"],payload))
                    if sig["lifecycle"] in ("EXPIRED","INVALIDATED"):
                        existing=c.execute("SELECT payload FROM signal_records WHERE id=? AND lifecycle='ACTIVE'",
                                           (sig["id"],)).fetchone()
                        if existing:
                            # Preserve the insight originally recorded at confirmation across reconnects.
                            saved=__import__("json").loads(existing[0])
                            saved["signal"].update({k:sig.get(k) for k in
                                ("lifecycle","ended_bar_time","invalidation_reason")})
                            c.execute("UPDATE signal_records SET lifecycle=?,payload=? WHERE id=? AND lifecycle='ACTIVE'",
                                      (sig["lifecycle"],__import__("json").dumps(saved,allow_nan=False),sig["id"]))
                c.execute("""DELETE FROM signal_records WHERE id IN (
                  SELECT id FROM signal_records WHERE account_key=? AND slot=? AND symbol=? AND timeframe=?
                  ORDER BY confirmed DESC,id DESC LIMIT -1 OFFSET 500)""",(key,slot,symbol,tf))
        finally:c.close()
    def page(self,key,slot,symbol,tf,limit=50,cursor=0):
        import json
        c=self.connect()
        try:
            rows=c.execute("""SELECT payload FROM signal_records WHERE account_key=? AND slot=? AND symbol=? AND timeframe=?
                ORDER BY confirmed DESC,id DESC LIMIT ? OFFSET ?""",(key,slot,symbol,tf,limit+1,cursor)).fetchall()
            return {"rows":[json.loads(r[0]) for r in rows[:limit]],"next_cursor":cursor+limit if len(rows)>limit else None}
        finally:c.close()
    def get(self,key,slot,symbol,tf,sid):
        import json
        c=self.connect()
        try:
            row=c.execute("SELECT payload FROM signal_records WHERE id=? AND account_key=? AND slot=? AND symbol=? AND timeframe=?",
                          (sid,key,slot,symbol,tf)).fetchone()
            return json.loads(row[0]) if row else None
        finally:c.close()
