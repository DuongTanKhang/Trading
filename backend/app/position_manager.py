"""Pure, versioned position decisions. Broker adapters must independently revalidate actions."""
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_CEILING
from .position_sizing import D
from .trading_styles import MANAGEMENT_VERSION


@dataclass(frozen=True)
class PositionIntent:
    plan_id: str
    trading_style: str
    style_version: str
    strategy_version: str
    setup_id: str
    entry_timeframe: str
    management_timeframes: tuple[str, ...]
    direction: str
    initial_stop: float
    final_target: float
    setup_invalidation: float
    opened_at_msc: int
    max_hold_until_msc: int
    session_cutoff_msc: int | None
    initial_risk_money: str
    cost_model_id: str
    management_policy_version: str
    scalp_variant: str = ""
    confirmation_policy_version: str = ""
    entry_confirmation_id: str | None = None
    original_thesis: dict | None = None


def position_intent(plan, opened_at_msc, risk_money):
    """Snapshot the policy at the actual fill time, never at zone creation."""
    if opened_at_msc<=0 or not plan["trading_style"] or plan["max_hold_seconds"]<=0:
        raise ValueError("INVALID_POSITION_INTENT")
    return PositionIntent(plan["id"],plan["trading_style"],plan["style_version"],plan["strategy_version"],
        plan["setup_id"],plan["entry_timeframe"],tuple(plan["management_timeframes"]),plan["direction"],
        plan["stop_loss"],plan["take_profit"],plan["setup_invalidation"],opened_at_msc,
        opened_at_msc+int(plan["max_hold_seconds"])*1000,plan.get("session_cutoff_msc"),
        str(risk_money),plan.get("cost_model_id",""),plan["management_policy_version"],
        plan.get("scalp_variant",""),plan.get("confirmation_policy_version",""),
        plan.get("entry_confirmation_id"),plan.get("entry_evidence"))


@dataclass(frozen=True)
class ManagementSnapshot:
    position_id: str
    now_msc: int
    fresh: bool
    broker_owned: bool
    calendar_verified: bool
    direction: int
    entry: object
    current_sl: object
    current_tp: object
    bid: object
    ask: object
    opened_at_msc: int
    max_hold_until_msc: int
    cutoff_msc: int | None
    thesis_invalidated: bool = False
    evidence_id: str | None = None
    proposed_structural_sl: object = None
    min_stop_distance: object = 0
    tick_size: object = 0
    structural_trailing_enabled: bool = False


@dataclass(frozen=True)
class Action:
    kind: str
    reason: str
    evidence_id: str | None = None
    stop: object = None
    policy_version: str = MANAGEMENT_VERSION


def round_stop(price, tick, direction):
    p, t = D(price), D(tick)
    if t <= 0 or direction not in (-1, 1):
        raise ValueError("INVALID_GRID")
    return (p/t).to_integral_value(rounding=ROUND_FLOOR if direction == 1 else ROUND_CEILING)*t


def structural_stop_allowed(s, proposed):
    try:
        d = s.direction
        sl, tp, bid, ask, gap, tick = map(D, (s.current_sl, s.current_tp, s.bid, s.ask,
                                               s.min_stop_distance, s.tick_size))
        p = round_stop(proposed, tick, d)
        quote = bid if d == 1 else ask
        return (d in (-1, 1) and 0 < bid <= ask and sl > 0 and tp > 0 and gap >= 0
                and p > 0 and (p-sl)*d > 0 and (quote-p)*d >= gap and (tp-p)*d > 0)
    except (ValueError, ArithmeticError, TypeError):
        return False


def decide_management(s):
    if not s.broker_owned:
        return Action("HOLD", "OWNERSHIP_UNVERIFIED")
    if not s.fresh or not s.calendar_verified:
        return Action("HOLD", "DATA_OR_SESSION_UNVERIFIED")
    try:
        bid, ask, entry, sl, tp = map(D, (s.bid, s.ask, s.entry, s.current_sl, s.current_tp))
        if (s.direction not in (-1, 1) or min(bid, entry, sl, tp) <= 0 or ask < bid
                or s.opened_at_msc <= 0 or s.now_msc < s.opened_at_msc
                or s.max_hold_until_msc <= s.opened_at_msc):
            return Action("HOLD", "PROTECTION_UNVERIFIED")
        if s.cutoff_msc is not None and s.now_msc >= s.cutoff_msc:
            return Action("EXIT_REMAINDER", "SESSION_CUTOFF")
        if s.now_msc >= s.max_hold_until_msc:
            return Action("EXIT_REMAINDER", "MAX_HOLD_REACHED")
        if s.thesis_invalidated and s.evidence_id:
            return Action("EXIT_REMAINDER", "CONFIRMED_THESIS_INVALIDATION", s.evidence_id)
        if (s.structural_trailing_enabled and s.proposed_structural_sl is not None and s.evidence_id
                and structural_stop_allowed(s, s.proposed_structural_sl)):
            return Action("TIGHTEN_SL", "CONFIRMED_PROTECTED_STRUCTURE", s.evidence_id,
                          round_stop(s.proposed_structural_sl, s.tick_size, s.direction))
    except (ValueError, ArithmeticError, TypeError):
        return Action("HOLD", "INVALID_QUOTE")
    return Action("HOLD", "THESIS_STILL_VALID")


def split_volume(volume, fraction, volume_min, volume_step):
    try:
        v, f, low, step = map(D, (volume, fraction, volume_min, volume_step))
        if not (v > 0 and 0 < f < 1 and low > 0 and step > 0):
            return None
        close = (v*f/step).to_integral_value(rounding=ROUND_FLOOR)*step
        remain = v-close
        if close < low or remain < low or close % step or remain % step:
            return None
        return close, remain
    except (ValueError, ArithmeticError, TypeError):
        return None


def break_even_price(*, direction, entry, tick_size, low, high, net_at_price, max_steps=100000):
    """Find a cost-inclusive break-even on the broker grid using a monotone net P&L callback."""
    try:
        d, t, lo, hi = direction, D(tick_size), D(low), D(high)
        if d not in (-1, 1) or t <= 0 or lo <= 0 or hi < lo or D(entry) <= 0:
            return None
        from decimal import ROUND_CEILING, ROUND_FLOOR
        a = int((lo/t).to_integral_value(rounding=ROUND_CEILING))
        b = int((hi/t).to_integral_value(rounding=ROUND_FLOOR))
        if a > b or b-a > max_steps:
            return None
        # Search in the direction of profit. Callback includes realized P&L and all remaining costs.
        if D(net_at_price((b if d == 1 else a)*t)) < 0:
            return None
        while a < b:
            mid = (a+b)//2 if d == 1 else (a+b+1)//2
            net = D(net_at_price(mid*t))
            if d == 1:
                if net >= 0: b = mid
                else: a = mid+1
            else:
                if net >= 0: a = mid
                else: b = mid-1
        return a*t if D(net_at_price(a*t)) >= 0 else None
    except (ValueError, ArithmeticError, TypeError):
        return None


def observed_structure(frames, timeframes, direction, invalidation, opened, now):
    """Require a newly closed management bar; unconfirmed pivots never change protection."""
    from .mtf_market import eligible_closed_bars
    from .advanced import confirmed_pivot
    from .analysis_trace import stable_id
    for tf in timeframes:
        bars=eligible_closed_bars(frames.get(tf, {}).get("bars", ()), now)
        if len(bars)<5 or bars[-1].closed_at_msc<=opened:
            continue
        last=bars[-1]
        if invalidation and (last.candle.close-float(invalidation))*direction<=0:
            return True,stable_id("management-break",tf,last.opened_at_msc),None
    for tf in timeframes:
        bars=eligible_closed_bars(frames.get(tf, {}).get("bars", ()), now)
        candles=[b.candle for b in bars[-8:]]
        for i in range(len(candles)-1,3,-1):
            pivot=confirmed_pivot(candles,i,2)
            if pivot and pivot.kind==-direction and bars[-len(candles)+pivot.index].opened_at_msc>opened:
                return False,stable_id("management-pivot",tf,bars[-len(candles)+pivot.index].opened_at_msc),pivot.price
    return False,None,None
