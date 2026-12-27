"""Opt-in, versioned scalp research policies. Existing style policies stay unchanged."""
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache


class ScalpVariant(str, Enum):
    TREND = "TREND_SCALP"
    RANGE_REVERSAL = "RANGE_REVERSAL_SCALP"


@dataclass(frozen=True)
class ScalpPolicy:
    version: str
    variant: ScalpVariant
    reference_tfs: tuple = ("H1",)
    required_context_tfs: tuple = ("M15",)
    setup_tfs: tuple = ("M15", "M5")
    entry_tfs: tuple = ("M1", "M3", "M5")
    management_tfs: tuple = ("M1", "M3", "M5")
    max_hold_seconds: int = 1800
    session_required: bool = True


SCALP_POLICIES = {
    ScalpVariant.TREND.value: ScalpPolicy("trend-scalp-research-1.0", ScalpVariant.TREND),
    ScalpVariant.RANGE_REVERSAL.value: ScalpPolicy("range-reversal-scalp-research-1.0", ScalpVariant.RANGE_REVERSAL),
}
CONFIRMATIONS = ("SETUP_CLOSE_REQUIRED", "LOWER_TF_CONFIRMATION")
REPLAN_VERSION = "scalp-replan-research-1.0"


def scalp_policy(variant):
    if variant not in SCALP_POLICIES:
        raise ValueError("INVALID_SCALP_VARIANT")
    return SCALP_POLICIES[variant]


@lru_cache(maxsize=128)
def method_direction(candles, slot, params):
    from .advanced import analyze_with_insight
    result=analyze_with_insight(list(candles),slot,dict(params))
    return result.states[-1] if result.states else 0


def context_allows(variant, direction, matrix, zone, frames=None, now=0, slot=None):
    """H1 is informational. An unresolved opposing M15 blocks trend entries."""
    m15 = matrix.get("M15", {})
    if m15.get("state") != "READY":
        return False
    if variant == ScalpVariant.TREND.value:
        if m15.get("direction")==direction:return True
        if m15.get("direction")==-direction:return False
        from .mtf_market import eligible_closed_bars
        bars=eligible_closed_bars((frames or {}).get("M5",{}).get("bars",()),now)
        if not bars or slot not in ("wyckoff","smc","elliott","hybrid"):return False
        return method_direction(tuple(b.candle for b in bars),slot,tuple(sorted(zone.params.items())))==direction
    if variant == ScalpVariant.RANGE_REVERSAL.value:
        ctx = zone.context
        explicit=bool(ctx.get("range_low") is not None and ctx.get("range_high") is not None
                    and ctx["range_low"] < ctx["range_high"]
                    and (ctx.get("sweep_extreme") is not None or ctx.get("pending")))
        return explicit or bool((frames or {}).get("M5",{}).get("state")=="READY")
    return False
