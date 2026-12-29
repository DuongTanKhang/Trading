"""Chronological comparison of recorded shadow outcomes and causal entry replay."""
from dataclasses import asdict
from statistics import mean
import json, time
from .analysis_trace import stable_id
from .position_sizing import D
from .strategy_zones import SignalZone
from .mtf_market import KnownBar
from .data import Candle
from .entry_engine import scan

MIN_PAIRS=150

def all_rows(store,scope,slot,symbol,kind):
    out=[];cursor=0
    while True:
        page=store.page(scope,slot,symbol,kind,200,cursor)
        out.extend(page["rows"]);cursor=page["next_cursor"]
        if cursor is None:return out

def eligible_rows(store,scope,slot,symbol,version):
    return [r for r in all_rows(store,scope,slot,symbol,"closed")
            if r.get("version")==version and r.get("mode")=="SHADOW" and
            r.get("data_quality")=="COMPLETE" and r.get("bot_owned") and not r.get("gap")
            and r.get("net_pnl") is not None and r.get("initial_risk") and D(r["initial_risk"])>0]

def capture(store,scope,slot,symbol,candidate,zone,reaction,frames,config,now,bid,ask):
    # Save the precise causal inputs only when a candidate is emitted.
    keep=300 if config.get("research_entry_variant") else 100 if config.get("scalp_variant") else max(12,int(config.get("_lookback",3))+2)
    packed={}
    for tf,frame in frames.items():
        if frame.get("state")=="READY":
            packed[tf]={"state":"READY","bars":[asdict(b) for b in frame["bars"][-keep:]]}
    data={"candidate_id":candidate.id,"zone":asdict(zone),"reaction":reaction,"frames":packed,
          "config":config,"now":now,"bid":bid,"ask":ask}
    store.append(scope,slot,symbol,"replay",candidate.id,data)

def replay(data,slot,symbol):
    try:
        zone=SignalZone(**data["zone"])
        frames={}
        for tf,f in data["frames"].items():
            bars=[]
            for b in f["bars"]:
                bars.append(KnownBar(b["timeframe"],b["opened_at_msc"],b["closed_at_msc"],
                                     b["available_at_msc"],Candle(**b["candle"]),b.get("raw_time_msc"),
                                     b.get("normalized_time_msc"),b.get("source_session"),
                                     b.get("verification_status","UNVERIFIED")))
            frames[tf]={"state":"READY","bars":tuple(bars)}
        if data["config"].get("research_entry_variant"):
            from .method_entries import MethodSetup
            from .method_runtime import confirmed_choice
            cfg=data["config"]
            setup=MethodSetup(**cfg["research_setup"])
            for tf in ("M1","M3","M5","M15","M30","H1"):
                choice,_=confirmed_choice(setup,tf,frames.get(tf,{}),data["now"],data["bid"],data["ask"],
                                          symbol,"","",setup.timeframe,{})
                if choice and choice[0].id==data["candidate_id"]:return True
            return False
        rows=scan(slot=slot,symbol=symbol,zone=zone,reaction=data["reaction"],frames=frames,
                  config=data["config"],now=data["now"],bid=data["bid"],ask=data["ask"])
        return any(r["candidate"] and r["candidate"].id==data["candidate_id"] for r in rows)
    except (KeyError,ValueError,TypeError,ArithmeticError):return False

def metrics(rows):
    values=[float(D(r["net_pnl"])/D(r["initial_risk"])) for r in rows]
    equity=peak=drawdown=0.
    for x in values:
        equity+=x;peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
    avg=mean(values) if values else None
    return {"count":len(values),"net_expectancy_r":avg,"drawdown_r":drawdown,
            "dispersion_r":(mean((x-avg)**2 for x in values)**.5 if values else None),
            "additional_cost_stress_r":{str(cost):avg-cost if avg is not None else None for cost in (.1,.25)}}

def claim_holdout(store,scope,slot,symbol,start,end,eid):
    group=[scope,slot,symbol]
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        for row in c.execute("SELECT dataset,evaluation FROM holdouts"):
            prior=json.loads(row[0])
            if prior[0]==group and start<prior[2] and end>prior[1] and row[1]!=eid:
                return False
        c.execute("INSERT OR IGNORE INTO holdouts VALUES(?,?)",
                  (json.dumps([group,start,end]),eid))
    return True

def evaluate(store,scope,slot,symbol,proposal):
    from .strategy_versions import params_for
    baseline,challenger=proposal["baseline"],proposal["candidate"]
    params_for(store,scope,slot,symbol,challenger)
    a=eligible_rows(store,scope,slot,symbol,baseline)
    b=eligible_rows(store,scope,slot,symbol,challenger)
    # One outcome per setup and version; both must cover the same setup.
    ma={(r["setup_id"],r.get("cohort")):r for r in a if r.get("cohort")}
    mb={(r["setup_id"],r.get("cohort")):r for r in b if r.get("cohort")}
    pairs=sorted(((ma[k],mb[k]) for k in ma.keys() & mb.keys()),
                 key=lambda p:max(p[0]["opened"],p[1]["opened"]))
    # Never pool different cost/risk/context cohorts.
    from collections import Counter
    if pairs:
        cohort=Counter(p[0]["cohort"] for p in pairs).most_common(1)[0][0]
        pairs=[p for p in pairs if p[0]["cohort"]==cohort]
    eid=stable_id("evaluation",proposal["id"],[p[0]["id"]+p[1]["id"] for p in pairs])
    report={"id":eid,"proposal_id":proposal["id"],"pair_count":len(pairs),"status":"COLLECTING",
            "enough_samples":len(pairs)>=MIN_PAIRS,"causal_replay_passed":False,"holdout_passed":False,
            "shadow_passed":False,"risk_constraints_unchanged":True,"no_unresolved_data_quality_issue":True,
            "baseline_comparison_completed":False,"walk_forward_passed":False,"walk_forward":[],
            "folds":[],"protocol":"paired-shadow-1",
            "coverage":{"baseline":len(a),"challenger":len(b)}}
    if len(pairs)<MIN_PAIRS:return report
    n=len(pairs);bounds=[0,n*2//5,n*3//5,n*4//5,n]
    folds=[]
    previous_end=0
    for name,left,right in zip(("development","validation","holdout","forward_shadow"),bounds,bounds[1:]):
        part=[p for p in pairs[left:right] if min(p[0]["opened"],p[1]["opened"])>previous_end]
        if not part: return report
        previous_end=max(max(p[0]["closed_at"],p[1]["closed_at"]) for p in part)
        folds.append((name,part))
    if any(len(p)<30 for _,p in folds):return report
    hold=folds[2][1]
    start=min(min(p[0]["opened"],p[1]["opened"]) for p in hold)
    end=max(max(p[0]["closed_at"],p[1]["closed_at"]) for p in hold)
    if not claim_holdout(store,scope,slot,symbol,start,end,eid):
        return {**report,"status":"HOLDOUT_ALREADY_USED"}
    replay_ok=True
    for _,part in folds:
        for pair in part:
            for trade in pair:
                data=store.get(scope,slot,symbol,"replay",trade["candidate_id"])
                if not data or not replay(data,slot,symbol):replay_ok=False
    for name,part in folds:
        report["folds"].append({"name":name,"baseline":metrics([p[0] for p in part]),
                                 "challenger":metrics([p[1] for p in part])})
    def passes(f):
        x,y=f["baseline"],f["challenger"]
        return (y["net_expectancy_r"]>0 and y["net_expectancy_r"]>=x["net_expectancy_r"]
                and y["drawdown_r"]<=x["drawdown_r"])
    development=folds[0][1]+folds[1][1]
    width=len(development)//3
    for i in (1,2):
        train_end=max(max(p[0]["closed_at"],p[1]["closed_at"]) for p in development[:i*width])
        test=[p for p in development[i*width:(i+1)*width]
              if min(p[0]["opened"],p[1]["opened"])>train_end]
        if len(test)<10:continue
        report["walk_forward"].append({"train_count":i*width,"baseline":metrics([p[0] for p in test]),
                                       "challenger":metrics([p[1] for p in test])})
    walk_ok=len(report["walk_forward"])==2 and all(passes(f) for f in report["walk_forward"])
    report.update(causal_replay_passed=replay_ok,holdout_passed=passes(report["folds"][2]),
                  shadow_passed=passes(report["folds"][3]),
                  walk_forward_passed=walk_ok,
                  baseline_comparison_completed=True)
    report["status"]="READY_FOR_REVIEW" if all(report[k] for k in (
        "enough_samples","causal_replay_passed","holdout_passed","shadow_passed",
        "risk_constraints_unchanged","no_unresolved_data_quality_issue","baseline_comparison_completed",
        "walk_forward_passed")) else "REJECTED"
    return report
