"""Explicit, account-scoped spread-only assumptions for verified demo sessions."""
from .analysis_trace import stable_id
from .research_evidence import EvidenceStore

CONFIRMATION="DEMO SPREAD ONLY"
MODEL={"verified":False,"demo_assumption":True,"commission_per_lot":"0","fee_per_lot":"0",
       "swap_reserve_per_lot":"0","slippage_ticks":"0"}


def set_enabled(scope, fingerprint, enabled, store=None):
    store=store or EvidenceStore()
    store.put("demo_cost_assumption",scope,"operator",{"fingerprint":fingerprint,"enabled":bool(enabled),
              "model":"DEMO_SPREAD_ONLY"})


def current(scope, fingerprint, currency, store=None):
    if not scope or not fingerprint or not currency:return None
    store=store or EvidenceStore()
    row=store.latest("demo_cost_assumption",scope)
    if not row or row.get("enabled") is not True or row.get("fingerprint")!=fingerprint:return None
    return {"status":"DEMO_ASSUMED","reason":"SPREAD_ONLY_COST_ASSUMPTION","currency":currency,
            "id":stable_id("demo-spread-only-v1",scope,fingerprint,currency),"model":dict(MODEL),
            "model_source":"DEMO_SPREAD_ONLY"}


def valid_execution(cfg, store=None):
    model=cfg.get("cost_model") or {}
    if model.get("verified") is True:return True
    if not (cfg.get("demo_assumption_allowed") is True and model==MODEL):return False
    binding=cfg.get("research_binding") or {}
    cost=current(binding.get("demo_cost_scope"),binding.get("fingerprint"),binding.get("currency"),store)
    return bool(cost and cost["id"]==binding.get("cost_id"))
