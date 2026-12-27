"""Sanitized, stage-specific diagnostics for the native MT5 worker."""
import json
import time

REASONS = {
    "MT5_INITIALIZE": "MT5 initialization failed",
    "VERIFY_PORTABLE": "Portable terminal folder mismatch",
    "VERIFY_DEMO_ACCOUNT": "MT5 demo login required or account mismatch",
    "CATALOG_LOAD": "Broker catalog unavailable",
    "SYMBOL_SELECT": "Broker symbol could not be selected",
    "SYMBOL_INFO": "Symbol metadata unavailable",
    "TICK_LOAD": "Quote unavailable",
    "FORMING_BAR_LOAD": "Forming bar unavailable",
    "CLOSED_BAR_LOAD": "Closed history unavailable",
    "STRATEGY_ANALYSIS": "Strategy input or analysis unavailable",
    "ACCOUNT_READ": "Account information unavailable",
    "POSITIONS_READ": "Positions unavailable",
    "ORDERS_READ": "Pending orders unavailable",
    "HISTORY_READ": "Broker history unavailable",
    "RESEARCH_PROFIT_CALC": "Research profit estimate unavailable",
    "RESEARCH_MARGIN_CALC": "Research margin estimate unavailable",
    "STATE_WRITE": "Local state write failed",
    "SSE_PUBLISH": "Stream publication failed",
}

class StageError(RuntimeError):
    def __init__(self, stage, code=None, kind="RuntimeError", reason=None):
        self.stage, self.code, self.kind = stage, code, kind
        self.reason = reason or REASONS[stage]
        super().__init__(self.reason)

def sdk(mt, stage, fn, *args, allow_empty=False, **kwargs):
    try:
        result = fn(*args, **kwargs)
    except Exception as exc:
        try: code = mt.last_error()[0]
        except Exception: code = None
        raise StageError(stage, code if isinstance(code, int) else None, type(exc).__name__) from None
    if result is None or (result is False and not allow_empty):
        try: code = mt.last_error()[0]
        except Exception: code = None
        raise StageError(stage, code if isinstance(code, int) else None) from None
    return result

SESSION_CODES = frozenset({
    "INITIALIZATION_FAILED", "BROKER_DISCONNECTED", "LOGIN_REQUIRED", "PORTABLE_MISMATCH",
    "ACCOUNT_MISMATCH", "EXPECTED_REAL_ACCOUNT", "INVESTOR_READ_ONLY_REQUIRED",
    "SYMBOL_UNAVAILABLE", "CATALOG_UNAVAILABLE", "INVALID_SELECTION", "MARKET_DATA_UNAVAILABLE",
})

SESSION_CHECK_FIELDS = ("terminal_connected","account_present","portable_matches","login_matches",
                        "server_matches","real_account","trade_allowed_false")

def safe_session_checks(value):
    if not isinstance(value,dict):return {}
    return {k:value[k] for k in SESSION_CHECK_FIELDS if k in value and
            (value[k] is None or isinstance(value[k],bool))}

class Diagnostics:
    def __init__(self, slot):
        self.slot, self.last, self.counts = slot, {}, {}

    def session(self, code):
        code = code if code in SESSION_CODES else "MARKET_DATA_UNAVAILABLE"
        key = ("VERIFY_REAL_SESSION", code)
        self.counts[key] = self.counts.get(key, 0) + 1
        now = time.time()
        detail = {"stage": key[0], "reason_code": code, "time": now, "retry": self.counts[key]}
        if now-self.last.get(key, 0) >= 30:
            print(json.dumps({"slot": self.slot, **detail}), flush=True)
            self.last[key] = now
        return detail

    def record(self, error):
        stage = error.stage if isinstance(error, StageError) else "STRATEGY_ANALYSIS"
        code = error.code if isinstance(error, StageError) else None
        kind = error.kind if isinstance(error, StageError) else type(error).__name__
        key = (stage, code, kind)
        self.counts[key] = self.counts.get(key, 0) + 1
        now = time.time()
        if now-self.last.get(key, 0) >= 30:
            print(json.dumps({"slot": self.slot, "stage": stage, "error_code": code,
                              "exception_type": kind, "time": now, "retry": self.counts[key]}), flush=True)
            self.last[key] = now
        return {"stage": stage, "error_code": code, "exception_type": kind,
                "time": now, "retry": self.counts[key]}
