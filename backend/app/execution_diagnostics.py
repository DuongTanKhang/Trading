"""Explanatory checks from worker observations. The broker executor retains its own guards."""


def execution_diagnostics(*, facts, cfg, data, armed, running, real):
    checks=[]
    def add(code,passed,*,required=True,**details):
        checks.append({"code":code,"passed":passed,"required":required,"details":details})
    add("DEMO_ACCOUNT_REQUIRED",False if real else facts.get("demo_verified"))
    add("BOT_MODE_NOT_DEMO_AUTO",cfg.get("mode")=="DEMO_AUTO")
    add("NOT_ARMED",armed)
    add("NOT_RUNNING",running)
    add("FEED_UNVERIFIED",facts.get("feed_verified"))
    add("VERSION_NOT_ELIGIBLE",facts.get("version_eligible"))
    add("PROFILE_BINDING_REQUIRED",facts.get("profile_bound"))
    add("ENTRY_CONFIRMATION_REQUIRED",data.get("entry_confirmed"))
    add("SETUP_INVALIDATED",data.get("setup_active"))
    add("PLAN_NOT_READY",bool(data.get("plan")))
    risk=(data.get("risk") or {}).get("reason")
    add(risk if risk and risk!="READY" else "RISK_NOT_READY",risk=="READY",reason=risk)
    add("QUOTE_FRESHNESS",facts.get("quote_fresh"),required=False,**facts.get("quote_details",{}))
    add("SPREAD_LIMIT",facts.get("spread_ok"),required=False,**facts.get("spread_details",{}))
    add("COST_MODEL",facts.get("cost_available"),required=False,source=facts.get("cost_source"))
    add("STOP_FREEZE_AND_MARGIN",True if risk=="READY" else None,required=False,reason=risk)
    add("DAILY_ENTRY_LIMIT",False if risk=="DAILY_ENTRY_CAP" else None,required=False)
    add("POSITION_OR_ORDER_OPEN",facts.get("account_flat"))
    add("RECONCILIATION_REQUIRED",facts.get("reconciled"))
    daily=(data.get("daily_target") or {}).get("DEMO") or {}
    add(daily.get("state") if daily.get("block_new_entries") else "DAILY_TARGET_REACHED",
        not daily.get("block_new_entries",False))
    result=data.get("broker_result") or {}
    reason=next((c["code"] for c in checks if c["required"] and c["passed"] is not True),"READY")
    if result.get("status") in ("CHECK_REJECTED","UNKNOWN","SENDING"):
        reason=result["status"]
    return {"reason":reason,"checks":checks,"broker_result":result}
