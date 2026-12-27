"""Conservative, account-currency sizing. No order submission methods."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_CEILING
from math import isfinite

def D(value):
    if value is None or isinstance(value, bool):
        raise ValueError("INVALID_NUMBER")
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("INVALID_NUMBER") from None
    if not n.is_finite():
        raise ValueError("INVALID_NUMBER")
    return n

@dataclass(frozen=True)
class SizeResult:
    volume: Decimal
    estimated_loss: Decimal | None
    estimated_margin: Decimal | None
    effective_budget: Decimal
    reason: str

def profile_binding(base,symbol,scope,info):
    """Bind explicit user approval to this account, symbol, limits and broker specification."""
    from .analysis_trace import stable_id
    if base.get("research_binding"):
        from .instrument_profile import instrument_metadata, metadata_fingerprint, policy_limits
        b=base["research_binding"]
        meta=instrument_metadata(info,b.get("currency"),b.get("server"),symbol)
        if meta.get("status")!="METADATA_READY":return None
        fp=metadata_fingerprint(scope,meta)
        if fp!=b.get("fingerprint") or not policy_limits(base):return None
        return stable_id("research-binding-v2",fp,policy_limits(base),b.get("cost_id"))
    profile=(base.get("risk_profiles") or {}).get(symbol)
    if not isinstance(profile,dict) or profile.get("verified") is not True:return None
    fields=("point","trade_tick_size","volume_min","volume_max","volume_step","volume_limit",
            "trade_stops_level","trade_freeze_level","trade_mode","filling_mode")
    try:
        spec={k:str(D(getattr(info,k))) for k in fields}
        limits={k:base.get(k) for k in ("max_drawdown_pct","max_daily_loss_pct","max_daily_entries","min_free_margin")}
        return stable_id("broker-risk-profile-1",scope,symbol,profile,limits,spec)
    except (AttributeError,ValueError,ArithmeticError,TypeError):return None

def effective_budget(*, equity, user_amount, user_mode, hard_loss_pct,
                     remaining_daily_budget, remaining_exposure_budget):
    eq, amount, cap = map(D, (equity, user_amount, hard_loss_pct))
    if min(eq, amount, cap) <= 0 or user_mode not in ("MONEY", "EQUITY_PERCENT"):
        raise ValueError("INVALID_RISK_INPUT")
    requested = amount if user_mode == "MONEY" else eq*amount/D(100)
    return max(D(0), min(requested, eq*cap/D(100), D(remaining_daily_budget), D(remaining_exposure_budget)))

def risk_gate(cfg,tick,info,account,ledger,now,*,real=False):
    """Read-only preflight shared by the preview and shadow paths."""
    try:
        bid,ask,point,stamp=map(D,(tick.bid,tick.ask,info.point,tick.time_msc))
        eq,free,peak,start=map(D,(account.equity,account.margin_free,ledger["peak"],ledger["day_start_equity"]))
        if min(bid,point,eq,peak,start)<=0 or ask<bid or free<0:return "INVALID_MARKET_OR_ACCOUNT"
        if not real:
            if not getattr(account,"trade_allowed",False) or not getattr(account,"trade_expert",False):
                return "TRADING_DISABLED"
        if not 0<=D(now)-stamp/1000<=D(cfg["max_tick_age_sec"]):return "STALE_TICK"
        if (ask-bid)/point>D(cfg["max_spread_points"]):return "SPREAD_LIMIT"
        if 100*(max(peak,eq)-eq)/max(peak,eq)>=D(cfg["max_drawdown_pct"]):return "DRAWDOWN_LIMIT"
        if 100*(start-eq)/start>=D(cfg.get("max_daily_loss_pct",2)):return "DAILY_LOSS_LIMIT"
        if free<D(cfg["min_free_margin"]):return "FREE_MARGIN_LIMIT"
    except (AttributeError,KeyError,ValueError,TypeError,ArithmeticError):return "RISK_STATE_UNAVAILABLE"
    return None

def size_for_budget(*, budget, volume_min, volume_max, volume_step, policy_volume_cap,
                    margin_available, estimate_loss, estimate_margin, max_grid_points=10000):
    """Bounded exhaustive broker grid. Unknown estimates block. Never round volume up."""
    zero = D(0)
    try:
        b, lower, upper, step, cap, margin = map(D, (budget, volume_min, volume_max, volume_step,
                                                     policy_volume_cap, margin_available))
        upper = min(upper, cap)
        def blocked(reason, loss=None, required=None):
            return SizeResult(zero, loss, required, b, reason)
        if b <= 0 or margin <= 0:
            return blocked("NO_RISK_OR_MARGIN_BUDGET")
        if step <= 0 or lower <= 0 or upper < lower:
            return blocked("INVALID_VOLUME_SPEC")
        first = int((lower/step).to_integral_value(rounding=ROUND_CEILING))
        last = int((upper/step).to_integral_value(rounding=ROUND_FLOOR))
        if last < first:
            return blocked("NO_VALID_VOLUME")
        if last-first+1 > max_grid_points:
            return blocked("VOLUME_GRID_TOO_LARGE")
        def evaluate(units):
            volume = step*units
            loss, required = D(estimate_loss(volume)), D(estimate_margin(volume))
            if loss <= 0 or required < 0:
                raise ValueError("INVALID_BROKER_ESTIMATE")
            return volume, loss, required
        _, min_loss, min_margin = evaluate(first)
        if min_loss > b:
            return blocked("MIN_LOT_EXCEEDS_BUDGET", min_loss, min_margin)
        if min_margin > margin:
            return blocked("INSUFFICIENT_MARGIN", min_loss, min_margin)
        best = None
        # Validate monotonicity over the complete bounded grid. Any inconsistent estimate blocks.
        prev_loss = prev_margin = D(0)
        for units in range(first, last+1):
            v, loss, required = evaluate(units)
            if loss < prev_loss or required < prev_margin:
                return blocked("NON_MONOTONIC_ESTIMATE")
            prev_loss, prev_margin = loss, required
            if loss <= b and required <= margin:
                best = units
        if best is None:
            return blocked("NO_VALID_VOLUME")
        v, loss, required = evaluate(best)
        if not lower <= v <= upper or loss > b or required > margin:
            return blocked("FINAL_RISK_RECHECK_FAILED")
        return SizeResult(v, loss, required, b, "READY")
    except (ValueError, ArithmeticError, TypeError, RuntimeError, TimeoutError):
        return SizeResult(zero, None, None, zero, "ESTIMATE_UNAVAILABLE")

def broker_size(mt, plan, cfg, info, account, ledger):
    """Run on the session owner or read-only research estimator. Costs must be explicit."""
    try:
        costs = cfg["cost_model"]
        from .demo_cost_assumption import MODEL
        if costs.get("verified") is not True and not (cfg.get("demo_assumption_allowed") is True and costs==MODEL):
            raise ValueError()
        commission, fee, swap, slip = map(D, (costs["commission_per_lot"], costs["fee_per_lot"],
                                             costs["swap_reserve_per_lot"], costs["slippage_ticks"]))
        if min(commission, fee, swap, slip) < 0:
            raise ValueError()
        tick_size = D(info.trade_tick_size)
        if tick_size <= 0:
            raise ValueError()
        direction = 1 if plan.direction == "BUY" else -1
        mode=getattr(info,"trade_mode",None)
        if mode not in (4,1 if direction==1 else 2):
            return SizeResult(D(0),None,None,D(0),"SYMBOL_TRADE_MODE_BLOCKED")
        typ = mt.ORDER_TYPE_BUY if direction == 1 else mt.ORDER_TYPE_SELL
        exit_price = D(plan.stop_loss)-direction*slip*tick_size
        adverse_entry=D(plan.expected_entry)+direction*slip*tick_size
        equity = D(account.equity)
        daily_start = D(ledger["day_start_equity"])
        daily_left = max(D(0), equity-daily_start*(D(1)-D(cfg.get("max_daily_loss_pct", 2))/100))
        # With the single-position policy, no open exposure may remain.
        budget = effective_budget(equity=equity, user_amount=cfg["risk_value"], user_mode=cfg["risk_mode"],
            hard_loss_pct=cfg["max_loss_pct"], remaining_daily_budget=daily_left,
            remaining_exposure_budget=equity*D(cfg["max_loss_pct"])/100)
        def loss(v):
            p = mt.order_calc_profit(typ, plan.symbol, float(v), float(adverse_entry), float(exit_price))
            if p is None or not isfinite(float(p)) or p >= 0:
                raise ValueError()
            return -D(p)+(commission+fee+swap)*v
        def margin(v):
            m = mt.order_calc_margin(typ, plan.symbol, float(v), float(adverse_entry))
            if m is None:
                raise ValueError()
            return D(m)
        limit=D(getattr(info,"volume_limit",0))
        cap=min(D(cfg["volume"]),limit) if limit>0 else D(cfg["volume"])
        return size_for_budget(budget=budget, volume_min=info.volume_min, volume_max=info.volume_max,
            volume_step=info.volume_step, policy_volume_cap=cap,
            margin_available=D(account.margin_free)-D(cfg["min_free_margin"]),
            estimate_loss=loss, estimate_margin=margin, max_grid_points=1000)
    except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError):
        return SizeResult(D(0), None, None, D(0), "COST_MODEL_UNAVAILABLE")
