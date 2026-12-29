"""Conservative, account-currency sizing. No order submission methods."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_CEILING
from math import isfinite
from enum import Enum


class RiskPurpose(str, Enum):
    BROKER_DEMO_PREFLIGHT = "BROKER_DEMO_PREFLIGHT"
    SHADOW_SIMULATION = "SHADOW_SIMULATION"
    REPLAY_RESEARCH = "REPLAY_RESEARCH"


def account_permissions(account, ledger, purpose):
    if not isinstance(purpose, RiskPurpose):return "RISK_PURPOSE_UNVERIFIED"
    if purpose == RiskPurpose.BROKER_DEMO_PREFLIGHT:
        if ledger.get("virtual") is True:return "VIRTUAL_ACCOUNT_FORBIDDEN_FOR_EXECUTION"
        if ledger.get("broker_verified") is not True or getattr(account,"trade_mode",None)!=0:
            return "DEMO_ACCOUNT_REQUIRED"
        if getattr(account,"trade_allowed",None) is not True or getattr(account,"trade_expert",None) is not True:
            return "TRADING_DISABLED"
    elif purpose in (RiskPurpose.SHADOW_SIMULATION,RiskPurpose.REPLAY_RESEARCH):
        if ledger.get("virtual") is not True:return "SHADOW_VIRTUAL_LEDGER_REQUIRED"
    else:return "RISK_PURPOSE_UNVERIFIED"
    return None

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
        parts=("research-binding-v2",fp,policy_limits(base),b.get("cost_id"))
        if b.get("spread_scope"):
            from .spread_policy import approved_policy
            from .research_evidence import EvidenceStore
            scope=stable_id("instrument-scope-v2",scope,b.get("server"),symbol)
            if scope!=b["spread_scope"]:return None
            policy=approved_policy(EvidenceStore(),scope,fp)
            if ((policy or {}).get("id")!=b.get("spread_policy_id") or
                policy!=base.get("spread_policy")):return None
            if policy:parts+=("spread-policy",policy["id"])
        return stable_id(*parts)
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

def account_risk_snapshot(cfg,account,ledger):
    """Explain hard account limits even before a strategy has produced a plan."""
    try:
        equity,peak,start,draw_cap,day_cap=map(D,(account.equity,ledger["peak"],
            ledger["day_start_equity"],cfg["max_drawdown_pct"],cfg["max_daily_loss_pct"]))
        if min(equity,peak,start,draw_cap,day_cap)<=0:raise ValueError()
        peak=max(peak,equity)
        draw=100*(peak-equity)/peak
        day=max(D(0),100*(start-equity)/start)
        def check(value,limit):
            return {"observed":str(value),"required_value":str(limit),"source":"ACCOUNT_RISK_LEDGER",
                    "passed":value<limit}
        result={"drawdown":check(draw,draw_cap),"daily_loss":check(day,day_cap)}
        try:
            free,minimum=map(D,(account.margin_free,cfg["min_free_margin"]))
            if free<0 or minimum<0:raise ValueError()
            result["free_margin"]={"observed":str(free),"required_value":str(minimum),
                "passed":free>=minimum,"source":"ACCOUNT_MARGIN_FREE"}
        except (AttributeError,KeyError,TypeError,ValueError,ArithmeticError):
            result["free_margin"]=None
        return result
    except (AttributeError,KeyError,TypeError,ValueError,ArithmeticError):
        return None


def risk_gate(cfg,tick,info,account,ledger,now,*,purpose=None):
    """Read-only preflight shared by the preview and shadow paths."""
    try:
        permission=account_permissions(account,ledger,purpose)
        if permission:return permission
        bid,ask,point,stamp=map(D,(tick.bid,tick.ask,info.point,tick.time_msc))
        eq,free,peak,start=map(D,(account.equity,account.margin_free,ledger["peak"],ledger["day_start_equity"]))
        if min(bid,point,eq,peak,start)<=0 or ask<bid or free<0:return "INVALID_MARKET_OR_ACCOUNT"
        if not 0<=D(now)-stamp/1000<=D(cfg["max_tick_age_sec"]):return "STALE_TICK"
        if 100*(max(peak,eq)-eq)/max(peak,eq)>=D(cfg["max_drawdown_pct"]):return "DRAWDOWN_LIMIT"
        if 100*(start-eq)/start>=D(cfg.get("max_daily_loss_pct",2)):return "DAILY_LOSS_LIMIT"
        if cfg.get("broker_day_equity_required") and cfg.get("broker_day_start_equity") is None:
            return "BROKER_DAY_EQUITY_UNVERIFIED"
        if cfg.get("broker_day_start_equity") is not None:
            broker_start=D(cfg["broker_day_start_equity"])
            if broker_start<=0:return "RISK_STATE_UNAVAILABLE"
            if 100*(broker_start-eq)/broker_start>=D(cfg.get("max_daily_loss_pct",2)):
                return "BROKER_DAY_LOSS_LIMIT"
        if free<D(cfg["min_free_margin"]):return "FREE_MARGIN_LIMIT"
        from .spread_policy import evaluate_spread
        spread=evaluate_spread(cfg,tick,info,int(now*1000),bool(cfg.get("spread_policy")))
        if not spread.passed:return spread.code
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
        daily_start = max(D(ledger["day_start_equity"]),D(cfg.get("broker_day_start_equity") or 0))
        daily_left = max(D(0), equity-daily_start*(D(1)-D(cfg.get("max_daily_loss_pct", 2))/100))
        # With the single-position policy, no open exposure may remain.
        budget = effective_budget(equity=equity, user_amount=cfg["risk_value"], user_mode=cfg["risk_mode"],
            hard_loss_pct=cfg["max_loss_pct"], remaining_daily_budget=daily_left,
            remaining_exposure_budget=equity*D(cfg["max_loss_pct"])/100)
        def loss(v):
            p = mt.order_calc_profit(typ, plan.symbol, float(v), float(adverse_entry), float(exit_price))
            if p is None or not isfinite(float(p)) or p >= 0:
                raise ValueError()
            gap=D(0)
            if getattr(plan,"trading_style","")=="SWING":
                evidence=cfg.get("overnight_evidence") or {}
                if not evidence.get("source_ref"):raise ValueError()
                gap=D(evidence["gap_reserve_per_lot"])
                if gap<0:raise ValueError()
            return -D(p)+(commission+fee+swap+gap)*v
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


def style_cost_gate(mt, plan, cfg, info, bid, ask, volume, now_msc=None):
    """Estimate net reward without charging the bid/ask spread twice."""
    if not plan.trading_style:return None
    try:
        costs=cfg["cost_model"]
        if plan.trading_style=="SWING":
            import time
            now_msc=now_msc if now_msc is not None else int(time.time()*1000)
            evidence=cfg.get("overnight_evidence") or {}
            if (costs.get("verified") is not True or not evidence.get("source_ref")
                or int(evidence.get("horizon_days",0))<14
                or evidence.get("triple_swap_day") not in (0,1,2,3,4,5,6,"DISABLED")
                or int(evidence.get("valid_until_msc",0))<=now_msc):
                return "OVERNIGHT_COST_UNVERIFIED"
        if not (costs.get("verified") is True or costs.get("demo_assumption") is True):
            return "COST_MODEL_UNAVAILABLE"
        d=1 if plan.direction=="BUY" else -1
        typ=mt.ORDER_TYPE_BUY if d==1 else mt.ORDER_TYPE_SELL
        v,tick=D(volume),D(info.trade_tick_size)
        if v<=0 or tick<=0 or not 0<D(bid)<=D(ask):return "INVALID_MARKET_OR_ACCOUNT"
        if plan.trading_style=="SCALPING":
            import time
            now=now_msc if now_msc is not None else int(time.time()*1000)
            from types import SimpleNamespace
            from .spread_policy import make_spread_quote,check_distribution
            binding=cfg.get("research_binding") or cfg.get("_replay_spread_binding") or {}
            quote=make_spread_quote(SimpleNamespace(bid=bid,ask=ask,time_msc=now),info,now,0)
            dist=check_distribution(quote,cfg.get("spread_observations"),now,
                                    binding.get("spread_scope"),binding.get("fingerprint"),
                                    native_evidence=cfg.get("_native_spread_evidence"))
            if not dist.passed:return dist.code
        slip=D(costs["slippage_ticks"])*tick
        fees=sum((D(costs[k]) for k in ("commission_per_lot","fee_per_lot","swap_reserve_per_lot")),D(0))*v
        if plan.trading_style=="SWING":fees+=D(cfg["overnight_evidence"]["gap_reserve_per_lot"])*v
        def profit(a,b):
            return D(mt.order_calc_profit(typ,plan.symbol,float(v),float(a),float(b)))
        gross=profit(D(plan.expected_entry),D(plan.take_profit))
        spread=abs(profit(D(plan.expected_entry),D(bid if d==1 else ask)))
        net=profit(D(plan.expected_entry)+d*slip,D(plan.take_profit)-d*slip)-fees
        if gross<=0 or net<=0:return "NET_REWARD_UNAVAILABLE"
        limit=D("0.35") if plan.trading_style=="SCALPING" else D("0.5")
        if (gross-net+spread)/(gross+spread)>limit:return "COST_TO_REWARD_LIMIT"
        return None
    except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError):
        return "COST_MODEL_UNAVAILABLE"
