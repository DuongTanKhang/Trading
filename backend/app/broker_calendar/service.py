"""Background collection and review. No MT5 session or order methods are used here."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from threading import Lock
import time
import uuid
from . import compiler
from .models import DatedCalendarProposal, digest
from .native import request_id
from .providers import hfm
from .providers.base import SourceError
from .repository import CalendarRepository, scope_id

SOURCE_TTL = 6*3600000
TEMPLATE_TTL = 90000


def failure_delay(reason):
    # Retry transient transport failures sooner. Respect access denials and challenges.
    return 60000 if reason in ("SOURCE_NETWORK_ERROR", "SOURCE_TLS_OR_NETWORK_TIMEOUT",
                               "SOURCE_TLS_ERROR", "SOURCE_TIMEOUT") else 300000


def now_ms():
    return int(time.time()*1000)


def context_for(slot):
    from ..bot_api import scope, research_profile
    from .. import quad_market as market
    try:
        key, view, real, _ = scope(slot)
        profile = research_profile(slot, key, view)
        if not profile or not profile.get("fingerprint"):
            return None
        meta = profile.get("metadata") or {}
        server = meta.get("server")
        if not server or meta.get("symbol") != key[2]:
            return None
        identity = {"fingerprint": profile["fingerprint"], "stream_id": view.get("stream_id"),
                    "stream_epoch": view.get("stream_epoch"), "generation": view.get("generation")}
        identity["request_id"] = request_id(key[0], server, key[2], identity["stream_id"],
                                            identity["stream_epoch"], identity["generation"])
        row = market.read(slot, "calendar-template", {}) or {}
        bound = (row.get("account_key") == key[0] and row.get("server") == server and
                 row.get("symbol") == key[2] and row.get("fingerprint") == identity["fingerprint"] and
                 row.get("request_id") == identity["request_id"] and
                 all(row.get(k) == identity[k] for k in ("stream_id", "stream_epoch", "generation")) and
                 0 <= now_ms()-row.get("sample_utc_ms", 0) <= TEMPLATE_TTL)
        return {"slot": slot, "account": key[0], "server": server, "symbol": key[2],
                "fingerprint": profile["fingerprint"], "metadata": meta, "identity": identity,
                "template": row if bound else None, "real": real,
                "time_proof": view.get("bot_time_verification") or {},
                "scope": scope_id(key[0], server, key[2], profile["fingerprint"], slot)}
    except Exception:
        return None


def weekly_hash(template):
    return digest({"trade": compiler.weekly_rows(template["trade"]),
                   "quote": compiler.weekly_rows(template["quote"])})


def binding_for(ctx):
    if not ctx:
        return None
    return {"slot": ctx["slot"], "server": ctx["server"], "fingerprint": ctx["fingerprint"],
            **{k: ctx["identity"][k] for k in ("stream_id", "stream_epoch", "generation")},
            "time_proof": ctx["time_proof"]}


def schedule_connected():
    from ..advanced import IDS
    for slot in IDS:
        ctx = context_for(slot)
        if ctx:
            service.ensure(ctx)


def clock_matches(template):
    if not template or not template.get("clock_verified") or not template.get("clock_binding"):
        return False
    try:
        from datetime import datetime, timezone
        stamp = template["sample_utc_ms"]
        day = datetime.fromtimestamp(stamp/1000, timezone.utc).date()
        expected = compiler.server_offset(day)
        observed = template["observed_server_offset_ms"]
        native = template["trade_server_ms"]-stamp
        return (expected is not None and abs(observed-expected*1000) <= 2000 and
                abs(native-observed) <= 2000)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def make_proposal(ctx, documents, offset, overrides, maintenance, created, notices=()):
    template = ctx["template"]
    if not template or not clock_matches(template):
        raise ValueError("WAIT_NATIVE_CLOCK")
    compiled = compiler.compile_calendar(template, overrides, offset, maintenance)
    if not compiled["coverage"]:
        raise ValueError("COVERAGE_INCOMPLETE")
    wh = weekly_hash(template)
    semantics = {**compiled, "weekly_hash": wh, "provider": hfm.VERSION,
                 "overrides": [asdict(o) for o in overrides], "maintenance": maintenance,
                 "published_offset_seconds": offset, "notices": list(notices)}
    return DatedCalendarProposal({
        "schema": 3, "scope": ctx["scope"], "server": ctx["server"], "symbol": ctx["symbol"],
        "fingerprint": ctx["fingerprint"], "identity": ctx["identity"], "created_at_msc": created,
        "known_at_msc": created, "weekly_hash": wh, "clock_binding": template["clock_binding"],
        "clock_sample_utc_ms": template["sample_utc_ms"], "provider": hfm.VERSION,
        "sources": [asdict(doc) for doc, _ in documents],
        "overrides": [asdict(o) for o in overrides], "published_offset_seconds": offset,
        "maintenance": maintenance, "notices": list(notices), "material": digest(semantics), **compiled})


class CalendarService:
    def __init__(self, repo=None, collect=hfm.collect, current=context_for):
        self.repo = repo or CalendarRepository()
        self.collect, self.current = collect, current
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="broker-calendar")
        self.lock = Lock()
        self.running, self.attempts, self.cache, self.fetching = set(), {}, {}, set()
        self.failures, self.requests = {}, {}

    def ensure(self, ctx, force=False):
        if not ctx:
            return None, False
        scope = ctx["scope"]
        stamp = now_ms()
        with self.lock:
            if scope in self.running or stamp-self.attempts.get(scope, 0) < (60000 if force else 30000):
                return self.requests.get(scope), False
            self.running.add(scope)
            self.attempts[scope] = stamp
            self.requests[scope] = uuid.uuid4().hex
            rid = self.requests[scope]
        self.pool.submit(self._run, ctx, force)
        return rid, True

    def _fetch(self, url, allowed, force=False):
        # Cache public bytes across slots; never send account or terminal data.
        with self.lock:
            entry = self.cache.get(url)
            if entry and now_ms()-entry[0] < (60000 if force else SOURCE_TTL):
                return entry[1]
            failure = self.failures.get(url)
            if failure and now_ms()-failure[0] < failure_delay(failure[1]):
                raise SourceError(failure[1])
            if url in self.fetching:
                raise SourceError("FETCHING_OFFICIAL_SCHEDULE")
            self.fetching.add(url)
        try:
            from .providers.base import fetch_public
            result = fetch_public(url, allowed)
            self.repo.put_document(*result)
            with self.lock:
                self.cache[url] = (now_ms(), result)
                self.failures.pop(url, None)
            return result
        except SourceError as exc:
            with self.lock:
                self.failures[url] = (now_ms(), str(exc))
            raise
        finally:
            with self.lock:
                self.fetching.discard(url)

    def _run(self, ctx, force):
        scope = ctx["scope"]
        status = {"state": "WAIT_MT5_WEEKLY_TEMPLATE"}
        proposal = None
        documents = ()
        material = None
        fetched, attempted = [], []
        failed_url = None
        try:
            group = hfm.asset_group(ctx["symbol"], ctx["metadata"])
            if not hfm.matches_server(ctx["server"]) or not group:
                status = {"state": "UNSUPPORTED_PROVIDER"}
            elif not ctx["template"]:
                status = {"state": "WAIT_MT5_WEEKLY_TEMPLATE", "invalidates": True}
            elif not clock_matches(ctx["template"]):
                status = {"state": "WAIT_NATIVE_CLOCK", "invalidates": True}
            else:
                def fetch(url, allowed):
                    nonlocal failed_url
                    attempted.append(url)
                    try:
                        item = self._fetch(url, allowed, force)
                    except SourceError:
                        failed_url = url
                        raise
                    fetched.append(asdict(item[0]))
                    return item
                documents, offset, overrides, maintenance, notices = self.collect(group, ctx["symbol"], fetch=fetch)
                p = make_proposal(ctx, documents, offset, overrides, maintenance, now_ms(), notices)
                if not any(end > now_ms() for _, end in p.payload["coverage"]):
                    raise ValueError("COVERAGE_INCOMPLETE")
                material = p.payload["material"]
                prior = self.repo.head(scope) or {}
                old = self.repo.proposal(prior["proposal_id"]) if prior.get("proposal_id") else None
                if (old and old["material"] == material and old["identity"] == ctx["identity"] and
                        old["clock_binding"] == p.payload["clock_binding"] and
                        old["sources"] == p.payload["sources"] and
                        0 <= now_ms()-old["created_at_msc"] < 540000):
                    proposal = old
                else:
                    proposal = p.payload
                status = {"state": "PROPOSAL_READY", "provider": hfm.VERSION,
                          "material": material, "maintenance_conflict": len(set(maintenance)) > 1,
                          "notices": notices + ([] if any(a <= now_ms() < b for a,b in p.payload["coverage"])
                                                else ["CURRENT_DATE_NOT_COVERED"]),
                          "coverage_note": "PUBLISHED_DATE_COLUMNS_ONLY",
                          "applicability": "OPERATOR_REVIEW_REQUIRED"}
        except SourceError as exc:
            reason = str(exc)
            network = reason.startswith("HTTP_") or reason in (
                "SOURCE_NETWORK_ERROR", "SOURCE_TLS_OR_NETWORK_TIMEOUT", "SOURCE_TLS_ERROR", "SOURCE_TIMEOUT",
                "SOURCE_ACCESS_CHALLENGE", "FETCHING_OFFICIAL_SCHEDULE")
            status = {"state": ("FETCHING_OFFICIAL_SCHEDULE" if reason == "FETCHING_OFFICIAL_SCHEDULE"
                      else "OFFICIAL_SOURCE_UNAVAILABLE" if network else "SOURCE_CONFLICT"), "reason": reason,
                      "invalidates": not network or reason == "SOURCE_ACCESS_CHALLENGE"}
            if failed_url:
                with self.lock:
                    failure = self.failures.get(failed_url)
                status["failed_url"] = failed_url
                if failure:
                    status["retry_after_msc"] = failure[0] + failure_delay(failure[1])
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            status = {"state": "COVERAGE_INCOMPLETE" if str(exc)=="COVERAGE_INCOMPLETE" else "SOURCE_CONFLICT",
                      "reason": str(exc), "invalidates": True}
        except Exception:
            status = {"state": "OFFICIAL_SOURCE_UNAVAILABLE", "reason": "CALENDAR_SERVICE_ERROR",
                      "invalidates": True}
        finally:
            try:
                if fetched:
                    status["sources"] = fetched
                if attempted:
                    status["source_urls"] = attempted
                    status["provider"] = hfm.VERSION
                current = self.current(ctx["slot"])
                if current and current["scope"] == scope and current["identity"] == ctx["identity"]:
                    self.repo.update(scope, status, proposal, documents, material)
            finally:
                with self.lock:
                    self.running.discard(scope)

    def approve(self, ctx, pid, identity, now=None):
        stamp = now_ms() if now is None else now
        if not ctx or ctx["real"] or not ctx["template"] or not clock_matches(ctx["template"]):
            raise ValueError("VERIFIED_DEMO_AND_CLOCK_REQUIRED")
        proposal = self.repo.proposal(pid)
        if (not proposal or identity != ctx["identity"] or proposal["identity"] != identity or
                proposal["scope"] != ctx["scope"] or proposal["weekly_hash"] != weekly_hash(ctx["template"]) or
                proposal["clock_binding"] != ctx["template"]["clock_binding"] or
                any(not 0 <= stamp-d["retrieved_at_msc"] <= SOURCE_TTL for d in proposal["sources"])):
            raise ValueError("CALENDAR_PROPOSAL_CHANGED")
        return self.repo.approve(ctx["scope"], pid, identity, stamp)


service = CalendarService()
