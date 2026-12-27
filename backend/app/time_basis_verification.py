"""Time consistency using independently observed MT5 server and UTC clocks."""
from dataclasses import dataclass, asdict
import json
import time
from pathlib import Path
from .analysis_trace import stable_id
from .research_evidence import EvidenceStore

MAX_QUOTE_LEAD_MS=3000


def bot_market_state(proof, quote_available):
    """Keep stale quotes distinct from missing time evidence in the UI."""
    if proof.get("status")=="STALE":return "STALE"
    if not quote_available:return "WAITING_FOR_TICK"
    return "LIVE" if proof.get("status")=="VERIFIED" else "TIME_BASIS_UNVERIFIED"


@dataclass(frozen=True)
class TimeCheck:
    status: str
    reason: str
    tick_age_ms: int | None
    contiguous: bool


def check_observed_time(*, now_ms, tick_ms, forming_open_ms, previous_open_ms,
                        interval_seconds, max_age_ms, verified_binding):
    if tick_ms is None or forming_open_ms is None:
        return TimeCheck("UNAVAILABLE", "MISSING_TIME_FIELDS", None, False)
    age = now_ms-tick_ms
    if age < 0:return TimeCheck("CLOCK_MISMATCH", "TICK_IN_FUTURE", age, False)
    if age > max_age_ms:return TimeCheck("STALE", "TICK_TOO_OLD", age, False)
    contiguous = bool(interval_seconds and previous_open_ms is not None and
                      forming_open_ms-previous_open_ms == interval_seconds*1000)
    if not contiguous:return TimeCheck("SESSION_BOUNDARY_UNVERIFIED", "BAR_INTERVAL_UNVERIFIED", age, False)
    if not forming_open_ms <= tick_ms < forming_open_ms+interval_seconds*1000:
        return TimeCheck("CLOCK_MISMATCH", "TICK_OUTSIDE_FORMING_BAR", age, True)
    if not verified_binding:return TimeCheck("OBSERVED", "INDEPENDENT_VERIFICATION_REQUIRED", age, True)
    return TimeCheck("VERIFIED", "VERIFIED_TIME_BASIS", age, True)


def binding_key(account_key, server, terminal_path, build):
    return stable_id("time-binding-v2", account_key, server, str(Path(terminal_path).resolve()).casefold(), build)


def read_native(data_path):
    """Read the optional read-only MT5 companion's terminal-local output."""
    if not data_path or not Path(data_path).is_absolute():return None
    try:
        p=Path(data_path)/"MQL5"/"Files"/"trading-studio-time-v2.json"
        if p.stat().st_size > 16384:return None
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):return None


class TimeVerifier:
    def __init__(self, store=None):
        self.store=store or EvidenceStore()
        self.samples={}
        self.last_write={}
        self.clock=None
        self.clock_read=0
        self.native_request=None

    def request_native(self, data_path, symbol):
        if not data_path or not Path(data_path).is_absolute():return
        key=(str(data_path),symbol)
        if key==self.native_request:return
        try:
            path=Path(data_path)/"MQL5"/"Files"/"trading-studio-time-v2.request"
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(symbol,encoding="utf-8")
            self.native_request=key
        except OSError:pass

    def check(self, *, account_key, login, server, terminal_path, data_path, build, symbol, timeframe,
              now_ms, tick_ms, forming_ms, previous_ms, interval, max_age_ms, native=None):
        key=binding_key(account_key,server,terminal_path,build)
        scope=stable_id(key,symbol,timeframe)
        self.request_native(data_path,symbol)
        native=read_native(data_path) if native is None else native
        if native:
            from .clock_reference import start_clock_probe
            start_clock_probe()
        if now_ms-self.clock_read>2000 or self.clock_read==0:
            self.clock=self.store.latest("clock", "system");self.clock_read=now_ms
        clock=self.clock
        reason="NATIVE_BRIDGE_REQUIRED"
        valid=False
        offset=None
        observed_offset=None
        if native:
            try:
                same=(str(native["login"])==str(login) and native["server"]==server and
                      Path(native["data_path"]).resolve()==Path(data_path).resolve() and
                      int(native["build"])==int(build) and native["symbol"]==symbol)
                fresh=0<=now_ms-int(native["sample_utc_ms"])<=10000
                clocks=bool(clock and clock.get("status")=="VERIFIED" and
                    0<=now_ms-int(clock["checked_at_msc"])<=3600000 and abs(float(clock["offset_ms"]))<=1000)
                aligned=(abs(int(native["tick_ms"])-int(tick_ms or 0))<=5000 and
                         int(native["bars"][timeframe])==forming_ms and
                         abs(int(native["gmt_ms"])-int(native["sample_utc_ms"]))<=1000)
                if not same:reason="NATIVE_BINDING_MISMATCH"
                elif not fresh:reason="NATIVE_SAMPLE_STALE"
                elif not clocks:reason="SYSTEM_CLOCK_REFERENCE_REQUIRED"
                elif not aligned:reason="NATIVE_PYTHON_TIME_MISMATCH"
                else:
                    observed_offset=int(native["trade_server_ms"])-int(native["gmt_ms"])
                    server_offset=round(observed_offset/60000)*60000
                    if abs(server_offset)>14*3600000 or abs(server_offset-observed_offset)>2000:
                        raise ValueError("Invalid server clock offset")
                    # The SDK can expose either UTC or server coordinates. Select only
                    # when the quote and native bar agree with the independently read clock.
                    def contains(delta):
                        return bool(tick_ms and forming_ms is not None and interval and
                                    forming_ms<=tick_ms<forming_ms+interval*1000 and
                                    tick_ms-delta<=now_ms+MAX_QUOTE_LEAD_MS)
                    raw_age=now_ms-int(tick_ms or 0)
                    mapped_age=raw_age+server_offset
                    if contains(0) and -MAX_QUOTE_LEAD_MS<=raw_age<=max_age_ms:
                        offset=0
                    elif (server_offset and contains(server_offset) and mapped_age>=-MAX_QUOTE_LEAD_MS and
                          (mapped_age<=max_age_ms or raw_age<0)):
                        offset=server_offset
                    else:
                        reason="TIME_COORDINATES_UNVERIFIED"
                    sample=(int(native["sample_utc_ms"]),int(native["trade_server_ms"]),observed_offset,offset)
                    samples=self.samples.setdefault(scope,[])
                    if samples and (sample[0]-samples[-1][0]>10000 or sample[0]<samples[-1][0] or
                                    sample[3]!=samples[-1][3] or abs(sample[2]-samples[-1][2])>2000):
                        samples.clear()
                    if not samples or sample[0]>samples[-1][0]:samples.append(sample)
                    del samples[:-8]
                    # Use enough native samples to span five seconds even with a 2-second timer.
                    window=[]
                    for j in range(len(samples)-3,-1,-1):
                        if samples[-1][0]-samples[j][0]>=5000:
                            window=samples[j:];break
                    valid=(offset is not None and bool(window) and window[-1][1]>window[0][1] and
                           abs((window[-1][1]-window[0][1])-(window[-1][0]-window[0][0]))<=2000 and
                           max(x[2] for x in window)-min(x[2] for x in window)<=2000)
                    if offset is not None:reason="VERIFIED_TIME_BASIS" if valid else "COLLECTING_NATIVE_SAMPLES"
                    if valid and now_ms-self.last_write.get(scope,0)>30000:
                        self.store.put("time_binding",scope,key,{"binding":key,"symbol":symbol,"timeframe":timeframe,
                            "verified_at_msc":now_ms,"source":"MT5_NATIVE_AND_SNTP","offset_ms":offset,
                            "samples":window},now_ms)
                        self.last_write[scope]=now_ms
            except (KeyError,ValueError,TypeError,OverflowError,OSError):reason="INVALID_NATIVE_EVIDENCE"
        if reason in ("NATIVE_BINDING_MISMATCH","NATIVE_SAMPLE_STALE","INVALID_NATIVE_EVIDENCE"):
            self.samples.pop(scope,None)
        applied=offset if valid else 0
        check=check_observed_time(now_ms=now_ms,tick_ms=tick_ms-applied if tick_ms is not None else None,
            forming_open_ms=forming_ms-applied if forming_ms is not None else None,
            previous_open_ms=previous_ms-applied if previous_ms is not None else None,
            interval_seconds=interval,max_age_ms=max_age_ms,verified_binding=valid)
        result=asdict(check)
        result["observation_reason"]=check.reason
        if check.status=="OBSERVED":result["reason"]=reason
        if not valid and check.status=="CLOCK_MISMATCH" and reason in (
            "NATIVE_BRIDGE_REQUIRED","SYSTEM_CLOCK_REFERENCE_REQUIRED","COLLECTING_NATIVE_SAMPLES","TIME_COORDINATES_UNVERIFIED"):
            result["reason"]=reason
        if reason in ("NATIVE_BINDING_MISMATCH","NATIVE_SAMPLE_STALE","NATIVE_PYTHON_TIME_MISMATCH","INVALID_NATIVE_EVIDENCE"):
            result["reason"]=reason
        result.update(binding=key if valid else None, clock_status="VERIFIED" if clock and
            0<=now_ms-int(clock.get("checked_at_msc",0))<=3600000 and clock.get("status")=="VERIFIED" else "UNVERIFIED",
            session_boundary_verified=check.contiguous, raw_tick_time_msc=tick_ms,
            raw_bar_open_time_msc=forming_ms,worker_received_at_msc=now_ms,
            mapping_verified=valid,time_offset_ms=applied if valid else None,
            time_basis_mode=("UTC" if applied==0 else "SERVER_CLOCK") if valid else "UNVERIFIED",
            observed_server_offset_ms=observed_offset,
            normalized_tick_time_msc=tick_ms-applied if tick_ms is not None else None,
            normalized_bar_open_time_msc=forming_ms-applied if forming_ms is not None else None)
        return result

    def live_tick(self, tick, proof, *, login, server, data_path, build, symbol, max_age_ms, now_ms):
        """Revalidate the native binding before using a newly fetched execution quote."""
        if tick and proof.get("mapping_verified"):
            lead=int(tick.time_msc)-int(proof["time_offset_ms"])-now_ms
            if 0<lead<=MAX_QUOTE_LEAD_MS:
                time.sleep((lead+20)/1000)
                now_ms=int(time.time()*1000)
        native=read_native(data_path)
        try:
            if not tick or not native or proof.get("status")!="VERIFIED" or not proof.get("mapping_verified"):
                raise ValueError()
            if not 0<=now_ms-int(proof["worker_received_at_msc"])<=10000:raise ValueError()
            if (str(native["login"])!=str(login) or native["server"]!=server or native["symbol"]!=symbol or
                int(native["build"])!=int(build) or Path(native["data_path"]).resolve()!=Path(data_path).resolve() or
                not 0<=now_ms-int(native["sample_utc_ms"])<=10000 or
                abs(int(native["gmt_ms"])-int(native["sample_utc_ms"]))>1000 or
                abs((int(native["trade_server_ms"])-int(native["gmt_ms"]))-int(proof["observed_server_offset_ms"]))>2000 or
                abs(int(native["tick_ms"])-int(tick.time_msc))>5000):raise ValueError()
            offset=int(proof["time_offset_ms"])
            stamp=int(tick.time_msc)-offset
            if not 0<=now_ms-stamp<=max_age_ms:raise ValueError()
            return TimeMappedTick(tick,offset)
        except (KeyError,ValueError,TypeError,AttributeError,OSError):
            raise RuntimeError("Execution quote time evidence changed") from None


class TimeMappedTick:
    def __init__(self, tick, offset_ms):
        self._tick=tick
        self.time_msc=int(tick.time_msc)-offset_ms
        self.time=self.time_msc//1000

    def __getattr__(self, name):return getattr(self._tick,name)


def wait_for_mapped_quote(proof):
    """Wait briefly for a mapped quote's timestamp; the strict check still runs afterward."""
    if (proof.get("mapping_verified") and proof.get("reason")=="TICK_IN_FUTURE" and
        proof.get("tick_age_ms") is not None):
        lead=-proof["tick_age_ms"]
        if 0<lead<=MAX_QUOTE_LEAD_MS:
            time.sleep((lead+20)/1000)
            return True
    return False


def resolve_entry_time(verifier, read, **common):
    """Retry a brief native indicator rollover lag without accepting mismatched evidence."""
    def check():
        return entry_time_check(verifier,"",{},read,**{**common,"now_ms":int(time.time()*1000)})
    result=check()
    deadline=time.monotonic()+2.3
    while result.get("reason")=="NATIVE_PYTHON_TIME_MISMATCH" and time.monotonic()<deadline:
        key=binding_key(common["account_key"],common["server"],common["terminal_path"],common["build"])
        scope=stable_id(key,common["symbol"],"M1")
        samples=verifier.samples.get(scope,[])
        if not samples or int(time.time()*1000)-samples[-1][0]>10000:break
        time.sleep(.25)
        result=check()
    if wait_for_mapped_quote(result):result=check()
    return result


def mapped_rates(raw, offset_ms):
    """Project MT5 bar coordinates without changing the SDK's original array."""
    if raw is None or not offset_ms:return raw
    if offset_ms%1000:raise ValueError("Bar offset must be a whole second")
    seconds=offset_ms//1000
    if hasattr(raw,"dtype"):
        result=raw.copy()
        result["time"]-=seconds
        return result
    return [{**row,"time":int(row["time"])-seconds} for row in raw]


def entry_time_check(verifier,display_tf,display_check,read,**common):
    """Bot time is checked on native M1 independently of the chart selection."""
    if display_tf=="M1":return display_check
    try:
        from . import quad_market as market
        rows,bad=market.available_rates(read())
        if bad or len(rows)!=2:raise ValueError("M1_BARS_UNAVAILABLE")
        return verifier.check(**common,timeframe="M1",forming_ms=rows[-1]["time"],
                              previous_ms=rows[-2]["time"],interval=60)
    except Exception:
        return {"status":"UNAVAILABLE","reason":"M1_TIME_EVIDENCE_UNAVAILABLE"}
