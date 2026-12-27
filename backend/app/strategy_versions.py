"""Version registry. Approval records never change risk limits or activate execution."""
from .analysis_trace import stable_id

BASE="mtf-entry-1.0"
BASE_V2="mtf-entry-2.0"
DEFAULT_PARAMS={"lookback":3}

def version_id(slot,baseline,params,scope=None,symbol=None):
    return "bot-"+stable_id("version",scope,slot,symbol,baseline,params)[:16]

def params_for(store,scope,slot,symbol,version):
    if version in (BASE,BASE_V2):return dict(DEFAULT_PARAMS)
    row=store.get(scope,slot,symbol,"version",version)
    if not row or row.get("slot")!=slot:raise ValueError("UNKNOWN_STRATEGY_VERSION")
    return validate_params(row["params"])

def is_v2(store,scope,slot,symbol,version):
    if version==BASE_V2:return True
    row=store.get(scope,slot,symbol,"version",version)
    return bool(row and row.get("engine_version")==BASE_V2)

def validate_params(params):
    # Risk caps, stops, sizing and execution controls are never tunable here.
    if set(params)!={"lookback"} or type(params["lookback"]) is not int or not 2<=params["lookback"]<=8:
        raise ValueError("INVALID_RESEARCH_PARAMETERS")
    return dict(params)

def approved(store,scope,slot,symbol,version):
    return bool(store.get(scope,slot,symbol,"approval","approval:"+version))

def demo_eligible(store,scope,slot,symbol,cfg):
    """Direct demo is a separate opt-in, never a strategy approval."""
    if cfg.get("demo_direct") is True:
        return (cfg.get("mode")=="DEMO_AUTO" and cfg.get("policy")=="DYNAMIC_RISK_V1" and
                cfg.get("version")==BASE_V2)
    return is_v2(store,scope,slot,symbol,cfg["version"]) and approved(store,scope,slot,symbol,cfg["version"])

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
    engine=BASE_V2 if is_v2(store,scope,slot,symbol,baseline) else BASE
    store.append(scope,slot,symbol,"version",version,{"slot":slot,"baseline":baseline,"params":params,"engine_version":engine})
    pid=stable_id("proposal",scope,slot,symbol,baseline,version)
    from .learning_engine import metrics
    proposal={"id":pid,"slot":slot,"baseline":baseline,"candidate":version,"params":params,
              "sample_count":len(rows),"hypothesis":"So sánh độ dài cấu trúc entry trên cùng nhóm setup.",
              "baseline_metrics":metrics(rows),"cohort":cohort,
              "counterexamples":sum(1 for r in rows if float(r["net_pnl"])<=0),
              "evidence_ids":[r["id"] for r in rows[:200]],"status":"SHADOW_PENDING"}
    store.append(scope,slot,symbol,"proposal",pid,proposal)
    return proposal
