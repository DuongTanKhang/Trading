"""Conservative, quote-only recovery state for simulation positions."""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from datetime import datetime, timezone


class ShadowPositionState(str, Enum):
    OPEN = "OPEN"
    SUSPENDED_NO_FEED = "SUSPENDED_NO_FEED"
    RECOVERING = "RECOVERING"
    CLOSED_VERIFIED = "CLOSED_VERIFIED"
    UNRESOLVED_PATH = "UNRESOLVED_PATH"


@dataclass(frozen=True)
class RecoveryAssessment:
    status: ShadowPositionState
    reason: str
    last_verified_tick_msc: int | None
    evidence_ids: tuple[str, ...]
    estimated_net_pnl: Decimal | None = None


def read_mt5_ticks(mt, symbol, start, end, offset):
    """Read one bounded SDK interval in the verified timestamp coordinate."""
    if offset is None or not 0 < end-start <= 60000:
        raise ValueError("HISTORICAL_WINDOW_UNVERIFIED")
    utc=lambda ms:datetime.fromtimestamp((ms+offset)/1000,tz=timezone.utc)
    raw=mt.copy_ticks_range(symbol,utc(start),utc(end),mt.COPY_TICKS_INFO)
    if raw is None:raise ValueError("HISTORICAL_TICKS_UNAVAILABLE")
    if len(raw)>20000:raise ValueError("HISTORICAL_TICK_LIMIT")
    ticks=[]
    for row in raw:
        stamp=int(row["time_msc"])-offset
        if start<=stamp<end:
            ticks.append((stamp,float(row["bid"]),float(row["ask"])))
    return ticks


def historical_estimate(trade,ticks,start,end):
    """An MT5 history response alone cannot certify a complete tick path.

    Preserve source order, including distinct quotes at the same millisecond.
    Never promote this result to a verified close or a learning sample.
    """
    from math import isfinite
    if not ticks:return {"quality":"HISTORICAL_ESTIMATE","reason":"NO_TICKS","count":0}
    previous=start
    max_gap=0
    hit=None
    d=1 if trade["direction"]=="BUY" else -1
    for stamp,bid,ask in ticks:
        if not start<=stamp<end or stamp<previous or not all(map(isfinite,(bid,ask))) or not 0<bid<=ask:
            return {"quality":"HISTORICAL_ESTIMATE","reason":"INVALID_TICK_PATH","count":len(ticks)}
        max_gap=max(max_gap,stamp-previous)
        previous=stamp
        price=bid if d==1 else ask
        if hit is None:
            reason="STOP_LOSS" if (price-trade["sl"])*d<=0 else "TAKE_PROFIT" if (price-trade["tp"])*d>=0 else None
            if reason:hit={"reason":reason,"time_msc":stamp,"quote":price}
    return {"quality":"HISTORICAL_ESTIMATE","reason":"COVERAGE_NOT_CERTIFIED","count":len(ticks),
            "max_gap_ms":max(max_gap,end-previous),"first_exit_estimate":hit}
