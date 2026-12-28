"""Explain Shadow prerequisites without granting execution permission."""


def shadow_pending(config, profile, runtime_binding=None, *, check_runtime=False):
    pending=[]
    if config.get("risk_value") is None:
        pending.append("RISK_BUDGET_REQUIRED")
    if not profile:
        pending.append("PROFILE_DATA_UNAVAILABLE")
        return pending
    status=profile.get("status")
    if status in ("MISSING_METADATA","INVALID_METADATA","UNSUPPORTED_ORDER_MODE"):
        pending.append(status)
        return pending
    if status=="COST_MODEL_REQUIRED":
        pending.append("COST_MODEL_REQUIRED")
    if not profile.get("policy_approved"):
        pending.append("RISK_POLICY_REQUIRED")
    binding=profile.get("binding")
    if binding:
        if config.get("profile_binding")!=binding:
            pending.append("SHADOW_SAVE_REQUIRED")
        if check_runtime and runtime_binding!=binding:
            pending.append("PROFILE_REFRESH_PENDING")
    elif not pending:
        pending.append("PROFILE_BINDING_REQUIRED")
    return pending
