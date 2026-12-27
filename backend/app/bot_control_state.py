"""Control intent is independent of the current entry decision."""
from enum import Enum


class Action(str, Enum):
    WAIT = "WAIT"
    DISARM = "DISARM"
    CHECK = "CHECK"


TRANSIENT_ENTRY_BLOCKS = frozenset({
    "SPREAD_LIMIT", "SPREAD_OUTLIER", "SPREAD_DISTRIBUTION_REQUIRED", "CALENDAR_UNVERIFIED",
    "MARKET_SESSION_CLOSED", "SESSION_CUTOFF", "TARGET_UNVERIFIED", "TARGET_REACHED",
    "MAINTENANCE_RESTRICTED",
    "WAIT_SETUP_REACTION", "WAIT_ENTRY_STRUCTURE", "WAIT_ZONE_REACTION",
    "ENTRY_CONFIRMATION_REQUIRED", "COST_TO_REWARD_LIMIT", "NET_REWARD_UNAVAILABLE",
    "MIN_LOT_EXCEEDS_BUDGET", "POSITION_OPEN",
})


def classify(code):
    if code in TRANSIENT_ENTRY_BLOCKS:
        return Action.WAIT
    if code in ("READY", None):
        return Action.CHECK
    return Action.DISARM


def control_state(armed, running):
    return "RUNNING_REQUESTED" if running and armed else "ARMED" if armed else "DISARMED"
