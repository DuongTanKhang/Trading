"""Automatic, evidence-linked observations from reconciled bot-owned demo trades."""
from collections import Counter, defaultdict
from statistics import mean

from .analysis_trace import stable_id
from .position_sizing import D


def lesson(trade, review):
    if trade.get("mode")!="DEMO" or not trade.get("bot_owned") or not trade.get("trading_style"):
        return None
    findings=[f for f in review.get("findings",[]) if f.get("code") not in ("UNKNOWN","MISSING_TICK_PATH")]
    return {"id":stable_id("demo-lesson-1",trade["id"]),"trade_id":trade["id"],
            "style":trade["trading_style"],"version":trade.get("version"),
            "style_version":trade.get("style_version"),"management_version":trade.get("management_policy_version"),
            "scalp_variant":trade.get("scalp_variant") or "LEGACY",
            "confirmation":(trade.get("entry_evidence") or {}).get("confirmation"),
            "cost_basis":trade.get("cost_basis"),"setup_timeframe":trade.get("setup_timeframe"),
            "closed_at":trade.get("closed_at"),"exit_reason":trade.get("exit_reason"),
            "net_pnl":trade.get("net_pnl"),"realized_r":review.get("realized_r"),
            "data_quality":trade.get("data_quality","UNKNOWN"),"path_incomplete":bool(trade.get("gap")),
            "findings":findings,"source":"RECONCILED_DEMO","automatic":True}


def record(store,scope,slot,symbol,trade,review):
    note=lesson(trade,review)
    if note:store.append(scope,slot,symbol,"demo-lesson",note["id"],note)


def report(store,scope,slot,symbol):
    from .learning_engine import all_rows
    from .trade_review import review
    notes=[]
    for trade in all_rows(store,scope,slot,symbol,"closed"):
        if trade.get("mode")=="DEMO" and trade.get("bot_owned") and trade.get("trading_style"):
            note=lesson(trade,review(trade,exit_reason=trade.get("exit_reason","UNKNOWN")))
            if note:notes.append(note)
    notes.sort(key=lambda n:n.get("closed_at") or 0,reverse=True)
    groups=defaultdict(list)
    for n in notes:
        key=tuple(n.get(k) for k in ("style","version","style_version","management_version","cost_basis","data_quality",
                                    "scalp_variant","confirmation"))
        groups[key].append(n)
    cohorts=[]
    for key,part in groups.items():
        values=[float(D(n["realized_r"])) for n in part if n.get("realized_r") is not None]
        patterns=Counter(code for n in part for code in {f["code"] for f in n["findings"]})
        observations=[]
        for code,count in patterns.most_common():
            present=[];other=[]
            for n in part:
                if n.get("realized_r") is None:continue
                target=present if any(f["code"]==code for f in n["findings"]) else other
                target.append(float(D(n["realized_r"])))
            observations.append({"code":code,"count":count,"review_suggested":count>=3,
                "r_samples_observed":len(present),"mean_r_observed":mean(present) if present else None,
                "r_samples_other":len(other),"mean_r_other":mean(other) if other else None})
        cohorts.append({"style":key[0],"version":key[1],"style_version":key[2],"management_version":key[3],
                        "scalp_variant":key[6],"confirmation":key[7],
                        "cost_basis":key[4],"quality":key[5],"count":len(part),"r_samples":len(values),
                        "mean_r":mean(values) if values else None,"wins":sum(x>0 for x in values),
                        "losses":sum(x<0 for x in values),
                        "exit_reasons":dict(Counter(n.get("exit_reason") or "UNKNOWN" for n in part)),
                        "observations":observations})
    return {"count":len(notes),"cohorts":cohorts,"recent":notes[:30],
            "policy":"OBSERVE_AND_REPORT","notes_limit":30}
