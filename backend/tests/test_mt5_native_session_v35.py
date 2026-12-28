from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.broker_calendar.native import request_id
from app.mt5_native_session import (
    NATIVE, native_context, native_entry_gate, trade_permissions,
)
from app.session_calendar import BrokerCalendar, Session


def ms(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()*1000)


def evidence(now, offset=19800000):
    b={"server":"Other-Demo","fingerprint":"fp","stream_id":"stream",
       "stream_epoch":4,"generation":2,
       "time_proof":{"status":"VERIFIED","mapping_verified":True,"binding":"clock",
                     "observed_server_offset_ms":offset,"time_offset_ms":0}}
    rows=[{"weekday":d,"from_raw":0,"to_raw":86400} for d in range(7)]
    t={"schema":3,"kind":"WEEKLY_TEMPLATE_ONLY","account_key":"account","server":b["server"],
       "symbol":"XAUUSD.a","fingerprint":"fp","stream_id":"stream","stream_epoch":4,"generation":2,
       "request_id":request_id("account",b["server"],"XAUUSD.a","stream",4,2),
       "sample_utc_ms":now-1000,"trade_server_ms":now-1000+offset,"clock_verified":True,
       "clock_binding":"clock","observed_server_offset_ms":offset,"trade":rows,"quote":rows}
    return t,b


def test_native_is_current_window_only_and_uses_observed_offset():
    now=ms("2026-12-28T12:00:00")
    t,b=evidence(now)
    ctx,status=native_context(t,b,"account","XAUUSD.a",now)
    assert status=="NATIVE_TRADE_WINDOW_ACTIVE"
    assert ctx.grade=="NATIVE_WEEKLY_CURRENT_WINDOW"
    assert ctx.window.end_msc==ms("2026-12-28T18:30:00")
    assert ctx.closed_between(now,now+1000) is False
    assert ctx.bar_close("D1",now-1000,now) is None
    assert ctx.session_at(ctx.window.end_msc) is None
    assert native_entry_gate(ctx,now,demo=True,policy=NATIVE,started=True,style="SCALPING",
                             permission=None,max_hold=1800)[0]
    assert not native_entry_gate(ctx,now,demo=False,policy=NATIVE,started=True,style="SCALPING",
                                 permission=None,max_hold=1800)[0]
    assert not native_entry_gate(ctx,now,demo=True,policy=NATIVE,started=True,style="SWING",
                                 permission=None,max_hold=1800)[0]
    assert not native_entry_gate(ctx,ctx.window.end_msc-1000,demo=True,policy=NATIVE,started=True,
                                 style="SCALPING",permission=None,max_hold=1800)[0]


@pytest.mark.parametrize("field,value",[
    ("request_id","wrong"),("account_key","other"),("server","other"),("symbol","XAUUSD"),
    ("fingerprint","other"),("stream_id","other"),("stream_epoch",3),("generation",1),
    ("clock_binding","other"),("clock_verified",False),("observed_server_offset_ms",0),
    ("schema",2),("sample_utc_ms",1),
])
def test_scope_and_clock_rejected(field,value):
    now=ms("2026-12-28T12:00:00")
    t,b=evidence(now);t[field]=value
    assert native_context(t,b,"account","XAUUSD.a",now)[0] is None


def test_cross_midnight_multiple_sessions_and_ambiguous_rows():
    now=ms("2026-12-28T00:30:00")
    t,b=evidence(now,0)
    t["trade"]=[{"weekday":0,"from_raw":23*3600,"to_raw":3600},
                {"weekday":1,"from_raw":3*3600,"to_raw":4*3600}]
    t["quote"]=[{"weekday":1,"from_raw":0,"to_raw":86400}]
    ctx,_=native_context(t,b,"account","XAUUSD.a",now)
    assert ctx.window.start_msc==ms("2026-12-28T00:00:00")
    assert ctx.window.end_msc==ms("2026-12-28T01:00:00")
    t["trade"][0]["to_raw"]=t["trade"][0]["from_raw"]
    assert native_context(t,b,"account","XAUUSD.a",now)[0] is None


def test_weekend_zero_rows_do_not_invalidate_explicit_weekday_window():
    now=ms("2026-12-28T12:00:00")  # Monday
    t,b=evidence(now,0)
    rows=[{"weekday":d,"from_raw":0,"to_raw":82800} for d in range(1,6)]
    rows += [{"weekday":d,"from_raw":0,"to_raw":0} for d in (0,6)]
    t["trade"]=rows;t["quote"]=rows
    ctx,status=native_context(t,b,"account","XAUUSD.a",now)
    assert status=="NATIVE_TRADE_WINDOW_ACTIVE"
    assert ctx.window.end_msc==ms("2026-12-28T23:00:00")
    t["trade"]=rows+[{"weekday":1,"from_raw":0,"to_raw":0}]
    assert native_context(t,b,"account","XAUUSD.a",now)[0] is None


def test_previous_day_ambiguous_possible_overnight_remains_blocked():
    now=ms("2026-12-28T00:30:00")
    t,b=evidence(now,0)
    t["trade"].append({"weekday":0,"from_raw":3600,"to_raw":3600})
    assert native_context(t,b,"account","XAUUSD.a",now)[0] is None
    t["trade"][-1]={"weekday":0,"from_raw":0,"to_raw":0}
    assert native_context(t,b,"account","XAUUSD.a",now)[0] is not None


def test_known_restrictions_and_cutoff_win():
    now=ms("2026-12-28T12:00:00")
    t,b=evidence(now)
    s=Session("day",now-10000,now+3600000)
    cal=BrokerCalendar("reviewed",now-10000,now-10000,now+3600000,(s,),{},
                       restrictions=((now-1000,now+10000,"maintenance"),))
    assert native_context(t,b,"account","XAUUSD.a",now,dated=cal)[1]=="KNOWN_SESSION_RESTRICTION"
    cal=BrokerCalendar("reviewed",now-10000,now-10000,now+3600000,(s,),{},
                       restrictions=((now+600000,now+700000,"maintenance"),))
    ctx,_=native_context(t,b,"account","XAUUSD.a",now,dated=cal)
    assert ctx.window.end_msc==now+600000
    assert native_context(t,b,"account","XAUUSD.a",now,dated_status="CALENDAR_REVALIDATION_REQUIRED")[0] is None


def test_permissions_and_explicit_policy():
    mt=SimpleNamespace(ACCOUNT_TRADE_MODE_DEMO=0)
    a=SimpleNamespace(trade_mode=0,login=1,server="s",trade_allowed=True,trade_expert=True)
    terminal=SimpleNamespace(connected=True,trade_allowed=True,tradeapi_disabled=False)
    info=SimpleNamespace(trade_mode=1)
    assert trade_permissions(mt,a,terminal,info,login=1,server="s",direction="BUY") is None
    assert trade_permissions(mt,a,terminal,info,login=1,server="s",direction="SELL")=="TRADE_MODE_BLOCKED"
    a.trade_mode=2
    assert trade_permissions(mt,a,terminal,info,login=1,server="s",direction="BUY")=="DEMO_REQUIRED"
    now=ms("2026-12-28T12:00:00");t,b=evidence(now)
    ctx,_=native_context(t,b,"account","XAUUSD.a",now)
    assert not native_entry_gate(ctx,now,demo=True,policy=NATIVE,started=False,style="SCALPING",
                                 permission=None,max_hold=1800)[0]


def test_config_defaults_strict_and_rejects_real_or_swing():
    from app.bot_store import DEFAULT,validate_config
    from app.trading_styles import style_config
    assert DEFAULT["session_policy"]=="STRICT_DATED"
    cfg={**DEFAULT,**style_config("SCALPING"),"session_policy":NATIVE}
    assert validate_config(cfg)["session_policy"]==NATIVE
    with pytest.raises(ValueError):validate_config(cfg,real=True)
    with pytest.raises(ValueError):validate_config({**cfg,**style_config("SWING")})


def test_native_spread_is_separate_and_restarts_on_evidence_change():
    from app.instrument_profile import ProfileMonitor
    from app.spread_policy import make_spread_quote,check_distribution
    monitor=ProfileMonitor(store=object())
    key=("account","smc","XAUUSD.a")
    profile={"scope":"scope","fingerprint":"fp"}
    clock={"status":"VERIFIED","mapping_verified":True,"binding":"clock",
           "time_offset_ms":0,"observed_server_offset_ms":19800000}
    info=SimpleNamespace(point=.01,trade_tick_size=.01)
    session=Session("native",100000,500000)
    for i in range(23):
        now=100000+i*1000
        tick=SimpleNamespace(bid=100,ask=100.02,time_msc=now)
        raw,qualified=monitor.ingest_quote(key,tick,info,now,profile=profile,stream="s",
            epoch=1,generation=1,clock=clock,session=session,verified=True,native_evidence="native1")
    quote=make_spread_quote(tick,info,now,30000)
    assert qualified["source"]=="NATIVE_OBSERVED_DISTRIBUTION"
    assert check_distribution(quote,qualified,now,"scope","fp",native_evidence="native1").passed
    assert not check_distribution(quote,qualified,now,"scope","fp").passed
    assert not check_distribution(quote,qualified,now,"scope","fp",native_evidence="native2").passed
    _,changed=monitor.ingest_quote(key,tick,info,now,profile=profile,stream="s",epoch=1,
        generation=1,clock=clock,session=session,verified=True,native_evidence="native2")
    assert changed is None


def test_export_is_not_rebound_to_changed_fingerprint(monkeypatch):
    from app.broker_calendar import native
    from app import quad_market
    writes=[];row={"sample_utc_ms":1000,"trade_server_ms":1000}
    monkeypatch.setattr(native,"_seen_bindings",{})
    monkeypatch.setattr(native,"request_template",lambda *a:True)
    monkeypatch.setattr(native,"read_template",lambda *a:row)
    monkeypatch.setattr(quad_market,"write",lambda *a:writes.append(a))
    args=dict(account="a",server="s",symbol="x",stream="s",epoch=1,generation=1,
              fingerprint="fp",data_path="unused",login=1,build=1,time_proof={},now=2000)
    native.publish_template("smc",**args)
    assert not writes
    row["sample_utc_ms"]=2100;args["now"]=2200
    native.publish_template("smc",**args)
    assert len(writes)==1
    args.update(fingerprint="new",now=2300)
    native.publish_template("smc",**args)
    assert len(writes)==1


def test_broker_retcodes_are_explained_without_sending():
    from app.demo_worker import broker_retcode_name
    mt=SimpleNamespace(TRADE_RETCODE_MARKET_CLOSED=10018,TRADE_RETCODE_INVALID_STOPS=10016)
    assert broker_retcode_name(mt,10018)=="BROKER_MARKET_CLOSED"
    assert broker_retcode_name(mt,10016)=="BROKER_INVALID_STOPS"
    assert broker_retcode_name(mt,None)=="BROKER_RESULT_UNKNOWN"
