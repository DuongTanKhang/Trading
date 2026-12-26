"""Causal decision records emitted while the strategy evaluates each closed bar."""
from dataclasses import asdict
import hashlib
import json

def stable_id(*parts):
    return hashlib.sha256(json.dumps(parts,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()[:24]

class AnalysisTrace:
    def __init__(self):
        self.rows=[]
        self.by_bar={}
        self.row=None
        self.index=-1

    def begin(self,index,bar):
        self.index=index
        self.row={"bar_time":bar.time,"conditions":[],"evidence":[],"levels":[],"votes":[],
                  "setup_stage":"Scanning","summary":None,"trigger":None,"termination":None}
        self.by_bar[index]=[]

    def event(self,event):
        d=asdict(event)
        eid=stable_id("event",d["time"],d["kind"],d["direction"],d["price"],d["occurred_at"])
        d={"id":eid,**d}
        self.by_bar[self.index].append(d)
        self.attach(d)
        return eid

    def attach(self,event):
        if not any(x["id"]==event["id"] for x in self.row["evidence"]):
            self.row["evidence"].append(event)
            if event.get("zone_low") is not None and event.get("zone_high") is not None:
                self.level(event["kind"],event["zone_low"],event["zone_high"],event["time"])

    def link(self,*indices,kinds=None):
        for i in indices:
            for e in self.by_bar.get(i,[]):
                if kinds is None or e["kind"] in kinds:self.attach(e)

    def link_conditions(self,index,ids):
        if not 0<=index<len(self.rows):return
        for c in self.rows[index]["conditions"]:
            if c["id"] in ids and not any(x["id"]==c["id"] and x["confirmed_bar_time"]==c["confirmed_bar_time"] for x in self.row["conditions"]):
                self.row["conditions"].append(c)

    def level(self,label,low,high=None,time=None):
        item={"label":label,"low":low,"high":high,"confirmed_bar_time":time}
        if item not in self.row["levels"]:self.row["levels"].append(item)

    def check(self,id,label,status,*,required=True,observed=None,threshold=None,links=(),event_kinds=None):
        if isinstance(status,bool):status="PASS" if status else "FAIL"
        ids=[]
        for i in links:
            for e in self.by_bar.get(i,[]):
                if event_kinds is None or e["kind"] in event_kinds:
                    self.attach(e);ids.append(e["id"])
        self.row["conditions"].append({"id":id,"label":label,"status":status,
            "required_for_signal":required,"observed":observed or {},"threshold":threshold or {},
            "evidence_event_ids":ids,"confirmed_bar_time":self.row["bar_time"]})

    def bind(self,id,kinds):
        for c in reversed(self.row["conditions"]):
            if c["id"]==id:
                for e in self.by_bar.get(self.index,[]):
                    if e["kind"] in kinds and e["id"] not in c["evidence_event_ids"]:
                        self.attach(e);c["evidence_event_ids"].append(e["id"])
                break

    def note(self,stage=None,summary=None,trigger=None,termination=None):
        if termination is not None:self.row["termination_reason"]=summary
        for k,v in (("setup_stage",stage),("summary",summary),("trigger",trigger),("termination",termination)):
            if v is not None:self.row[k]=v

    def finish(self,target,previous):
        self.row.update(target=target,previous_target=previous)
        if not self.row["summary"]:
            self.row["summary"]=("Target remains active from a confirmed setup" if target else
                                 "No qualifying setup confirmed on this closed bar")
        self.rows.append(self.row)

def check_impulse(q,record=None):
    """Shared strict impulse predicates used by the engine and its trace."""
    if len(q)!=6 or any(a.kind==b.kind for a,b in zip(q,q[1:])):
        if record:record("elliott.alternation","Six alternating extrema",False,observed={"pivots":len(q)})
        return 0
    d=q[1].kind;v=[x.price*d for x in q]
    w1,w3,w5=v[1]-v[0],v[3]-v[2],v[5]-v[4]
    rules=[
      ("legs","Impulse legs advance",w1>0 and w3>0 and w5>0,{"w1":w1,"w3":w3,"w5":w5},{}),
      ("overlap","Wave 2 and 4 respect impulse ordering",v[0]<v[2]<v[1]<v[4]<v[3],{"normalized_pivots":v},{}),
      ("extension","Wave 5 exceeds wave 3",v[5]>v[3],{"wave5":v[5],"wave3":v[3]},{}),
      ("wave3","Wave 3 is not the shortest",w3>=min(w1,w5),{"w3":w3},{"minimum":min(w1,w5)})]
    if record:
        record("elliott.alternation","Six alternating extrema",True,observed={"pivots":len(q)})
        for key,label,ok,observed,threshold in rules:
            record("elliott."+key,label,ok,observed=observed,threshold=threshold)
    return d if all(x[2] for x in rules) else 0
