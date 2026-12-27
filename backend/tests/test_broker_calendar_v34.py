from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from app.broker_calendar import compiler
from app.broker_calendar.models import SourceDocument
from app.broker_calendar.providers import hfm
from app.broker_calendar.providers.base import SourceError
from app.broker_calendar.repository import CalendarRepository
from app.broker_calendar.service import CalendarService
from app.broker_calendar.sources import browser_capture, SOURCE_TTL
from app.instrument_profile import ProfileMonitor, session_telemetry
from app.research_evidence import EvidenceStore


def schedule():
    return (b'<html><head><title>HFM Trading Schedule</title><link rel="canonical" href="' +
        hfm.SCHEDULE.encode() + b'"></head><body>Trading Hours in GMT+2<table>'
        b'<tr><th>Group</th><th>Symbol</th><th>28/12/2026</th><th>31/12/2026</th>'
        b'<th>01/01/2027</th></tr><tr><td>Cryptos</td><td>ALL</td><td>-</td>'
        b'<td>Early Close 23:00</td><td>Late Open 02:00</td></tr></table></body></html>')


def test_browser_capture_is_scoped_and_never_renews(tmp_path):
    repo=CalendarRepository(EvidenceStore(tmp_path/"sources.sqlite"))
    raw=schedule()
    now=1800000000000
    args=dict(role="HOLIDAY_SCHEDULE",url=hfm.SCHEDULE,raw=raw,now=now,scope="scope",
              group="Cryptos",symbol="#BTCUSD")
    doc=browser_capture(repo,captured=now-1000,**args)
    assert doc.origin=="OPERATOR_REVIEWED_BROWSER_CAPTURE"
    assert repo.cached_source("HOLIDAY_SCHEDULE","scope",now)[0]==doc
    assert repo.cached_source("HOLIDAY_SCHEDULE","other",now) is None
    again=browser_capture(repo,captured=now,**args)
    assert again.retrieved_at_msc==doc.retrieved_at_msc
    assert repo.cached_source("HOLIDAY_SCHEDULE","scope",now+SOURCE_TTL) is None
    with pytest.raises(SourceError):
        browser_capture(repo,captured=now,**{**args,"url":"https://example.org"})
    with pytest.raises(SourceError):
        browser_capture(repo,captured=now,**{**args,"raw":b"<html><title>Just a moment</title></html>"})
    fixture=(__import__("pathlib").Path(__file__).parent/"fixtures"/"hfm_schedule_dec2026.html").read_bytes()
    with pytest.raises(SourceError):
        browser_capture(repo,captured=now,**{**args,"raw":fixture})
    with pytest.raises(SourceError,match="SENSITIVE_CAPTURE_CONTENT"):
        browser_capture(repo,captured=now,**{**args,"raw":raw+b'{"access_token":"secretvalue123"}'})


def test_persisted_cache_preserves_timestamp_and_hash(tmp_path):
    from app.broker_calendar.sources import enrich
    store=EvidenceStore(tmp_path/"cache.sqlite")
    repo=CalendarRepository(store)
    raw=schedule()
    now=1800000000000
    doc=enrich(SourceDocument(hfm.SCHEDULE,hashlib.sha256(raw).hexdigest(),now,None,None),
               raw,"HOLIDAY_SCHEDULE","Cryptos","#BTCUSD")
    repo.put_document(doc,raw)
    restarted=CalendarRepository(store)
    assert restarted.cached_source("HOLIDAY_SCHEDULE","scope",now+10)[0].retrieved_at_msc==now
    assert restarted.cached_source("HOLIDAY_SCHEDULE","scope",now+SOURCE_TTL) is None
    with pytest.raises(ValueError):
        repo.put_document(doc,b"changed")


def test_regular_research_never_adds_execution_coverage():
    stamp=int(datetime(2026,12,27,12,tzinfo=timezone.utc).timestamp()*1000)
    rows=[{"weekday":d,"from_raw":0,"to_raw":86400} for d in range(7)]
    overrides=hfm.parse_schedule(schedule(),"Cryptos","#BTCUSD")[1]
    compiled=compiler.compile_calendar({"trade":rows,"quote":rows},overrides,7200,[(32400,46800)])
    regular=compiler.regular_research({"trade":rows,"quote":rows},overrides,7200,[(32400,46800)],
                                      stamp,["sha"],True)
    assert regular[0]["grade"]=="REGULAR_SESSION_PROPOSAL"
    assert not regular[0]["execution_qualified"]
    assert not any(a<=stamp<b for a,b in compiled["coverage"])
    assert regular[0]["restrictions"]
    assert compiler.regular_research({"trade":rows,"quote":rows},overrides,7200,[],stamp,[],False)==[]


def test_live_quotes_warm_before_calendar_and_are_fenced():
    monitor=ProfileMonitor()
    key=("account","smc","#BTCUSD")
    profile={"scope":"scope","fingerprint":"fp"}
    clock={"status":"VERIFIED","mapping_verified":True,"binding":"clock","time_offset_ms":0,
           "observed_server_offset_ms":7200000}
    info=NS(point=0.001,trade_tick_size=0.001)
    bot=NS(calendar=None,calendar_key=None)
    def read(stamp,epoch=1,verified=True):
        tick=NS(bid=100,ask=100.1,time_msc=stamp)
        return session_telemetry(monitor,bot,key,tick,info,stamp,profile=profile,stream="s",
            epoch=epoch,generation=3,clock=clock,verified=verified)
    for i in range(21):
        result=read(100000+i*1000)
    assert result["raw"]["count"]==21 and result["qualified"] is None
    bot.calendar=NS(session_at=lambda _:NS(start_msc=100000,end_msc=200000))
    bot.calendar_key=(key,"fp","VERIFIED","s",1,3,"clock",0)
    result=read(121000)
    assert result["qualified"]["count"]==21 and result["status"]=="READY"
    assert Decimal(result["qualified"]["p95_bps"])>0
    assert read(121000)["qualified"]["count"]==21
    assert read(122000,epoch=2)["qualified"] is None
    assert read(123000,verified=False)["raw"] is None
    assert read(124000)["raw"]["count"]==1
    assert read(160001)["raw"]["count"]==1


def test_service_compiles_and_reuses_persisted_sources_without_renewal(tmp_path):
    from app.broker_calendar.native import request_id
    stamp=int(datetime(2026,12,27,12,tzinfo=timezone.utc).timestamp()*1000)
    rows=[{"weekday":d,"from_raw":0,"to_raw":86400} for d in range(7)]
    ctx={"slot":"smc","account":"a","server":"HFMarketsGlobal-Demo4","symbol":"#BTCUSD",
         "fingerprint":"fp","scope":"scope","real":False,
         "metadata":{"currency_base":"USD","currency_profit":"USD","description":"Bitcoin vs US Dollar"},
         "identity":{"fingerprint":"fp","stream_id":"s","stream_epoch":1,"generation":2,
          "request_id":request_id("a","HFMarketsGlobal-Demo4","#BTCUSD","s",1,2)},
         "template":{"trade":rows,"quote":rows,"sample_utc_ms":stamp,"trade_server_ms":stamp+7200000,
                     "clock_verified":True,"clock_binding":"clock","observed_server_offset_ms":7200000}}
    pages={hfm.SCHEDULE:schedule(),hfm.CRYPTO:
        b"Crypto trading remains available 24/7. Server maintenance takes place every Sunday between 09:00 and 13:00. GMT+2 GMT+3",
        hfm.CONTACT:b"Cryptocurrency pairs are tradable 24/7, except for a break on Sundays from 09:00 to 09:30. GMT+2 GMT+3",
        hfm.PRODUCT:b"#BTCUSD Bitcoin vs US Dollar"}
    def fetch(url,allowed):
        raw=pages[url]
        return SourceDocument(url,hashlib.sha256(raw).hexdigest(),stamp,None,None),raw
    repo=CalendarRepository(EvidenceStore(tmp_path/"service.sqlite"))
    with patch("app.broker_calendar.service.now_ms",return_value=stamp):
        svc=CalendarService(repo=repo,current=lambda _:ctx)
        with patch("app.broker_calendar.providers.base.fetch_public",side_effect=fetch):
            svc._run(ctx,False)
        head=repo.head(ctx["scope"])
        assert head["status"]["state"]=="PROPOSAL_READY"
        assert head["status"]["regular_research"][0]["grade"]=="REGULAR_SESSION_PROPOSAL"
        assert svc.approve(ctx,head["proposal_id"],ctx["identity"],stamp)==1
        svc.pool.shutdown()
        restarted=CalendarService(repo=repo,current=lambda _:ctx)
        with patch("app.broker_calendar.providers.base.fetch_public",side_effect=SourceError("HTTP_403")):
            restarted._run(ctx,False)
        status=repo.head(ctx["scope"])["status"]
        assert all(r["state"]=="CACHE_VALID" for r in status["source_roles"])
        assert all(d["retrieved_at_msc"]==stamp for d in status["sources"])
        assert repo.head(ctx["scope"])["generation"]==1
        restarted.pool.shutdown()


@pytest.mark.parametrize("error,code",[
    ("dns","SOURCE_DNS_ERROR"),("tls","SOURCE_TLS_ERROR"),
    ("timeout","SOURCE_TLS_OR_NETWORK_TIMEOUT"),("denied","HTTP_403")])
def test_transport_errors_are_not_evidence(error,code):
    import socket,ssl
    from urllib.error import HTTPError,URLError
    from app.broker_calendar.providers.base import fetch_public
    failures={"dns":URLError(socket.gaierror("dns")),
        "tls":URLError(ssl.SSLCertVerificationError("certificate")),
        "timeout":URLError(TimeoutError("handshake operation timed out")),
        "denied":HTTPError(hfm.SCHEDULE,403,"Forbidden",{},None)}
    class Opener:
        def open(self,*args,**kwargs):raise failures[error]
    with pytest.raises(SourceError,match=code):
        fetch_public(hfm.SCHEDULE,hfm.URLS,opener=Opener())


def test_browser_capture_does_not_complete_other_roles(tmp_path):
    from app.broker_calendar.sources import browser_capture
    repo=CalendarRepository(EvidenceStore(tmp_path/"partial.sqlite"))
    now=1800000000000
    browser_capture(repo,role="HOLIDAY_SCHEDULE",url=hfm.SCHEDULE,raw=schedule(),captured=now,
                    now=now,scope="scope",group="Cryptos",symbol="#BTCUSD")
    assert repo.cached_source("HOLIDAY_SCHEDULE","scope",now)
    assert repo.cached_source("CRYPTO_HOURS","scope",now) is None
    with pytest.raises(SourceError):
        browser_capture(repo,role="CRYPTO_HOURS",url=hfm.CRYPTO,raw=schedule(),captured=now,
                        now=now,scope="scope",group="Cryptos",symbol="#BTCUSD")


def test_reviewed_legacy_calendar_requires_current_native_binding(tmp_path):
    from app.broker_calendar.native import request_id
    from app.session_calendar import install_reviewed_calendar,calendar_status
    now=1800000000000
    path=tmp_path/"calendars.json"
    store=EvidenceStore(tmp_path/"legacy.sqlite")
    binding={"slot":"smc","server":"Other-Demo","fingerprint":"fp","stream_id":"s",
             "stream_epoch":1,"generation":2,"time_proof":{"status":"VERIFIED","binding":"clock",
             "observed_server_offset_ms":7200000}}
    rid=request_id("account","Other-Demo","X","s",1,2)
    fence={k:binding[k] for k in ("fingerprint","stream_id","stream_epoch","generation")}
    fence.update(request_id=rid,clock_binding="clock")
    row={"account_key":"account","symbol":"X","verified":True,"source":"https://broker.example/schedule",
         "known_at_msc":now,"coverage_start_msc":now-1000,"coverage_end_msc":now+10000,
         "sessions":[{"trading_day":"day","start_msc":now-1000,"end_msc":now+10000}],
         "calendar_binding":fence}
    install_reviewed_calendar(row,b"reviewed", "account","X",now,path,store)
    native={**fence,"account_key":"account","server":"Other-Demo","symbol":"X","clock_verified":True,
            "sample_utc_ms":now,"trade_server_ms":now+7200000,"observed_server_offset_ms":7200000}
    with patch("app.quad_market.read",return_value=native):
        assert calendar_status("account","X",now,path,store,binding)[1]=="VERIFIED_DATED"
        assert calendar_status("account","X",now,path,store,{**binding,"stream_epoch":2})[0] is None
