"""Additional causal evidence required by each research style and method."""
from statistics import median
from functools import lru_cache
from .advanced import confirmed_pivot, impulse, update_pivots, analyze_with_insight
from .analysis_trace import stable_id
from .mtf_market import eligible_closed_bars
from .trading_styles import TradingStyle


def check(id, passed, observed=None, evidence_id=None):
    return {"id": id, "passed": bool(passed), "observed": observed, "evidence_id": evidence_id}


@lru_cache(maxsize=64)
def method_votes(candles, params):
    votes={}
    for method in ("wyckoff","smc","elliott"):
        result=analyze_with_insight(candles,method,dict(params))
        votes[method]=result.states[-1] if result.states else 0
    return votes


@lru_cache(maxsize=64)
def wave_direction(candles, radius):
    pivots=[]
    for i in range(len(candles)):
        update_pivots(pivots,confirmed_pivot(candles,i,radius))
    return impulse(pivots[-6:]) if len(pivots)>=6 else 0


def style_checks(style, slot, zone, frames, setup_tf, entry_tf, now, direction, params):
    """Only closed bars and evidence already known at decision time are accepted."""
    style = TradingStyle(style)
    bars = eligible_closed_bars(frames.get(setup_tf, {}).get("bars", ()), now)
    entry = eligible_closed_bars(frames.get(entry_tf, {}).get("bars", ()), now)
    if len(bars) < 12 or len(entry) < 6:
        return [check("style_history", False)]
    candles = [b.candle for b in bars]
    d = direction
    period = {TradingStyle.SCALPING: 8, TradingStyle.INTRADAY: 16, TradingStyle.SWING: 24}[style]
    prior = candles[-period-2:-2]
    if len(prior) < 8:
        return [check("style_history", False)]
    width = median(c.high-c.low for c in prior)
    last, prev = candles[-1], candles[-2]
    low, high = min(c.low for c in prior), max(c.high for c in prior)
    sweep = (prev.low < low and last.close > low) if d == 1 else (prev.high > high and last.close < high)
    eid = stable_id("style-evidence", style.value, setup_tf, bars[-1].opened_at_msc)
    checks = [check("style_closed_setup", last.time <= entry[-1].candle.time, setup_tf, eid)]
    if slot == "wyckoff":
        phase = "SOS / Phase D" if d == 1 else "SOW / Phase D"
        ctx = zone.context
        confirmed = any(e.get("kind") == phase and e.get("confirmed_at", "") >= zone.known_bar_time
                        for e in ctx.get("structure", ()))
        activity = last.volume >= median(c.volume for c in prior)
        checks += [check("range_sweep_recovery", sweep if style == TradingStyle.SCALPING
                         else bool(ctx.get("range_low") and ctx.get("range_high") and (confirmed or ctx.get("pending"))),
                         "broker tick activity only", eid),
                   check("relative_tick_activity", activity, last.volume, eid)]
        if style == TradingStyle.SWING:
            checks.append(check("swing_phase_confirmed", confirmed, phase, eid))
    elif slot == "smc":
        valid_zone = zone.kind in ("FVG", "OB") and not zone.context.get("provisional", False)
        displacement = (last.close-last.open)*d >= width * (0.7 if style == TradingStyle.SCALPING else 1)
        structure = any(e.get("kind") in ("BOS", "CHoCH") and
                        e.get("confirmed_at", "") >= zone.known_bar_time
                        for e in zone.context.get("structure", ()))
        checks += [check("confirmed_fvg_or_ob", valid_zone, zone.kind, zone.id),
                   check("style_displacement", displacement, width, eid),
                   check("liquidity_or_structure", sweep if style == TradingStyle.SCALPING else structure,
                         setup_tf, eid)]
    elif slot == "elliott":
        radius = {TradingStyle.SCALPING: 2, TradingStyle.INTRADAY: 3, TradingStyle.SWING: 4}[style]
        wave=wave_direction(tuple(candles),radius)
        checks += [check("confirmed_wave_degree", wave == d, radius, eid),
                   check("projection_anchors", len(zone.context.get("anchors", ())) == 6, None, zone.id)]
    elif slot == "hybrid":
        votes=method_votes(tuple(candles),tuple(sorted(params.items())))
        members = set(zone.context.get("methods", ()))
        agree = {k for k, v in votes.items() if v == d}
        checks += [check("independent_method_agreement", len(agree & members) >= 2, votes, zone.id),
                   check("no_opposing_method", -d not in votes.values(), votes, eid)]
    return checks
