import hashlib
from datetime import datetime, timezone, date
from pathlib import Path
from unittest.mock import patch

import pytest
from app.broker_calendar import compiler as c
from app.broker_calendar.models import SourceDocument, Window, digest
from app.broker_calendar.providers import hfm
from app.broker_calendar.providers.base import SourceError, AllowlistedRedirect, fetch_public
from app.broker_calendar.repository import CalendarRepository, scope_id
from app.broker_calendar.service import make_proposal, clock_matches, weekly_hash, CalendarService
from app.research_evidence import EvidenceStore
from app.session_calendar import calendar_status, calendar_gate

FIXTURE = (Path(__file__).parent/"fixtures"/"hfm_schedule_dec2026.html").read_bytes()
CRYPTO = b"<p>Server maintenance takes place every Sunday between 09:00 and 13:00.</p>"
CONTACT = b"<p>Cryptocurrency pairs are tradable except for a break on Sundays from 09:00 to 09:30.</p>"


def ms(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()*1000)


def template(stamp):
    rows = [{"weekday": d, "from_raw": 0, "to_raw": 86400} for d in range(7)]
    return {"trade": rows, "quote": rows, "sample_utc_ms": stamp, "trade_server_ms": stamp+7200000,
            "clock_verified": True, "clock_binding": "clock", "observed_server_offset_ms": 7200000}


def context(stamp):
    from app.broker_calendar.native import request_id
    return {"slot": "smc", "account": "account", "server": "HFMarketsGlobal-Demo4", "symbol": "#BTCUSD",
            "fingerprint": "fp", "scope": scope_id("account", "HFMarketsGlobal-Demo4", "#BTCUSD", "fp", "smc"),
            "identity": {"fingerprint": "fp", "stream_id": "s", "stream_epoch": 2, "generation": 3,
                         "request_id": request_id("account","HFMarketsGlobal-Demo4","#BTCUSD","s",2,3)},
            "template": template(stamp), "real": False}


def documents(stamp):
    return [(SourceDocument(hfm.SCHEDULE, hashlib.sha256(FIXTURE).hexdigest(), stamp, None, None), FIXTURE)]


def test_hfm_table_and_mapping():
    offset, rows = hfm.parse_schedule(FIXTURE, "Cryptos", "#BTCUSD")
    assert offset == 7200
    assert [(r.day, r.action, r.wall_seconds) for r in rows][-2:] == [
        ("2027-01-01", "LATE_OPEN", 7200), ("2027-01-04", "NO_CHANGE", None)]
    assert rows[3].action == "EARLY_CLOSE" and rows[3].wall_seconds == 23*3600
    assert hfm.parse_schedule(FIXTURE, "Forex", "EURUSD")[1][4].action == "CLOSED"
    assert hfm.asset_group("#BTCUSD", {"currency_base":"BTC","currency_profit":"USD"}) == "Cryptos"
    assert hfm.asset_group("#BTCUSD", {"currency_base":"USD","currency_profit":"USD",
        "description":"Bitcoin vs US Dollar"}) == "Cryptos"
    for symbol in ("#BTCUSDr", "#BTCUSDx", "#BTCXAU"):
        assert hfm.asset_group(symbol, {"currency_base":"BTC","currency_profit":"USD"}) is None
    assert not hfm.matches_server("MetaQuotes-Demo")
    with pytest.raises(SourceError):
        hfm.parse_schedule(FIXTURE.replace(b"Trading Hours in GMT+2", b"Unknown"), "Cryptos", "#BTCUSD")
    with pytest.raises(SourceError):
        hfm.cell_override("2026-12-31", "unexpected")


def test_compilation_and_uncertainty():
    off, overrides = hfm.parse_schedule(FIXTURE, "Cryptos", "#BTCUSD")
    maintenance = hfm.maintenance(CRYPTO, CONTACT)
    assert maintenance == [(32400, 46800), (32400, 34200)]
    compiled = c.compile_calendar(template(1), overrides, off, maintenance)
    dec31 = [s for s in compiled["sessions"] if s["trading_day"] == "2026-12-31"]
    jan1 = [s for s in compiled["sessions"] if s["trading_day"] == "2027-01-01"]
    assert dec31[-1]["end_msc"] == ms("2026-12-31T21:00:00Z")
    assert jan1[0]["start_msc"] == ms("2027-01-01T00:00:00Z")
    assert not any(a <= ms("2026-12-27T09:00:00Z") < b for a,b in compiled["coverage"])
    sunday = [{"weekday":0,"from_raw":0,"to_raw":86400}]
    from app.broker_calendar.models import HolidayOverride
    out = c.compile_calendar({"trade":sunday,"quote":sunday}, [HolidayOverride("2026-12-27","NO_CHANGE")],
                             7200, maintenance)
    assert out["restrictions"]
    assert any(q["start_msc"] < s["end_msc"] for q in out["quote_sessions"] for s in out["sessions"])
    assert not any(s["start_msc"] <= ms("2026-12-27T09:00:00Z") < s["end_msc"] for s in out["sessions"])


def test_native_weekdays_and_dst():
    assert c.mt5_weekday(date(2026,12,27)) == 0
    assert c.weekly_rows([{"weekday":0,"from_raw":0,"to_raw":86400}]) == [(0,0,86400)]
    assert c.weekly_rows([{"weekday":1,"from_raw":79200,"to_raw":7200}]) == [(1,79200,93600)]
    with pytest.raises(ValueError):
        c.weekly_rows([{"weekday":1,"from_raw":0,"to_raw":0}])
    assert c.server_offset(date(2026,1,1)) == 7200
    assert c.server_offset(date(2026,7,1)) == 10800
    assert c.server_offset(c.last_sunday(2026,3)) is None
    assert c.server_offset(c.last_sunday(2026,10)) is None
    assert c.subtract(Window(0,10), Window(3,6)) == [Window(0,3),Window(6,10)]
    t = template(ms("2026-12-31T12:00:00Z"))
    assert clock_matches(t)
    assert not clock_matches({**t,"observed_server_offset_ms":10800000})
    assert not clock_matches({**t,"clock_verified":False})
    from app.broker_calendar.models import HolidayOverride
    summer = c.compile_calendar(template(1), [HolidayOverride("2026-07-06","NO_CHANGE")], 7200, [])
    assert summer["coverage"] == [[ms("2026-07-05T22:00:00Z"),ms("2026-07-06T22:00:00Z")]]
    assert summer["sessions"][0]["trading_day"] == "2026-07-06"
    assert summer["sessions"][-1]["trading_day"] == "2026-07-07"
    transition = c.compile_calendar(template(1), [HolidayOverride("2026-03-29","NO_CHANGE")],7200,[])
    assert not transition["coverage"]


def test_atomic_approval_binding_expiry_and_conflict(tmp_path):
    now = ms("2026-12-31T12:00:00Z")
    ctx = context(now)
    repo = CalendarRepository(EvidenceStore(tmp_path/"evidence.sqlite"))
    off, overrides = hfm.parse_schedule(FIXTURE, "Cryptos", "#BTCUSD")
    proposal = make_proposal(ctx, documents(now), off, overrides, hfm.maintenance(CRYPTO,CONTACT), now)
    repo.update(ctx["scope"], {"state":"PROPOSAL_READY"}, proposal.payload, documents(now), proposal.payload["material"])
    service = CalendarService(repo=repo)
    with pytest.raises(ValueError):
        service.approve(ctx, proposal.id, {**ctx["identity"],"stream_epoch":9}, now)
    with pytest.raises(ValueError):
        service.approve({**ctx,"real":True}, proposal.id, ctx["identity"], now)
    with pytest.raises(ValueError):
        service.approve(ctx, proposal.id, ctx["identity"], now+600001)
    assert service.approve(ctx, proposal.id, ctx["identity"], now) == 1
    row = {**ctx["template"],"account_key":"account","server":ctx["server"],"symbol":"#BTCUSD",
           "fingerprint":"fp","stream_id":"s","stream_epoch":2,"generation":3}
    binding = {"slot":"smc","server":ctx["server"],"fingerprint":"fp","stream_id":"s","stream_epoch":2,
               "generation":3,"time_proof":{"status":"VERIFIED","binding":"clock","observed_server_offset_ms":7200000}}
    with patch("app.quad_market.read", return_value=row):
        cal, status = calendar_status("account","#BTCUSD",now,store=repo.store,binding=binding)
        assert status == "VERIFIED_DATED" and calendar_gate(cal,now)[0]
        assert not calendar_gate(cal,ms("2026-12-31T21:30:00Z"))[0]
        assert calendar_status("account","#BTCUSD",now,store=repo.store,
            binding={**binding,"generation":4})[0] is None
        assert calendar_status("account","#BTCUSD",now+7*3600000,store=repo.store,binding=binding)[0] is None
    repo.update(ctx["scope"], {"state":"SOURCE_CONFLICT","invalidates":True})
    assert repo.approved(ctx["scope"])[0] is None


def test_renewal_and_material_change(tmp_path):
    now = ms("2026-12-31T12:00:00Z")
    ctx = context(now)
    repo = CalendarRepository(EvidenceStore(tmp_path/"e.sqlite"))
    off, overrides = hfm.parse_schedule(FIXTURE,"Cryptos","#BTCUSD")
    p = make_proposal(ctx, documents(now), off, overrides, [], now)
    repo.update(ctx["scope"], {"state":"PROPOSAL_READY"}, p.payload, documents(now), p.payload["material"])
    repo.approve(ctx["scope"], p.id, ctx["identity"], now)
    renewed = make_proposal(ctx, documents(now+1000), off, overrides, [], now+1000)
    repo.update(ctx["scope"], {"state":"PROPOSAL_READY"}, renewed.payload, documents(now+1000), renewed.payload["material"])
    assert repo.head(ctx["scope"])["generation"] == 2
    changed = make_proposal(ctx, documents(now+2000), off, overrides, [(32400,46800)], now+2000)
    repo.update(ctx["scope"], {"state":"PROPOSAL_READY"}, changed.payload, documents(now+2000), changed.payload["material"])
    assert repo.approved(ctx["scope"])[0] is None


def test_allowlist_and_source_failures():
    with pytest.raises(SourceError, match="SOURCE_NOT_ALLOWLISTED"):
        fetch_public("https://example.org", hfm.URLS)
    handler = AllowlistedRedirect(hfm.URLS)
    with pytest.raises(SourceError, match="INVALID_REDIRECT"):
        handler.redirect_request(None,None,302,"",{},"https://example.org")
    with pytest.raises(SourceError, match="MAINTENANCE_SOURCE_UNSUPPORTED"):
        hfm.maintenance(b"<p>unknown</p>",CONTACT)
    with pytest.raises(SourceError):
        hfm.parse_schedule(FIXTURE.replace(b"Late Open 02:00", b"unknown"),"Cryptos","#BTCUSD")


def test_native_request_fence(tmp_path):
    import json
    from app.broker_calendar.native import request_id, request_template, read_template
    rid = request_id("account","HFMarketsGlobal-Demo4","#BTCUSD","stream",1,2)
    assert request_template(tmp_path,"#BTCUSD",rid)
    assert request_id("account","HFMarketsGlobal-Demo4","#BTCUSD","stream",2,2) != rid
    files = tmp_path/"MQL5"/"Files"
    stamp = ms("2026-12-31T12:00:00Z")
    row = {**template(stamp),"schema":3,"request_id":rid,"login":123,"server":"HFMarketsGlobal-Demo4",
           "data_path":str(tmp_path),"build":5000,"symbol":"#BTCUSD"}
    (files/"trading-studio-session-v3.json").write_text(json.dumps(row),encoding="utf-8")
    assert read_template(tmp_path,123,row["server"],5000,"#BTCUSD",rid,stamp)
    assert not read_template(tmp_path,124,row["server"],5000,"#BTCUSD",rid,stamp)
    assert not read_template(tmp_path,123,row["server"],5000,"#BTCUSD","old",stamp)
    assert not read_template(tmp_path,123,row["server"],5000,"#BTCUSD",rid,stamp+90001)


def test_service_failure_and_epoch_change(tmp_path):
    now = ms("2026-12-31T12:00:00Z")
    ctx = context(now)
    ctx["metadata"] = {"currency_base":"USD","currency_profit":"USD","description":"Bitcoin vs US Dollar"}
    repo = CalendarRepository(EvidenceStore(tmp_path/"e.sqlite"))
    def unavailable(*args, **kwargs):
        raise SourceError("HTTP_403")
    svc = CalendarService(repo=repo, collect=unavailable, current=lambda slot:ctx)
    svc._run(ctx,False)
    assert repo.head(ctx["scope"])["status"]["state"] == "OFFICIAL_SOURCE_UNAVAILABLE"
    assert repo.approved(ctx["scope"])[0] is None
    switched = CalendarService(repo=repo, collect=unavailable,
                               current=lambda slot:{**ctx,"identity":{"stream_epoch":99}})
    previous = repo.head(ctx["scope"])
    switched._run(ctx,False)
    assert repo.head(ctx["scope"]) == previous
    svc.pool.shutdown()
    switched.pool.shutdown()


def test_source_failure_reports_exact_url_and_retry(tmp_path):
    from app.broker_calendar.service import failure_delay
    now = ms("2026-12-31T12:00:00Z")
    ctx = context(now)
    ctx["metadata"] = {"currency_base":"USD","currency_profit":"USD",
                       "description":"Bitcoin vs US Dollar"}
    repo = CalendarRepository(EvidenceStore(tmp_path/"retry.sqlite"))
    svc = CalendarService(repo=repo, current=lambda slot:ctx)
    with patch("app.broker_calendar.providers.base.fetch_public",
               side_effect=SourceError("SOURCE_TLS_OR_NETWORK_TIMEOUT")) as fetch:
        svc._run(ctx, False)
        status = repo.head(ctx["scope"])["status"]
        assert status["failed_url"] == hfm.SCHEDULE_EN
        assert status["retry_after_msc"] > 0
        count=fetch.call_count
        svc._run(ctx, True)
        assert fetch.call_count == count
    assert failure_delay("SOURCE_TLS_OR_NETWORK_TIMEOUT") == 60000
    assert failure_delay("HTTP_403") == 300000
    svc.pool.shutdown()
