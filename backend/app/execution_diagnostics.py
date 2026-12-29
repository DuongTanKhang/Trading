"""Explain the same execution gates without granting execution authority."""

LABELS={
    "DEMO_ACCOUNT_REQUIRED":"Tài khoản Demo", "BOT_MODE_NOT_DEMO_AUTO":"Chế độ Demo tự động",
    "NOT_ARMED":"Arm Demo", "NOT_RUNNING":"Start", "FEED_UNVERIFIED":"Dữ liệu thị trường",
    "VERSION_NOT_ELIGIBLE":"Phiên bản chiến lược", "PROFILE_BINDING_REQUIRED":"Hồ sơ broker",
    "ENTRY_CONFIRMATION_REQUIRED":"Xác nhận entry", "SETUP_INVALIDATED":"Setup còn hiệu lực",
    "PLAN_NOT_READY":"Kế hoạch giao dịch", "RISK_NOT_READY":"Rủi ro và khối lượng",
    "QUOTE_FRESHNESS":"Độ mới báo giá", "SPREAD_LIMIT":"Spread",
    "COST_MODEL":"Chi phí", "STOP_FREEZE_AND_MARGIN":"SL/TP và margin",
    "DAILY_ENTRY_LIMIT":"Giới hạn số lệnh", "POSITION_OR_ORDER_OPEN":"Vị thế và lệnh chờ",
    "RECONCILIATION_REQUIRED":"Đối soát", "CALENDAR_UNVERIFIED":"Lịch phiên",
    "DAILY_TARGET":"Mục tiêu ngày",
    "QUOTE_FRESHNESS":"Độ mới báo giá",
    "DRAWDOWN_LIMIT":"Giới hạn sụt giảm vốn", "DAILY_LOSS_LIMIT":"Giới hạn lỗ ngày",
    "FREE_MARGIN_LIMIT":"Mức margin tự do tối thiểu",
    "NATIVE_SESSION_UNVERIFIED":"Phiên tuần MT5",
    "SHADOW_SESSION_UNVERIFIED":"Phiên mô phỏng",
    "WAIT_SPREAD_WARMUP":"Dữ liệu spread trong phiên MT5",
}

GROUPS={
    **dict.fromkeys(("DEMO_ACCOUNT_REQUIRED","BOT_MODE_NOT_DEMO_AUTO","NOT_ARMED","NOT_RUNNING"),"CONTROL"),
    **dict.fromkeys(("FEED_UNVERIFIED","QUOTE_FRESHNESS"),"FEED"),
    "CALENDAR_UNVERIFIED":"CALENDAR",
    "NATIVE_SESSION_UNVERIFIED":"CALENDAR", "SHADOW_SESSION_UNVERIFIED":"CALENDAR", "WAIT_SPREAD_WARMUP":"SPREAD",
    **dict.fromkeys(("ENTRY_CONFIRMATION_REQUIRED","SETUP_INVALIDATED","VERSION_NOT_ELIGIBLE"),"SIGNAL"),
    "PLAN_NOT_READY":"PLAN", "SPREAD_LIMIT":"SPREAD", "COST_MODEL":"COST",
    "RISK_NOT_READY":"LOT", "STOP_FREEZE_AND_MARGIN":"MARGIN", "DAILY_TARGET":"KPI",
    "RECONCILIATION_REQUIRED":"RECONCILIATION", "POSITION_OR_ORDER_OPEN":"BROKER",
    "PROFILE_BINDING_REQUIRED":"BROKER", "DAILY_ENTRY_LIMIT":"BROKER",
    "DRAWDOWN_LIMIT":"LOT", "DAILY_LOSS_LIMIT":"LOT",
    "FREE_MARGIN_LIMIT":"MARGIN",
}

def check_group(code):
    if code in GROUPS:return GROUPS[code]
    if "MARGIN" in code:return "MARGIN"
    if "LOT" in code or "VOLUME" in code or "RISK" in code:return "LOT"
    if "SPREAD" in code:return "SPREAD"
    if "COST" in code:return "COST"
    return "BROKER"


def execution_diagnostics(*, facts, cfg, data, armed, running, real):
    checks=[]
    shadow=cfg.get("mode")=="SHADOW"
    observe=cfg.get("mode") in ("OBSERVE","PAUSED")
    def add(code,passed,*,required=True,applicable=True,**details):
        status=("NOT_APPLICABLE" if not applicable else "PASS" if passed is True else
                "UNKNOWN" if passed is None else "WAIT" if code in (
                    "ENTRY_CONFIRMATION_REQUIRED","SETUP_INVALIDATED","PLAN_NOT_READY") else "FAIL")
        checks.append({"code":code,"group":check_group(code),"label_vi":LABELS.get(code,code),"passed":passed,
            "status":status,"required":required and applicable,"required_for_entry":required and applicable,
            "observed":details.get("observed"),"required_value":details.get("required_value"),
            "source":details.get("source"),"observed_at_msc":data.get("updated_at_msc"),
            "scope":data.get("symbol"),"details":details})
    add("DEMO_ACCOUNT_REQUIRED",False if real else facts.get("demo_verified"),applicable=not shadow and not observe)
    add("BOT_MODE_NOT_DEMO_AUTO",cfg.get("mode")=="DEMO_AUTO",applicable=not shadow and not observe)
    add("NOT_ARMED",armed,applicable=not shadow and not observe)
    add("NOT_RUNNING",running,applicable=not shadow and not observe)
    add("FEED_UNVERIFIED",facts.get("feed_verified"))
    add("VERSION_NOT_ELIGIBLE",facts.get("version_eligible"),applicable=not shadow and not observe)
    add("PROFILE_BINDING_REQUIRED",facts.get("profile_bound"))
    if shadow:
        add("SHADOW_CONTROL_PAUSED",facts.get("shadow_control_running",True))
        add("SHADOW_RECOVERY_PENDING",facts.get("shadow_ledger_ready",True))
    native=cfg.get("session_policy")=="DEMO_NATIVE_SESSION_V1" and not real
    add("SHADOW_SESSION_UNVERIFIED" if shadow else "NATIVE_SESSION_UNVERIFIED" if native else "CALENDAR_UNVERIFIED",
        facts.get("simulation_calendar_ok") if shadow else facts.get("calendar_ok"),
        reason=facts.get("simulation_calendar_source") if shadow else facts.get("calendar_reason"),
        source=facts.get("simulation_calendar_source") if shadow else None,
        calendar_detail=facts.get("calendar_detail"))
    add("ENTRY_CONFIRMATION_REQUIRED",data.get("entry_confirmed"))
    add("SETUP_INVALIDATED",data.get("setup_active"))
    add("PLAN_NOT_READY",True if data.get("plan") else None)
    risk=(data.get("risk") or {}).get("reason")
    add(risk if risk and risk!="READY" else "RISK_NOT_READY",True if risk=="READY" else None,reason=risk)
    add("QUOTE_FRESHNESS",facts.get("quote_fresh"),**facts.get("quote_details",{}))
    spread=facts.get("spread_details") or {}
    spread={**spread,"observed":spread.get("points") if "cap_points" in spread else spread.get("bps"),
            "required_value":spread.get("cap_points") or spread.get("cap_bps"),"source":"MT5_BID_ASK"}
    add("SPREAD_LIMIT",facts.get("spread_ok"),**spread)
    if native:add("WAIT_SPREAD_WARMUP",facts.get("native_spread_ok"))
    add("COST_MODEL",facts.get("cost_available"),source=facts.get("cost_source"))
    account_risk=facts.get("simulation_risk" if shadow else "account_risk") or {}
    for code,name in (("DRAWDOWN_LIMIT","drawdown"),("DAILY_LOSS_LIMIT","daily_loss"),
                      ("FREE_MARGIN_LIMIT","free_margin")):
        check=account_risk.get(name) or {}
        add(code,check.get("passed"),observed=check.get("observed"),
            required_value=check.get("required_value"),source=check.get("source"))
    add("STOP_FREEZE_AND_MARGIN",True if risk=="READY" else None)
    add("DAILY_ENTRY_LIMIT",False if risk=="DAILY_ENTRY_CAP" else True if risk=="READY" else None)
    add("POSITION_OR_ORDER_OPEN",facts.get("account_flat"),applicable=not shadow and not observe)
    add("RECONCILIATION_REQUIRED",facts.get("reconciled"),applicable=not shadow and not observe)
    daily=(data.get("daily_target") or {}).get("SHADOW" if shadow else "DEMO") or {}
    enabled=cfg.get("daily_target_mode","OFF")!="OFF" or daily.get("state")=="TARGET_REACHED"
    add("DAILY_TARGET",not daily["block_new_entries"] if "block_new_entries" in daily else None,
        applicable=enabled,reason=daily.get("reason") or daily.get("state"))
    blockers=[c for c in checks if c["required_for_entry"] and c["passed"] is not True]
    reason=blockers[0]["code"] if blockers else "READY"
    result=data.get("broker_result") or {}
    if result.get("status") in ("CHECK_REJECTED","UNKNOWN","SENDING"):
        reason=result["status"]
    if shadow or observe:
        for c in checks:
            if c["status"]=="NOT_APPLICABLE":c["passed"]=None
    return {"reason":reason,"checks":checks,"active_blockers":blockers,
            "scope":"SIMULATION_READINESS" if shadow else "ANALYSIS_READINESS" if observe else "BROKER_EXECUTION_READINESS",
            "entry_allowed":not blockers and not real and not shadow and not observe,
            "simulation_allowed":shadow and not blockers,"broker_result":result}
