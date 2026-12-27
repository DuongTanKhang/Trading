"""Version registry. Approval records never change risk limits or activate execution."""
from .analysis_trace import stable_id

BASE="mtf-entry-1.0"
DEFAULT_PARAMS={"lookback":3}

def version_id(slot,baseline,params,scope=None,symbol=None):
    return "bot-"+stable_id("version",scope,slot,symbol,baseline,params)[:16]

def params_for(store,scope,slot,symbol,version):
    if version==BASE:return dict(DEFAULT_PARAMS)
    row=store.get(scope,slot,symbol,"version",version)
    if not row or row.get("slot")!=slot:raise ValueError("UNKNOWN_STRATEGY_VERSION")
    return validate_params(row["params"])

def validate_params(params):
    # Risk caps, stops, sizing and execution controls are never tunable here.
    if set(params)!={"lookback"} or type(params["lookback"]) is not int or not 2<=params["lookback"]<=8:
        raise ValueError("INVALID_RESEARCH_PARAMETERS")
    return dict(params)

def approved(store,scope,slot,symbol,version):
    return bool(store.get(scope,slot,symbol,"approval","approval:"+version))

def proposals(store,scope,slot,symbol):
    rows=store.page(scope,slot,symbol,"proposal",100)["rows"]
    return rows

def propose(store,scope,slot,symbol,baseline=BASE):
    from .learning_engine import eligible_rows
    from collections import Counter
    rows=eligible_rows(store,scope,slot,symbol,baseline)
    groups=Counter(r.get("cohort") for r in rows if r.get("cohort"))
    if groups:
        cohort=groups.most_common(1)[0][0]
        rows=[r for r in rows if r.get("cohort")==cohort]
    else:rows=[]
    if len(rows)<120:raise ValueError("INSUFFICIENT_EVIDENCE")
    old=params_for(store,scope,slot,symbol,baseline)
    # A prespecified single challenger. No search over risk or exit policy.
    params={"lookback":5 if old["lookback"]!=5 else 3}
    version=version_id(slot,baseline,params,scope,symbol)
    store.append(scope,slot,symbol,"version",version,{"slot":slot,"baseline":baseline,"params":params})
    pid=stable_id("proposal",scope,slot,symbol,baseline,version)
    from .learning_engine import metrics
    proposal={"id":pid,"slot":slot,"baseline":baseline,"candidate":version,"params":params,
              "sample_count":len(rows),"hypothesis":"So sánh độ dài cấu trúc entry trên cùng nhóm setup.",
              "baseline_metrics":metrics(rows),"cohort":cohort,
              "counterexamples":sum(1 for r in rows if float(r["net_pnl"])<=0),
              "evidence_ids":[r["id"] for r in rows[:200]],"status":"SHADOW_PENDING"}
    store.append(scope,slot,symbol,"proposal",pid,proposal)
    return proposal
