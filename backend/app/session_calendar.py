"""Dated, account-bound broker calendars. Weekly templates cannot prove holidays or DST."""
from dataclasses import dataclass
from bisect import bisect_right
from functools import cached_property
from pathlib import Path
import json
import hashlib
from . import demo_state as state


@dataclass(frozen=True)
class Session:
    trading_day: str
    start_msc: int
    end_msc: int


@dataclass(frozen=True)
class BrokerCalendar:
    source: str
    known_at_msc: int
    coverage_start_msc: int
    coverage_end_msc: int
    sessions: tuple[Session, ...]
    native_bars: dict
    coverage_windows: tuple = ()
    revision: str | None = None
    segment_cutoff: bool = False
    restrictions: tuple = ()

    @cached_property
    def session_starts(self):
        return tuple(s.start_msc for s in self.sessions)

    def session_containing(self, stamp):
        i=bisect_right(self.session_starts,stamp)-1
        return self.sessions[i] if i>=0 and stamp<self.sessions[i].end_msc else None

    def covers(self, now):
        return (self.known_at_msc <= now and self.coverage_start_msc <= now < self.coverage_end_msc
                and (not self.coverage_windows or any(a <= now < b for a,b in self.coverage_windows)))

    def session_at(self, now):
        if not self.covers(now):
            return None
        return self.session_containing(now)

    def cutoff(self, now):
        current = self.session_at(now)
        if not current:
            return None
        if self.segment_cutoff:
            return current.end_msc
        return max(s.end_msc for s in self.sessions if s.trading_day == current.trading_day)

    def closed_between(self, start, end):
        if not (self.known_at_msc <= start and self.coverage_start_msc <= start < end <= self.coverage_end_msc):
            return False
        if self.coverage_windows:
            cursor=start
            for a,b in self.coverage_windows:
                if a <= cursor < b:
                    cursor=b
                if cursor >= end:
                    break
            if cursor < end:
                return False
        i=bisect_right(self.session_starts,start)-1
        if i>=0 and self.sessions[i].end_msc>start:return False
        return i+1>=len(self.sessions) or self.sessions[i+1].start_msc>=end

    def bar_close(self, timeframe, opened, as_of):
        if not self.covers(as_of):
            return None
        end = self.native_bars.get((timeframe, opened))
        return end if end and opened < end <= as_of else None


def parse_calendar(row, scope, symbol, now):
    """Accept a dated broker schedule with explicit native D1/W1 boundaries and provenance."""
    try:
        if (row["account_key"] != scope or row["symbol"] != symbol or row["verified"] is not True
                or not isinstance(row["source"], str) or not row["source"].strip()):
            return None
        def stamp(x):
            if type(x) is not int or x <= 0:
                raise ValueError()
            return x
        known, start, end = map(stamp, (row["known_at_msc"], row["coverage_start_msc"], row["coverage_end_msc"]))
        if not start < end or known > now:
            return None
        sessions = tuple(sorted((Session(str(s["trading_day"]), stamp(s["start_msc"]), stamp(s["end_msc"]))
                                 for s in row["sessions"]), key=lambda s: s.start_msc))
        if not sessions or any(not s.trading_day or not start <= s.start_msc < s.end_msc <= end for s in sessions):
            return None
        if any(a.end_msc > b.start_msc for a, b in zip(sessions, sessions[1:])):
            return None
        # A trading day cannot reappear after another day, including across midnight.
        days = [s.trading_day for s in sessions]
        if any(days[i] in days[:i-1] and days[i] != days[i-1] for i in range(1, len(days))):
            return None
        native = {}
        for b in row.get("native_bars", []):
            tf, opened, closed = b["timeframe"], stamp(b["open_msc"]), stamp(b["close_msc"])
            if tf not in ("D1", "W1") or not start <= opened < closed <= end or (tf, opened) in native:
                return None
            native[(tf, opened)] = closed
        return BrokerCalendar(row["source"], known, start, end, sessions, native)
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def calendar_digest(row):
    """Digest the reviewed schedule, including its scope and source evidence."""
    return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def read_weekly_template(data_path, login, server, build, symbol, now):
    """Read the MT5 companion's weekly proposal. It never authorizes a session."""
    try:
        path=Path(data_path)/"MQL5"/"Files"/"trading-studio-session-template.json"
        if not Path(data_path).is_absolute() or path.stat().st_size>32768:return None
        row=json.loads(path.read_text(encoding="utf-8-sig"))
        if (str(row["login"])!=str(login) or row["server"]!=server or
            Path(row["data_path"]).resolve()!=Path(data_path).resolve() or int(row["build"])!=int(build)
            or row["symbol"]!=symbol or row["kind"]!="WEEKLY_TEMPLATE_ONLY"
            or not 0<=now-int(row["sample_utc_ms"])<=90000):return None
        return {"kind":"WEEKLY_TEMPLATE_ONLY","symbol":symbol,"sample_utc_ms":row["sample_utc_ms"],
                "trade":row["trade"],"quote":row["quote"],"time_basis":"MT5_SERVER_WEEKDAY"}
    except (OSError,ValueError,TypeError,KeyError):return None


def _legacy_calendar_status(scope, symbol, now, path=None, store=None):
    from .research_evidence import EvidenceStore
    from urllib.parse import urlparse
    store=store or EvidenceStore()
    try:
        p=Path(path or state.ROOT/"broker-calendars.json")
        if p.stat().st_size>32_000_000:return None,"INVALID_SOURCE"
        rows=json.loads(p.read_text(encoding="utf-8-sig"))
        matches=[r for r in rows if r.get("account_key")==scope and r.get("symbol")==symbol]
        if not matches:return None,"SCOPE_MISMATCH"
        matches.sort(key=lambda r:(r.get("verified_at_msc",0),r.get("known_at_msc",0)),reverse=True)
        row=matches[0]
        if row.get("kind")=="WEEKLY_TEMPLATE_ONLY":return None,"WEEKLY_TEMPLATE_ONLY"
        source=urlparse(str(row.get("source","")))
        approval=store.latest("calendar_approval",calendar_digest(row))
        if (source.scheme!="https" or not source.hostname or not row.get("source_hash")
            or not approval or approval.get("source_hash")!=row["source_hash"]
            or approval.get("source")!="OPERATOR_REVIEWED_DOCUMENT"):
            return None,"INVALID_SOURCE"
        if now>=row["coverage_end_msc"]:return None,"EXPIRED"
        cal=parse_calendar(row,scope,symbol,now)
        if not cal or not cal.covers(now):return None,"COVERAGE_INCOMPLETE"
        return cal,"VERIFIED_DATED" if cal.session_at(now) else "MARKET_CLOSED"
    except FileNotFoundError:return None,"MISSING"
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None,"INVALID_SOURCE"


def calendar_status(scope, symbol, now, path=None, store=None, binding=None):
    """V3.3 requires a live terminal binding; legacy reviewed documents remain supported."""
    if binding:
        from .broker_calendar.repository import CalendarRepository, scope_id
        from .broker_calendar.service import clock_matches, weekly_hash, SOURCE_TTL, TEMPLATE_TTL
        from . import quad_market as market
        try:
            server,fp=binding["server"],binding["fingerprint"]
            repo=CalendarRepository(store)
            sid=scope_id(scope,server,symbol,fp,binding["slot"])
            head=repo.head(sid)
            if head and (head.get("status") or {}).get("state")=="SOURCE_CONFLICT":
                return None,"CALENDAR_REVALIDATION_REQUIRED"
            if head and head.get("approved_id"):
                approved,_=repo.approved(sid)
                if not approved:
                    return None,"CALENDAR_REVALIDATION_REQUIRED"
                p,h=approved
                from .broker_calendar.native import request_id
                expected={k:binding.get(k) for k in ("fingerprint","stream_id","stream_epoch","generation")}
                expected["request_id"]=request_id(scope,server,symbol,expected["stream_id"],
                                                   expected["stream_epoch"],expected["generation"])
                if p.get("identity")!=expected:
                    return None,"CALENDAR_REVALIDATION_REQUIRED"
                if any(not 0 <= now-d["retrieved_at_msc"] <= SOURCE_TTL for d in p["sources"]):
                    return None,"REFRESH_REQUIRED"
                t=market.read(binding["slot"],"calendar-template",{}) or {}
                proof=binding.get("time_proof") or {}
                if (t.get("account_key")!=scope or t.get("server")!=server or t.get("symbol")!=symbol or
                    t.get("fingerprint")!=fp or any(t.get(k)!=binding.get(k) for k in
                    ("stream_id","stream_epoch","generation")) or
                    not 0 <= now-t.get("sample_utc_ms",0) <= TEMPLATE_TTL or not clock_matches(t) or
                    proof.get("status")!="VERIFIED" or proof.get("binding")!=t.get("clock_binding") or
                    proof.get("observed_server_offset_ms")!=t.get("observed_server_offset_ms") or
                    p["weekly_hash"]!=weekly_hash(t) or p["clock_binding"]!=t["clock_binding"]):
                    return None,"WAIT_NATIVE_CLOCK"
                windows=tuple(tuple(w) for w in p["coverage"])
                sessions=tuple(Session(s["trading_day"],s["start_msc"],s["end_msc"]) for s in p["sessions"])
                cal=BrokerCalendar(p["sources"][0]["url"],h["approved_at_msc"],
                    min(a for a,b in windows),max(b for a,b in windows),sessions,{},windows,
                    h["approved_id"],True,tuple(tuple(r) for r in p["restrictions"]))
                if not cal.covers(now):
                    return None,"COVERAGE_INCOMPLETE" if now<cal.coverage_end_msc else "EXPIRED"
                state=("VERIFIED_DATED" if cal.session_at(now) else
                       "MAINTENANCE_RESTRICTED" if any(a<=now<b for a,b,_ in cal.restrictions) else "MARKET_CLOSED")
                return cal,state
            legacy,status=_legacy_calendar_status(scope,symbol,now,path,store)
            if legacy:
                # Reviewed documents for other brokers still need a current native
                # binding. Never inherit an approval after a terminal/scope switch.
                from .broker_calendar.native import request_id
                t=market.read(binding["slot"],"calendar-template",{}) or {}
                proof=binding.get("time_proof") or {}
                rid=request_id(scope,server,symbol,binding.get("stream_id"),
                               binding.get("stream_epoch"),binding.get("generation"))
                expected={k:binding.get(k) for k in ("fingerprint","stream_id","stream_epoch","generation")}
                expected.update(request_id=rid,clock_binding=proof.get("binding"))
                if (t.get("account_key")!=scope or t.get("server")!=server or t.get("symbol")!=symbol
                    or any(t.get(k)!=binding.get(k) for k in ("fingerprint","stream_id","stream_epoch","generation"))
                    or t.get("request_id")!=rid or not 0<=now-t.get("sample_utc_ms",0)<=TEMPLATE_TTL
                    or not t.get("clock_verified") or proof.get("status")!="VERIFIED"
                    or not proof.get("binding") or proof["binding"]!=t.get("clock_binding")
                    or proof.get("observed_server_offset_ms")!=t.get("observed_server_offset_ms")
                    or abs(t.get("trade_server_ms",0)-t.get("sample_utc_ms",0)
                           -t.get("observed_server_offset_ms",0))>2000):
                    return None,"WAIT_NATIVE_CLOCK"
                rows=json.loads(Path(path or state.ROOT/"broker-calendars.json").read_text(encoding="utf-8-sig"))
                matches=[r for r in rows if r.get("account_key")==scope and r.get("symbol")==symbol]
                matches.sort(key=lambda r:(r.get("verified_at_msc",0),r.get("known_at_msc",0)),reverse=True)
                if not matches or matches[0].get("calendar_binding")!=expected:
                    return None,"CALENDAR_REVALIDATION_REQUIRED"
            if legacy or not head:
                return legacy,status
            return None,head.get("status",{}).get("state",status)
        except (KeyError,ValueError,TypeError,OverflowError,OSError):
            return None,"CALENDAR_UNVERIFIED"
    return _legacy_calendar_status(scope,symbol,now,path,store)


def calendar_gate(calendar, now_msc):
    if calendar is None or not calendar.covers(now_msc):
        return False,"CALENDAR_UNVERIFIED",None
    if any(a<=now_msc<b for a,b,_ in calendar.restrictions):
        return False,"MAINTENANCE_RESTRICTED",None
    session=calendar.session_at(now_msc)
    if not session:return False,"MARKET_SESSION_CLOSED",None
    cutoff=calendar.cutoff(now_msc)
    if cutoff is None:return False,"CALENDAR_UNVERIFIED",None
    return True,"VERIFIED_DATED",{"trading_day":session.trading_day,"start_msc":session.start_msc,
        "end_msc":session.end_msc,"cutoff_msc":cutoff,"source":calendar.source}


def install_reviewed_calendar(row, document, scope, symbol, now, path=None, store=None):
    """Install one operator-reviewed source without replacing other account scopes."""
    from urllib.parse import urlparse
    from .process_lock import FileLock
    from .research_evidence import EvidenceStore
    import os, shutil, uuid
    if not document or len(document)>2_000_000:
        raise ValueError("INVALID_SOURCE_DOCUMENT")
    source=urlparse(str(row.get("source","")))
    if source.scheme!="https" or not source.hostname:
        raise ValueError("INVALID_SOURCE")
    if not parse_calendar(row,scope,symbol,now):
        raise ValueError("INVALID_DATED_CALENDAR")
    row={**row,"source_hash":hashlib.sha256(document).hexdigest(),"verified_at_msc":now,
         "known_at_msc":max(row["known_at_msc"],now),"kind":"DATED"}
    path=Path(path or state.ROOT/"broker-calendars.json")
    lock=FileLock(path.with_suffix(".lock"))
    if not lock.acquire():raise ValueError("CALENDAR_IMPORT_BUSY")
    try:
        prior=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
        merged=[r for r in prior if (r.get("account_key"),r.get("symbol"))!=(scope,symbol)]+[row]
        if path.exists():shutil.copy2(path,path.with_name(path.name+"."+uuid.uuid4().hex+".bak"))
        tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
        try:
            tmp.write_text(json.dumps(merged,allow_nan=False,indent=2),encoding="utf-8")
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)
        (store or EvidenceStore()).put("calendar_approval",calendar_digest(row),row["source_hash"],
            {"source":"OPERATOR_REVIEWED_DOCUMENT","source_hash":row["source_hash"],"verified_at_msc":now})
    finally:lock.release()
    return row["source_hash"]


def load_calendar(scope, symbol, now, path=None, binding=None):
    return calendar_status(scope,symbol,now,path,binding=binding)[0]
