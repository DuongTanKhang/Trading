"""Current MT5 weekly windows. These are never dated calendar evidence."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from .broker_calendar.compiler import weekly_rows, mt5_weekday, DAY
from .broker_calendar.native import request_id
from .broker_calendar.models import digest
from .session_calendar import Session

STRICT = "STRICT_DATED"
NATIVE = "DEMO_NATIVE_SESSION_V1"
TTL = 90_000
BUFFER_MS = 60_000


@dataclass(frozen=True)
class NativeContext:
    evidence_id: str
    weekly_hash: str
    clock_binding: str
    sample_utc_ms: int
    valid_until: int
    server_day: str
    window: Session
    offset_ms: int
    kind: str = "MT5_NATIVE_OBSERVED"
    grade: str = "NATIVE_WEEKLY_CURRENT_WINDOW"

    def session_at(self, now):
        return self.window if (self.sample_utc_ms <= now < self.valid_until and
            self.window.start_msc <= now < self.window.end_msc) else None

    def cutoff(self, now):
        return self.window.end_msc if self.session_at(now) else None

    def closed_between(self, start, end):
        return False

    def bar_close(self, timeframe, opened, as_of):
        return None

    def public(self, now):
        return {"kind":self.kind,"grade":self.grade,"evidence_id":self.evidence_id,
            "weekly_hash":self.weekly_hash,"clock_binding":self.clock_binding,
            "sample_utc_ms":self.sample_utc_ms,"valid_until":self.valid_until,
            "server_day":self.server_day,"server_offset_ms":self.offset_ms,
            "start_msc":self.window.start_msc,"end_msc":self.window.end_msc,
            "remaining_ms":max(0,self.window.end_msc-now),"restrictions":[]}


def _windows(rows, day, offset):
    """Project only the current server day using its observed offset."""
    midnight=int(datetime.combine(day,datetime.min.time(),timezone.utc).timestamp()*1000)-offset
    result=[]
    for origin in (day-timedelta(days=1),day):
        base=midnight-(86400000 if origin!=day else 0)
        for weekday,a,b in rows:
            if weekday!=mt5_weekday(origin):continue
            lo=max(midnight,base+a*1000)
            hi=min(midnight+86400000,base+b*1000)
            if lo<hi:result.append((lo,hi))
    return sorted(set(result))


def _native_rows(rows, day, now, offset):
    """Keep ambiguous rows out of unrelated days without inferring a session."""
    current=mt5_weekday(day); previous=(current-1)%7
    elapsed=(now+offset)%86400000
    parsed=[]; raw=[]
    for row in rows:
        weekday,start,end=(row[k] for k in ("weekday","from_raw","to_raw"))
        if (any(type(v) is not int for v in (weekday,start,end)) or not 0<=weekday<7
            or not 0<=start<DAY or not 0<=end<=2*DAY):
            raise ValueError("INVALID_NATIVE_SESSION")
        raw.append((weekday,start,end))
        if start==end:
            # A zero-to-zero row on the preceding day ends no later than midnight
            # even if it represented a full day. Other possible overlaps stay blocked.
            if weekday==current or (weekday==previous and start>0 and elapsed<start*1000):
                raise ValueError("AMBIGUOUS_NATIVE_SESSION")
            continue
        parsed.extend(weekly_rows([row]))
    return sorted(set(parsed)),sorted(set(raw))


def native_context(template, binding, scope, symbol, now, *, dated=None, dated_status=None):
    """Validate the terminal exporter and clock before projecting a current window."""
    try:
        t=template or {}; b=binding or {}; proof=b.get("time_proof") or {}
        stamp=t["sample_utc_ms"]; offset=proof["observed_server_offset_ms"]
        rid=request_id(scope,b["server"],symbol,b["stream_id"],b["stream_epoch"],b["generation"])
        if (t.get("kind")!="WEEKLY_TEMPLATE_ONLY" or t.get("schema")!=3 or
            t.get("account_key")!=scope or t.get("server")!=b["server"] or t.get("symbol")!=symbol or
            not b.get("fingerprint") or t.get("fingerprint")!=b["fingerprint"] or
            any(t.get(k)!=b.get(k) for k in ("stream_id","stream_epoch","generation")) or
            t.get("request_id")!=rid or type(stamp) is not int or not 0<=now-stamp<=TTL or
            proof.get("status")!="VERIFIED" or proof.get("mapping_verified") is not True or
            not proof.get("binding") or not t.get("clock_verified") or
            t.get("clock_binding")!=proof["binding"] or type(offset) is not int or
            abs(offset)>14*3600000 or t.get("observed_server_offset_ms")!=offset or
            abs(t["trade_server_ms"]-stamp-offset)>2000):
            return None,"NATIVE_SESSION_UNVERIFIED"
        day=datetime.fromtimestamp((now+offset)/1000,timezone.utc).date()
        if datetime.fromtimestamp((stamp+offset)/1000,timezone.utc).date()!=day:
            return None,"NATIVE_CLOCK_DAY_CHANGED"
        trade,raw_trade=_native_rows(t["trade"],day,now,offset)
        quote,raw_quote=_native_rows(t["quote"],day,now,offset)
        if not trade or not quote:return None,"NATIVE_SESSION_UNVERIFIED"
        # Overlapping windows are ambiguous. Do not infer continuous trading.
        windows=sorted(set((max(a,c),min(b,d)) for a,b in _windows(trade,day,offset)
                            for c,d in _windows(quote,day,offset) if max(a,c)<min(b,d)))
        active=[(a,b) for a,b in windows if a<=now<b]
        if not active:return None,"MARKET_SCHEDULE_CLOSED"
        if len(active)!=1:return None,"NATIVE_SESSION_UNVERIFIED"
        lo,hi=active[0]
        if dated_status=="CALENDAR_REVALIDATION_REQUIRED":
            return None,"KNOWN_SESSION_RESTRICTION"
        if dated and dated.covers(now):
            session=dated.session_at(now)
            if not session:return None,"KNOWN_SESSION_RESTRICTION"
            lo=max(lo,session.start_msc);hi=min(hi,session.end_msc)
            for a,end,_ in dated.restrictions:
                if a<=now<end:return None,"KNOWN_SESSION_RESTRICTION"
                if now<a<hi:hi=a
        elif dated_status in ("MAINTENANCE_RESTRICTED","MARKET_CLOSED"):
            return None,"KNOWN_SESSION_RESTRICTION"
        weekly=digest({"trade":raw_trade,"quote":raw_quote})
        eid=digest([scope,symbol,b["fingerprint"],b["stream_id"],b["stream_epoch"],
            b["generation"],proof["binding"],offset,weekly,day.isoformat(),lo,hi])
        return NativeContext(eid,weekly,proof["binding"],stamp,stamp+TTL,day.isoformat(),
            Session("native:"+day.isoformat(),lo,hi),offset),"NATIVE_TRADE_WINDOW_ACTIVE"
    except (KeyError,TypeError,ValueError,OverflowError,OSError):
        return None,"NATIVE_SESSION_UNVERIFIED"


def native_dated_status(status, binding, scope, symbol):
    """Distinguish an actual source conflict from an obsolete dated approval."""
    if status!="CALENDAR_REVALIDATION_REQUIRED" or not binding:return status
    try:
        from .broker_calendar.repository import CalendarRepository, scope_id
        sid=scope_id(scope,binding["server"],symbol,binding["fingerprint"],binding["slot"])
        head=CalendarRepository().head(sid) or {}
        return status if (head.get("status") or {}).get("state")=="SOURCE_CONFLICT" else "DATED_BINDING_UNVERIFIED"
    except Exception:
        return status


def trade_permissions(mt, account, terminal, info, *, login, server, direction):
    """Use live SDK values. Unknown permission fields fail closed."""
    try:
        if (account.trade_mode!=mt.ACCOUNT_TRADE_MODE_DEMO or int(account.login)!=int(login)
            or account.server!=server):return "DEMO_REQUIRED"
        if not account.trade_allowed or not account.trade_expert:return "ACCOUNT_TRADE_DISABLED"
        if (not terminal.connected or not terminal.trade_allowed or
            getattr(terminal,"tradeapi_disabled",False)):return "TERMINAL_TRADE_DISABLED"
        mode=info.trade_mode
        if mode==getattr(mt,"SYMBOL_TRADE_MODE_FULL",4):return None
        if direction=="BUY" and mode==getattr(mt,"SYMBOL_TRADE_MODE_LONGONLY",1):return None
        if direction=="SELL" and mode==getattr(mt,"SYMBOL_TRADE_MODE_SHORTONLY",2):return None
        return "TRADE_MODE_BLOCKED"
    except (AttributeError,ValueError,TypeError):
        return "TRADE_MODE_UNVERIFIED"


def native_entry_gate(context, now, *, demo, policy, started, style, permission, max_hold):
    if not demo:return False,"DEMO_REQUIRED"
    if policy!=NATIVE:return False,"NATIVE_POLICY_REQUIRED"
    if not started:return False,"ARM_START_REQUIRED"
    if style not in ("SCALPING","INTRADAY"):return False,"DATED_CALENDAR_REQUIRED_FOR_STYLE"
    if permission:return False,permission
    if not context or not context.session_at(now):return False,"NATIVE_SESSION_UNVERIFIED"
    if not isinstance(max_hold,int) or max_hold<=0 or context.cutoff(now)-now<max_hold*1000+BUFFER_MS:
        return False,"SESSION_CUTOFF_TOO_CLOSE"
    return True,"NATIVE_SESSION_PRECHECK_READY"
