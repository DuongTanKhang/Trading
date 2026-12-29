"""Style-specific research evidence and explicit demo approval."""
from collections import Counter
from statistics import mean, median
from .analysis_trace import stable_id
from .position_sizing import D
from .learning_engine import all_rows, replay, claim_holdout


def binding(scope, slot, symbol, cfg):
    base=stable_id("style-approval", scope, slot, symbol, cfg.get("active_style"),
        cfg.get("version"), cfg.get("style_version"), cfg.get("management_policy_version"),
        cfg.get("profile_binding"), cfg.get("cost_model"), cfg.get("risk_mode"), cfg.get("risk_value"))
    if cfg.get("scalp_variant"):
        base=stable_id(base,cfg["scalp_variant"],cfg.get("scalp_policy_version"),cfg.get("scalp_confirmation"))
    if cfg.get("research_entry_variant"):
        base=stable_id(base,"method-entry-research-1.0",cfg["research_entry_variant"])
    return base


def summarize(rows):
    rs=[float(D(r["net_pnl"])/D(r["initial_risk"])) for r in rows
        if r.get("net_pnl") is not None and r.get("initial_risk") and D(r["initial_risk"])>0]
    if not rs:return {"count":0,"net_expectancy_r":None}
    equity=peak=dd=0.0
    for r in rs:
        equity+=r;peak=max(peak,equity);dd=max(dd,peak-equity)
    wins=sum(x for x in rs if x>0);losses=-sum(x for x in rs if x<0)
    holds=sorted((r["closed_at"]-r["opened"])/1000 for r in rows if r.get("closed_at") and r.get("opened"))
    return {"count":len(rs),"net_expectancy_r":mean(rs),"realized_r":sum(rs),
            "profit_factor":wins/losses if losses else None,"drawdown_r":dd,
            "tail_loss_r":min(rs),"median_hold_seconds":median(holds) if holds else None,
            "p95_hold_seconds":holds[min(len(holds)-1,int(.95*len(holds)))] if holds else None,
            "net_pnl":str(sum((D(r["net_pnl"]) for r in rows if r.get("net_pnl") is not None),D(0))),
            "exit_reasons":dict(Counter(r.get("exit_reason","UNKNOWN") for r in rows)),
            "mae_observed":mean([r["mae_observed"] for r in rows if r.get("mae_observed") is not None])
                if any(r.get("mae_observed") is not None for r in rows) else None,
            "mfe_observed":mean([r["mfe_observed"] for r in rows if r.get("mfe_observed") is not None])
                if any(r.get("mfe_observed") is not None for r in rows) else None,
            "mean_cost_to_reward":mean([float(D(r["cost_to_reward"])) for r in rows if r.get("cost_to_reward") is not None])
                if any(r.get("cost_to_reward") is not None for r in rows) else None,
            "stress_additional_cost_r":{str(c):mean(rs)-c for c in (.1,.25,.5)}}


def insights(store,scope,slot,symbol):
    """Keep reconciled demo results separate from shadow and incomplete paths."""
    rows=all_rows(store,scope,slot,symbol,"closed")
    groups={}
    for r in rows:
        if not r.get("trading_style"):continue
        key=(r["trading_style"],r.get("mode"),r.get("version"),r.get("cost_basis"),r.get("data_quality"),
             r.get("scalp_variant") or "LEGACY",(r.get("entry_evidence") or {}).get("confirmation"),
             r.get("management_policy_version"),r.get("shadow_execution_version") or "LEGACY")
        groups.setdefault(key,[]).append(r)
    out=[]
    for key,part in groups.items():
        part.sort(key=lambda r:r.get("closed_at") or 0)
        setups=Counter(r.get("setup_timeframe","UNKNOWN") for r in part)
        out.append({"style":key[0],"mode":key[1],"version":key[2],"cost_basis":key[3],
                    "quality":key[4],"scalp_variant":key[5],"confirmation":key[6],
                    "shadow_execution_version":key[8],
                    "management_policy_version":key[7],"metrics":summarize(part),"setup_timeframes":dict(setups),
                    "entry_timeframes":dict(Counter(r.get("entry_timeframe","UNKNOWN") for r in part))})
    decisions=all_rows(store,scope,slot,symbol,"decision")
    rejected=Counter(r.get("reason","UNKNOWN") for r in decisions if r.get("trading_style"))
    return {"cohorts":out,"decision_reasons":dict(rejected)}


def evaluate_style(store, scope, slot, symbol, cfg):
    key=binding(scope,slot,symbol,cfg)
    rows=[r for r in all_rows(store,scope,slot,symbol,"closed")
          if r.get("style_binding")==key and r.get("mode")=="SHADOW"
          and r.get("data_quality")=="COMPLETE" and not r.get("gap")
          and r.get("net_pnl") is not None and r.get("initial_risk") and D(r["initial_risk"])>0]
    rows.sort(key=lambda r:(r.get("opened",0),r["id"]))
    eid=stable_id("style-evaluation",key,[r["id"] for r in rows])
    result={"id":eid,"binding":key,"style":cfg["active_style"],"count":len(rows),
            "status":"COLLECTING","metrics":summarize(rows),"protocol":"chronological-style-1",
            "cost_basis":(cfg.get("cost_model") or {}).get("demo_assumption") and "DEMO_SPREAD_ONLY" or "VERIFIED_COSTS",
            "folds":[],"causal_replay_passed":False}
    if len(rows)<150:return result
    from .validation_splits import chronological_folds
    from .trading_styles import get_style_policy
    span=rows[-1]["closed_at"]-rows[0]["opened"]
    embargo=min(max(0,span//100),get_style_policy(cfg["active_style"]).max_hold_seconds*1000)
    result.update(embargo_msc=embargo,variant_count=1)
    folds=chronological_folds(rows,embargo)
    if any(len(part)<30 for _,part in folds):return result
    hold=folds[2][1]
    if not claim_holdout(store,scope+":"+cfg["active_style"],slot,symbol,
                         min(r["opened"] for r in hold),max(r["closed_at"] for r in hold),eid):
        return {**result,"status":"HOLDOUT_ALREADY_USED"}
    ok=True
    for _,part in folds:
        for r in part:
            data=store.get(scope,slot,symbol,"replay",r.get("candidate_id",""))
            if not data or not replay(data,slot,symbol):ok=False
    result["folds"]=[{"name":name,"metrics":summarize(part)} for name,part in folds]
    result["causal_replay_passed"]=ok
    # Additional cost is an R-based sensitivity estimate, not a tick-level fill simulation.
    valid=all(summarize(p)["net_expectancy_r"] is not None and
              summarize(p)["stress_additional_cost_r"]["0.25"]>0 for _,p in folds[2:])
    development=folds[0][1]+folds[1][1]
    width=len(development)//3;walk=[]
    for i in (1,2):
        train=development[:i*width]
        end=max(r["closed_at"] for r in train)
        test=[r for r in development[i*width:(i+1)*width] if r["opened"]>end+embargo]
        if len(test)>=10:walk.append(summarize(test))
    result["walk_forward"]=walk
    walk_ok=len(walk)==2 and all(r["net_expectancy_r"]>.25 for r in walk)
    result["walk_forward_passed"]=walk_ok
    result["status"]="READY_FOR_REVIEW" if ok and valid and walk_ok else "REJECTED"
    return result
