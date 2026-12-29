"""Version registry. Approval records never change risk limits or activate execution."""
from .analysis_trace import stable_id
from .trading_styles import STYLE_VERSION

BASE="mtf-entry-1.0"
BASE_V2="mtf-entry-2.0"
DEFAULT_PARAMS={"lookback":3}

def version_id(slot,baseline,params,scope=None,symbol=None):
    return "bot-"+stable_id("version",scope,slot,symbol,baseline,params)[:16]

def params_for(store,scope,slot,symbol,version):
    if version in (BASE,BASE_V2,STYLE_VERSION):return dict(DEFAULT_PARAMS)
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
    if cfg.get("research_entry_variant"):return False
    if cfg.get("scalp_variant"):
        if cfg.get("mode")!="DEMO_AUTO" or cfg.get("policy")!="DYNAMIC_RISK_V1":return False
        from .scalp_policy import scalp_policy
        from .style_research import binding
        from .trading_styles import get_style_policy, MANAGEMENT_VERSION
        try:p=scalp_policy(cfg["scalp_variant"])
        except ValueError:return False
        return (cfg.get("active_style")=="SCALPING" and cfg.get("scalp_policy_version")==p.version
                and cfg.get("version")==STYLE_VERSION
                and cfg.get("style_version")==get_style_policy("SCALPING").version
                and cfg.get("management_policy_version")==MANAGEMENT_VERSION
                and cfg.get("scalp_confirmation") in ("SETUP_CLOSE_REQUIRED","LOWER_TF_CONFIRMATION")
                and bool(store.get(scope,slot,symbol,"style-approval","style-approval:"+binding(scope,slot,symbol,cfg))))
    if cfg.get("demo_direct") is True:
        if cfg.get("mode")!="DEMO_AUTO" or cfg.get("policy")!="DYNAMIC_RISK_V1":return False
        if cfg.get("active_style"):
            from .trading_styles import get_style_policy, MANAGEMENT_VERSION
            try:policy=get_style_policy(cfg["active_style"])
            except (ValueError,TypeError):return False
            return (cfg.get("version")==STYLE_VERSION and cfg.get("style_version")==policy.version
                    and cfg.get("management_policy_version")==MANAGEMENT_VERSION)
        return cfg.get("version")==BASE_V2
    if cfg.get("active_style"):
        from .style_research import binding
        return bool(store.get(scope,slot,symbol,"style-approval","style-approval:"+binding(scope,slot,symbol,cfg)))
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
