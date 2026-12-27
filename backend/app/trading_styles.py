"""Versioned research policies. Durations are hypotheses, not optimal holds."""
from dataclasses import dataclass
from enum import Enum


class TradingStyle(str, Enum):
    SCALPING = "SCALPING"
    INTRADAY = "INTRADAY"
    SWING = "SWING"


@dataclass(frozen=True)
class StylePolicy:
    version: str
    context_tfs: tuple[str, ...]
    setup_tfs: tuple[str, ...]
    entry_tfs: tuple[str, ...]
    management_tfs: tuple[str, ...]
    max_hold_seconds: int
    overnight_allowed: bool
    requires_session_calendar: bool
    reaction_max_age_seconds: int


STYLE_POLICIES = {
    TradingStyle.SCALPING: StylePolicy("scalp-lab-1.0", ("H1", "M30", "M15"), ("M15", "M5"),
        ("M1", "M3", "M5"), ("M1", "M3", "M5"), 1800, False, True, 180),
    TradingStyle.INTRADAY: StylePolicy("intraday-lab-1.0", ("H4", "H1"), ("H1", "M30", "M15"),
        ("M5", "M3", "M1"), ("M5", "M15", "M30"), 43200, False, True, 1800),
    TradingStyle.SWING: StylePolicy("swing-lab-1.0", ("W1", "D1", "H4"), ("H4", "H1"),
        ("M30", "M15", "M5"), ("H1", "H4", "D1"), 1209600, True, True, 21600),
}

STYLE_VERSION = "multi-style-3.0"
MANAGEMENT_VERSION = "position-management-1.0"


def get_style_policy(style):
    return STYLE_POLICIES[TradingStyle(style)]


def policy_frames(style):
    p = get_style_policy(style)
    return tuple(dict.fromkeys((*p.context_tfs, *p.setup_tfs, *p.entry_tfs, *p.management_tfs)))


def style_config(style):
    p=get_style_policy(style)
    return dict(active_style=TradingStyle(style).value, style_version=p.version,
                management_policy_version=MANAGEMENT_VERSION, version=STYLE_VERSION,
                policy="DYNAMIC_RISK_V1", context_timeframes=list(p.context_tfs),
                setup_timeframe=p.setup_tfs[0], entry_timeframes=list(p.entry_tfs), demo_direct=False,
                scalp_variant=None,scalp_confirmation=None,scalp_policy_version=None)
