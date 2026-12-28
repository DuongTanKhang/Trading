"""Broker-unit spread checks shared by preview and demo execution."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


class SpreadError(ValueError):
    pass


def decimal_value(value):
    if value is None or isinstance(value, bool):
        raise SpreadError("INVALID_NUMBER")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise SpreadError("INVALID_NUMBER") from exc
    if not result.is_finite():
        raise SpreadError("INVALID_NUMBER")
    return result


@dataclass(frozen=True)
class SpreadQuote:
    bid: Decimal
    ask: Decimal
    point: Decimal
    tick_size: Decimal
    price: Decimal
    points: Decimal
    ticks: Decimal
    bps: Decimal
    time_msc: int

    def public(self):
        return {k: str(v) if isinstance(v, Decimal) else v for k, v in vars(self).items()}


def make_spread_quote(tick, info, now_msc, max_age_msc):
    try:
        bid, ask, point, size = map(decimal_value, (tick.bid, tick.ask, info.point, info.trade_tick_size))
        stamp = int(tick.time_msc)
        if not 0 < bid <= ask or point <= 0 or size <= 0:
            raise SpreadError("INVALID_QUOTE_OR_SYMBOL_SPEC")
        if not 0 <= now_msc - stamp <= max_age_msc:
            raise SpreadError("STALE_TICK")
        price = ask - bid
        return SpreadQuote(bid, ask, point, size, price, price / point, price / size,
                           price / ((bid + ask) / 2) * 10000, stamp)
    except (AttributeError, TypeError, OverflowError) as exc:
        raise SpreadError("INVALID_QUOTE_OR_SYMBOL_SPEC") from exc


@dataclass(frozen=True)
class SpreadDecision:
    passed: bool
    code: str
    details: dict


def check_distribution(quote, obs, now, scope, fingerprint, multiplier="1.5", min_samples=20, native_evidence=None):
    details=quote.public()
    try:
        obs=obs or {}
        count=int(obs.get("count",0))
        if (not scope or not fingerprint or obs.get("scope")!=scope or obs.get("fingerprint")!=fingerprint
            or not (obs.get("source")=="OBSERVED_BID_ASK" and not native_evidence or
                    native_evidence and obs.get("source")=="NATIVE_OBSERVED_DISTRIBUTION" and
                    obs.get("evidence_id")==native_evidence) or count<max(20,int(min_samples))
            or int(obs.get("coverage_ms",0))<5000
            or not int(obs["session_start_msc"])<=now<int(obs["session_end_msc"])
            or not 0<=now-int(obs["observed_at_msc"])<=30000
            or not 0<=now-int(obs["last_tick_msc"])<=30000
            or int(obs["last_tick_msc"])>=quote.time_msc):
            return SpreadDecision(False,"SPREAD_DISTRIBUTION_REQUIRED",details)
        p95=decimal_value(obs["p95_bps"])
        multiplier=decimal_value(multiplier)
        if p95<=0 or multiplier<=0:return SpreadDecision(False,"SPREAD_DISTRIBUTION_REQUIRED",details)
        details.update(count=count,p95_bps=str(p95),outlier_cap_bps=str(p95*multiplier),
                       coverage_ms=obs["coverage_ms"])
        if quote.bps>p95*multiplier:return SpreadDecision(False,"SPREAD_OUTLIER",details)
        return SpreadDecision(True,"READY",details)
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return SpreadDecision(False,"SPREAD_EVIDENCE_INVALID",details)


def check_spread(quote, policy, observations, now_msc, expected_scope, expected_fingerprint,
                 require_distribution=False,native_evidence=None):
    details = quote.public()
    try:
        if not policy or policy.get("approved") is not True:
            return SpreadDecision(False, "SPREAD_POLICY_REQUIRED", details)
        if policy.get("scope") != expected_scope or policy.get("fingerprint") != expected_fingerprint:
            return SpreadDecision(False, "SPREAD_POLICY_SCOPE_CHANGED", details)
        mode = policy.get("mode")
        if mode == "NORMALIZED_V1":
            cap = decimal_value(policy["max_bps"])
            if cap <= 0:
                raise SpreadError("INVALID_SPREAD_CAP")
            details.update(cap_bps=str(cap), equivalent_cap_points=str(
                cap / 10000 * (quote.bid + quote.ask) / 2 / quote.point))
            if quote.bps > cap:
                return SpreadDecision(False, "SPREAD_LIMIT", details)
            if policy.get("max_price") is not None:
                cap_price = decimal_value(policy["max_price"])
                if cap_price <= 0:
                    raise SpreadError("INVALID_SPREAD_CAP")
                details["cap_price"] = str(cap_price)
                if quote.price > cap_price:
                    return SpreadDecision(False, "SPREAD_LIMIT", details)
        elif mode == "LEGACY_POINTS_V1":
            cap = decimal_value(policy["max_points"])
            if cap <= 0:
                raise SpreadError("INVALID_SPREAD_CAP")
            details["cap_points"] = str(cap)
            if quote.points > cap:
                return SpreadDecision(False, "SPREAD_LIMIT", details)
        else:
            return SpreadDecision(False, "SPREAD_POLICY_UNSUPPORTED", details)
        if require_distribution:
            dist=check_distribution(quote,observations,now_msc,expected_scope,expected_fingerprint,
                                    policy.get("p95_multiplier","1.5"),policy.get("min_samples",20),native_evidence)
            details.update(dist.details)
            if not dist.passed:return SpreadDecision(False,dist.code,details)
        return SpreadDecision(True, "READY", details)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return SpreadDecision(False, "SPREAD_EVIDENCE_INVALID", details)


def evaluate_spread(cfg, tick, info, now_msc, require_distribution=False):
    """Only worker-resolved policies enter execution. Legacy caps retain their original units."""
    try:
        quote = make_spread_quote(tick, info, now_msc, int(cfg["max_tick_age_sec"]) * 1000)
        policy = cfg.get("spread_policy")
        if policy is None:
            policy = {"approved": True, "mode": "LEGACY_POINTS_V1", "scope": "legacy",
                      "fingerprint": "legacy", "max_points": cfg["max_spread_points"]}
            scope = fingerprint = "legacy"
        else:
            binding = cfg.get("research_binding") or {}
            scope, fingerprint = binding.get("spread_scope"), binding.get("fingerprint")
        return check_spread(quote, policy, cfg.get("spread_observations"), now_msc,
                            scope, fingerprint, require_distribution,cfg.get("_native_spread_evidence"))
    except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
        return SpreadDecision(False, str(exc) if isinstance(exc, SpreadError) else "SPREAD_EVIDENCE_INVALID", {})


def approved_policy(store, scope, fingerprint):
    row = store.latest("spread_policy", scope)
    if row and row.get("fingerprint") == fingerprint and row.get("scope") == scope:
        return row
    return None


def spread_proposal(quote, observations, profile, now_msc):
    """Advisory only. A reviewed cap is fixed separately by approve_normalized."""
    from decimal import ROUND_CEILING
    if not profile or (profile.get("cost") or {}).get("status") != "VERIFIED":
        return {"status": "COST_EVIDENCE_REQUIRED"}
    if not quote:
        return {"status": "QUOTE_REQUIRED"}
    scope, fingerprint = profile.get("scope"), profile.get("fingerprint")
    # Validate the historical sample without testing the current spread against it.
    from dataclasses import replace
    valid = check_distribution(replace(quote, bps=Decimal(0)), observations,
                               now_msc, scope, fingerprint, "1")
    if not valid.passed:
        return {"status": valid.code}
    p95 = decimal_value(observations["p95_bps"])
    cap = p95.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    return {"status": "PENDING_APPROVAL", "max_bps": str(cap), "max_price": None,
            "p95_bps": str(p95), "sample_count": int(observations["count"]),
            "coverage_ms": int(observations["coverage_ms"]),
            "source": "OBSERVED_P95_ROUNDED_UP_0_01_BPS", "cost_source":
            (profile.get("cost") or {}).get("model_source")}


def approve_normalized(store, scope, fingerprint, max_bps, max_price=None):
    from .analysis_trace import stable_id
    cap = decimal_value(max_bps)
    price = decimal_value(max_price) if max_price is not None else None
    if cap <= 0 or (price is not None and price <= 0):
        raise SpreadError("INVALID_SPREAD_CAP")
    row = {"approved": True, "mode": "NORMALIZED_V1", "scope": scope, "fingerprint": fingerprint,
           "max_bps": str(cap), "max_price": str(price) if price is not None else None,
           "min_samples": 20, "p95_multiplier": "1.5", "version": "spread-1.0",
           "source": "OPERATOR_APPROVED"}
    row["id"] = stable_id(row)
    store.put("spread_policy", scope, row["id"], row)
    return row
