"""Evidence-based review and deal reconciliation. Unknown fields remain unknown."""
from .position_sizing import D
from .analysis_trace import stable_id

def classify_exit_reason(mt, reason):
    names=(("DEAL_REASON_SL","STOP_LOSS"),("DEAL_REASON_TP","TAKE_PROFIT"),
           ("DEAL_REASON_SO","STOP_OUT"),("DEAL_REASON_CLIENT","CLIENT"),
           ("DEAL_REASON_MOBILE","MOBILE"),("DEAL_REASON_WEB","WEB"),("DEAL_REASON_EXPERT","EXPERT"))
    return next((label for name,label in names if getattr(mt,name,object())==reason),"UNKNOWN")

def deal_net_pnl(deals):
    if not deals or any(d.get(k) is None for d in deals for k in ("profit","commission","swap","fee")):
        return None
    try:return sum((D(d[k]) for d in deals for k in ("profit","commission","swap","fee")),D(0))
    except ValueError:return None

def reconcile_deals(deals, *, position_id, symbol, magic, entry_in=0, entry_out=(1,3), step=1e-8):
    """Only a complete, unambiguous bot-owned round trip can be reviewed."""
    rows=[d for d in deals if d.get("position_id")==position_id]
    if not rows or any(d.get("symbol")!=symbol for d in rows):
        return {"state":"UNRECONCILED"}
    if len({d.get("ticket") for d in rows})!=len(rows) or any(d.get("ticket") is None for d in rows):
        return {"state":"UNRECONCILED"}
    ins=[d for d in rows if d.get("entry")==entry_in]
    outs=[d for d in rows if d.get("entry") in entry_out]
    if not ins or any(d.get("magic")!=magic for d in ins) or len(ins)+len(outs)!=len(rows):
        return {"state":"EXTERNAL_OR_REVERSAL"}
    try:
        vin=sum((D(d["volume"]) for d in ins),D(0))
        vout=sum((D(d["volume"]) for d in outs),D(0))
    except (KeyError,ValueError):return {"state":"UNRECONCILED"}
    if vin<=0 or vout>vin+D(step):return {"state":"UNRECONCILED"}
    if abs(vin-vout)>D(step):return {"state":"PARTIALLY_CLOSED","opened":str(vin),"closed":str(vout)}
    net=deal_net_pnl(rows)
    return {"state":"CLOSED","deals":rows,"net_pnl":str(net) if net is not None else None,
            "data_quality":"COMPLETE" if net is not None else "MISSING_COSTS",
            "opened":str(vin),"closed":str(vout),"exit_deals":outs}

def review(trade, *, exit_reason="UNKNOWN"):
    uid=stable_id("review",trade["id"],"review-1")
    findings=[]
    def finding(code,explanation,evidence):
        findings.append({"code":code,"explanation":explanation,"evidence_ids":evidence})
    if trade.get("gap"):
        finding("MISSING_TICK_PATH","Đường giá quan sát bị gián đoạn.",[trade["id"]])
    if trade.get("structure_invalidated"):
        finding("STRUCTURE_INVALIDATED","Có bằng chứng cấu trúc bị phá sau entry.",trade.get("structure_evidence",[]))
    if trade.get("fill_drift") is not None and trade.get("drift_threshold") is not None:
        if abs(trade["fill_drift"])>trade["drift_threshold"]:
            finding("ENTRY_PRICE_DRIFT","Giá khớp lệch ngưỡng đã ghi.",[trade["id"]])
    if trade.get("spread_expansion"):
        finding("SPREAD_EXPANSION_OBSERVED","Spread tăng được quan sát. Chưa xác định quan hệ nhân quả.",
                trade.get("spread_evidence") or [trade["id"]])
    if not findings:
        finding("UNKNOWN","Chưa đủ bằng chứng để xác định nguyên nhân thị trường.",[trade["id"]])
    risk=trade.get("initial_risk")
    r=str(D(trade["net_pnl"])/D(risk)) if risk and D(risk)>0 and trade.get("net_pnl") is not None else None
    return {"id":uid,"trade_id":trade["id"],"strategy":trade.get("strategy"),"version":trade.get("version"),
            "entry_timeframe":trade.get("entry_timeframe"),"mode":trade.get("mode"),"exit_reason":exit_reason,
            "trading_style":trade.get("trading_style"),"style_version":trade.get("style_version"),
            "management_policy_version":trade.get("management_policy_version"),
            "holding_seconds":((trade["closed_at"]-trade["opened"])/1000
                                if trade.get("closed_at") and trade.get("opened") else None),
            "mae_observed":trade.get("mae_observed"),"mfe_observed":trade.get("mfe_observed"),
            "net_pnl":trade.get("net_pnl"),"realized_r":r,"r_denominator":"initial estimated risk",
            "data_quality":trade.get("data_quality","UNKNOWN"),"cost_basis":trade.get("cost_basis"),"findings":findings,
            "lessons":["Kiểm tra giả thuyết trên nhiều mẫu cùng nhóm trước khi thay đổi quy tắc."],
            "learning_eligible":bool(trade.get("data_quality")=="COMPLETE" and not trade.get("gap")
                                     and trade.get("bot_owned") and trade.get("net_pnl") is not None)}
