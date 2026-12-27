"""Bounded pre-send revalidation for the scalp research policy."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class ReplanDecision:
    allowed: bool
    reason: str


def may_replan(*, now_msc, expires_at_msc, zone_active, confirmation_valid, quote_fresh,
               original_entry, current_entry, allowed_drift, send_ever_entered, revision=0):
    if send_ever_entered:return ReplanDecision(False,"RECONCILIATION_REQUIRED")
    if not zone_active or not confirmation_valid:return ReplanDecision(False,"SETUP_INVALIDATED")
    if now_msc >= expires_at_msc:return ReplanDecision(False,"ENTRY_EXPIRED")
    if not quote_fresh:return ReplanDecision(False,"STALE_TICK")
    try:
        old,new,cap=map(lambda x:Decimal(str(x)),(original_entry,current_entry,allowed_drift))
        if not all(x.is_finite() for x in (old,new,cap)) or min(old,new)<=0 or cap<0:
            raise ValueError()
    except (ValueError,InvalidOperation):
        return ReplanDecision(False,"INVALID_QUOTE")
    if abs(new-old)>cap:return ReplanDecision(False,"MISSED_ENTRY")
    if revision>=3:return ReplanDecision(False,"REPLAN_LIMIT")
    return ReplanDecision(True,"REVALIDATE_PLAN")


def drift_limit(tick_size, median_range):
    """Research hypothesis, expressed in instrument units."""
    return min(2*Decimal(str(tick_size)),Decimal("0.05")*Decimal(str(median_range)))
