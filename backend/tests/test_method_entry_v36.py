from dataclasses import replace
from datetime import datetime,timezone
from types import SimpleNamespace as NS
import pytest
from app.data import Candle
from app.mtf_market import KnownBar
from app.method_entries import (MethodSetup,discover_setups,confirm_method,hybrid_setups,VERSION)
from app.position_sizing import RiskPurpose,risk_gate
from app.execution_diagnostics import execution_diagnostics
from app.bot_store import DEFAULT,validate_config
from app.trading_styles import style_config

BASE=1_700_000_040_000

def bars(rows,tf="M1"):
    out=[]
    for i,(o,h,l,c,*volume) in enumerate(rows):
        t=BASE+i*60000
        stamp=datetime.fromtimestamp(t/1000,timezone.utc).isoformat()
        out.append(KnownBar(tf,t,t+60000,t+60000,Candle(stamp,o,h,l,c,volume[0] if volume else 100)))
    return tuple(out)

def mirror(rows):
    return [(200-o,200-l,200-h,200-c,*v) for o,h,l,c,*v in rows]

def test_wyckoff_spring_and_continuation_are_distinct():
    prior=[(100,101,99,100,100)]*20
    spring=prior+[(99.5,100.5,98,100,130),(100,100.2,98.5,99.5,70),
                  (99.5,102.5,99.4,102,120),(101.5,102,100.8,101.5,85)]
    for rows,d in ((spring,"BUY"),(mirror(spring),"SELL")):
        b=bars(rows); now=b[-1].closed_at_msc
        setups=discover_setups("wyckoff","WYCKOFF_SPRING_TEST","M1",b,now,.01)
        assert any(s.direction==d for s in setups)
        assert not discover_setups("wyckoff","WYCKOFF_SPRING_TEST","M1",b[:-1],now-60000,.01)
    continuation=prior+[(100,103,100,102,120),(102,102.2,100.9,101.5,90),
                         (101.5,102,100.5,101.5),(101.5,102,100.5,101.5)]
    b=bars(continuation);now=b[-1].closed_at_msc
    assert discover_setups("wyckoff","WYCKOFF_RANGE_CONTINUATION","M1",b,now,.01)
    assert not discover_setups("wyckoff","WYCKOFF_SPRING_TEST","M1",b,now,.01)

def test_confirmation_requires_available_closed_bars_and_continuous_history():
    rows=[(100,h,99,100) for h in (101,102,101,102,103,105,103,102,101)]
    rows.append((100,107,99,106))
    b=bars(rows); now=b[-1].closed_at_msc
    setup=MethodSetup("s","smc","SMC_OB_RETEST","BUY","M1",BASE+8*60000,
        now+300000,99,101,90,("e",),{"setup_kind":"OB_CANDIDATE_RETEST"})
    result=confirm_method(setup,"M1",b,now)
    assert result.state=="ANALYSIS_READY"
    late=(*b[:-1],replace(b[-1],available_at_msc=now+1))
    assert confirm_method(setup,"M1",late,now).state=="WAIT"
    gap=(*b[:-2],replace(b[-2],opened_at_msc=b[-2].opened_at_msc-1000),b[-1])
    assert confirm_method(setup,"M1",gap,now).reason=="ENTRY_EXPIRED_OR_GAP"
    assert confirm_method(setup,"M1",b,setup.expires_at_msc).state=="WAIT"
    assert confirm_method(replace(setup,invalidation=100),"M1",b,now).reason=="STRUCTURAL_INVALIDATED"

def test_hybrid_overlap_temporal_opposition_and_stale():
    a=MethodSetup("a","wyckoff","x","BUY","M5",100,1000,10,12,8,("a",),{})
    b=MethodSetup("b","smc","x","BUY","M5",120,1000,13,14,9,("b",),{})
    assert not hybrid_setups("HYBRID_STRICT_ZONE_OVERLAP",[a,b],"M5",200,100)
    assert len(hybrid_setups("HYBRID_TEMPORAL_CONFLUENCE",[a,b],"M5",200,100))==1
    assert not hybrid_setups("HYBRID_TEMPORAL_CONFLUENCE",[a,b],"M5",200,10)
    opposing=replace(b,id="c",method="elliott",direction="SELL",known_at_msc=125)
    assert not hybrid_setups("HYBRID_TEMPORAL_CONFLUENCE",[a,b,opposing],"M5",200,100)
    assert not hybrid_setups("HYBRID_TEMPORAL_CONFLUENCE",[a,b],"M5",1000,100)

def test_smc_sweep_mss_fvg_first_retest_and_ob_lineage():
    rows=[(100,101,99,100)]*20+[(100,101,99,100)]*16
    rows[25]=(99,100,95,98)
    rows[28]=(101,105,100,104)
    rows[32]=(99,100,94,97)
    rows[33]=(97,107,97,106)
    rows[34]=(104,108,102,107)
    rows[35]=(104,105,100.5,103)
    for data,d in ((rows,"BUY"),(mirror(rows),"SELL")):
        b=bars(data);now=b[-1].closed_at_msc
        found=discover_setups("smc","SMC_SWEEP_MSS_FVG_RETEST","M1",b,now,.01)
        assert any(s.direction==d and s.context["setup_kind"]=="FVG_RETEST" for s in found)
    # A close through the zone on its first revisit prevents a later resurrection.
    rows[35]=(104,105,97,98)
    b=bars(rows)
    assert not discover_setups("smc","SMC_SWEEP_MSS_FVG_RETEST","M1",b,b[-1].closed_at_msc,.01)
    rows[35]=(104,105,99.5,103)
    for data,d in ((rows,"BUY"),(mirror(rows),"SELL")):
        b=bars(data)
        found=discover_setups("smc","SMC_OB_RETEST","M1",b,b[-1].closed_at_msc,.01)
        assert any(s.direction==d and s.context["setup_kind"]=="OB_CANDIDATE_RETEST" for s in found)

def test_wyckoff_lower_confirmation_and_m5_window():
    b=bars([(100,101,99,100)]*5+[(100,104,99.5,103)])
    setup=MethodSetup("w","wyckoff","WYCKOFF_RANGE_CONTINUATION","BUY","M15",
        BASE+4*60000,b[-1].closed_at_msc+600000,99,101,90,("e",),{})
    result=confirm_method(setup,"M1",b,b[-1].closed_at_msc)
    assert result.state=="ANALYSIS_READY"
    assert {x["id"] for x in result.checks}=={"lps_revisit","lps_departure","setup_known"}
    step=300000
    m5=tuple(replace(x,timeframe="M5",opened_at_msc=BASE+i*step,
        closed_at_msc=BASE+(i+1)*step,available_at_msc=BASE+(i+1)*step) for i,x in enumerate(b))
    setup=replace(setup,known_at_msc=BASE+step*4,expires_at_msc=BASE+step*9)
    assert confirm_method(setup,"M5",m5,BASE+step*6+200000).state=="ANALYSIS_READY"
    assert confirm_method(setup,"M5",m5,BASE+step*8).state=="WAIT"

def test_zone_lifecycle_first_touch_is_not_invalidation_or_reusable():
    from app.method_entries import zone_lifecycle
    b=bars([(104,106,103,105),(102,103,100,101),(101,105,100,104)])
    touch,events=zone_lifecycle(b,0,99,102,1)
    assert touch==2
    assert [x["state"] for x in events]==["CREATED","ACTIVE","TOUCHED","REACTION_CONFIRMED","MITIGATED"]
    broken=bars([(104,106,103,105),(102,103,97,98),(101,105,100,104)])
    touch,events=zone_lifecycle(broken,0,99,102,1)
    assert touch is None and events[-1]["state"]=="INVALIDATED"
    quiet=bars([(105,106,104,105)]*11)
    assert zone_lifecycle(quiet,0,99,102,1)[1][-1]["state"]=="EXPIRED"

def test_research_candidate_builds_structural_plan_without_broker(tmp_path):
    from app.method_runtime import confirmed_choice
    from app.trade_plan import build_plan
    b=bars([(100,101,99,100)]*5+[(100,104,99.5,103)])
    setup=MethodSetup("w","wyckoff","WYCKOFF_RANGE_CONTINUATION","BUY","M15",
        BASE+4*60000,b[-1].closed_at_msc+600000,99,101,90,("e",),{"range_high":110,"range_low":90})
    now=b[-1].closed_at_msc
    choice,confirmation=confirmed_choice(setup,"M1",{"bars":b},now,102,103,"X","","","M15",{})
    assert confirmation.state=="ANALYSIS_READY"
    plan=build_plan(choice[0],scope="test",slot="wyckoff",now=now,
        info=NS(trade_tick_size=1,point=1,trade_stops_level=0,trade_freeze_level=0),
        bid=102,ask=103,setup_active=True,zone=choice[1],frames={"M1":{"bars":b}})
    assert plan.stop_loss==90 and plan.take_profit==110
    skipped,reason=confirmed_choice(setup,"M1",{"bars":b},now,105,106,"X","","","M15",{})
    assert skipped is None and reason.reason=="MISSED_ENTRY"
    from app import learning_engine
    from app.bot_store import BotStore
    store=BotStore(tmp_path/"research.sqlite");key=("scope","wyckoff","X")
    candidate,zone,reaction,_,config,_=choice
    learning_engine.capture(store,*key,candidate,zone,reaction,{"M1":{"state":"READY","bars":b}},
                            config,now,102,103)
    saved=store.get(*key,"replay",candidate.id)
    assert learning_engine.replay(saved,"wyckoff","X")
    assert not learning_engine.replay({**saved,"bid":105,"ask":106},"wyckoff","X")

def test_swing_research_entry_timeframe_ranks_without_scalp_assumptions():
    from app.candidate_policy import ranked_choices
    c=NS(direction="BUY",entry_rule_version=VERSION,entry_confirmation_id="c",scalp_variant="",
         trading_style="SWING",entry_timeframe="M30",entry_evidence={"closed_at_msc":10},
         conditions=[{"passed":True}],id="c")
    item=(c,None,None,None,{"setup_timeframe":"H4"},NS(status="CONFIRMED"))
    assert ranked_choices([item],[])==[item]

def test_funnel_deduplicates_and_filters_by_session_style_variant(tmp_path):
    import time
    from app.bot_store import BotStore
    from app.entry_funnel import EntryFunnel,report
    store=BotStore(tmp_path/"funnel.sqlite");key=("scope","smc","X")
    funnel=EntryFunnel(store,key);now=int(time.time()*1000)
    for _ in range(2):
        funnel.record("ENTRY_WAIT","METHOD_EVIDENCE_PENDING",now=now,version="v",
            style="SCALPING",variant="SMC_OB_RETEST",session="day@1",known=1)
    funnel.record("ENTRY_WAIT","WAIT_ZONE_REACTION",now=now,version="v",
        style="INTRADAY",session="day@2",known=2)
    data=report(store,key,now-1000,now+5000,style="SCALPING",variant="SMC_OB_RETEST",session="day@1")
    assert data["stages"]=={"ENTRY_WAIT":1}
    assert data["facets"]["style"]==["INTRADAY","SCALPING"]
    assert data["events"][0]["reason_vi"]

def test_strict_impulse_rejects_invalid_counts():
    from app.analysis_trace import check_impulse
    from app.advanced import Pivot
    def count(prices):
        return [Pivot(-1 if i%2==0 else 1,p,i,i+2) for i,p in enumerate(prices)]
    assert check_impulse(count([100,110,105,120,113,125]))==1
    for prices in ([100,110,99,120,113,125],[100,110,105,120,109,125],
                   [100,110,105,112,111,125]):
        assert check_impulse(count(prices))==0

def test_market_cache_preserves_first_observation_of_unchanged_bars():
    from app.mtf_market import MarketCache
    cache=MarketCache();info=NS(point=.01)
    def read(tf,start,count):
        opening=clock[0]//60000*60000
        rows=[dict(time=(opening-i*60000)//1000,open=100,high=101,low=99,close=100,
                   tick_volume=10,real_volume=0,spread=1) for i in range(301,-1,-1)]
        return rows[-count:] if start==0 else rows[-count-1:-1]
    clock=[BASE+1000]
    first=cache.refresh("s",["M1"],clock[0],read,info)["M1"]["bars"]
    clock[0]+=60000
    second=cache.refresh("s",["M1"],clock[0],read,info)["M1"]["bars"]
    assert second[-2].opened_at_msc==first[-1].opened_at_msc
    assert second[-2].available_at_msc==first[-1].available_at_msc
    assert second[-1].available_at_msc==clock[0]

def test_elliott_count_survives_corrective_pivots():
    from app.method_entries import wave_counts
    points=[(0,105),(3,100),(8,110),(13,105),(18,120),(23,113),(28,125),
            (33,114),(38,121),(43,112),(47,116)]
    values=[]
    for (a,x),(b,y) in zip(points,points[1:]):
        values.extend(x+(y-x)*(i-a)/(b-a) for i in range(a,b))
    values.append(points[-1][1])
    b=bars([(v,v+.1,v-.1,v) for v in values])
    counts=wave_counts(b,"M1")
    assert any(c.direction=="BUY" for c,_,_ in counts)
    for variant in ("EW_IMPULSE_CORRECTION_CONTINUATION","EW_CORRECTION_COMPLETION"):
        found=discover_setups("elliott",variant,"M1",b,b[-1].closed_at_msc,.01)
        assert any(s.direction=="BUY" and s.context["count_id"]==counts[0][0].id for s in found)

def test_purpose_fail_closed_and_real_demo_permissions():
    cfg={"max_tick_age_sec":10,"max_spread_points":10,"max_drawdown_pct":5,
         "max_daily_loss_pct":2,"min_free_margin":0}
    tick=NS(bid=100,ask=100.01,time_msc=100000)
    info=NS(point=.01,trade_tick_size=.01)
    account=NS(equity=100,margin_free=100,trade_mode=0,trade_allowed=False,trade_expert=False)
    ledger={"peak":100,"day_start_equity":100,"broker_verified":True}
    assert risk_gate(cfg,tick,info,account,ledger,100)=="RISK_PURPOSE_UNVERIFIED"
    assert risk_gate(cfg,tick,info,account,ledger,100,purpose=RiskPurpose.BROKER_DEMO_PREFLIGHT)=="TRADING_DISABLED"
    assert risk_gate(cfg,tick,info,account,{**ledger,"virtual":True},100,
                     purpose=RiskPurpose.BROKER_DEMO_PREFLIGHT)=="VIRTUAL_ACCOUNT_FORBIDDEN_FOR_EXECUTION"
    assert risk_gate(cfg,tick,info,account,ledger,100,
                     purpose=RiskPurpose.SHADOW_SIMULATION)=="SHADOW_VIRTUAL_LEDGER_REQUIRED"
    assert risk_gate(cfg,tick,info,account,{**ledger,"virtual":True},100,
                     purpose=RiskPurpose.SHADOW_SIMULATION) is None
    account.trade_mode=2
    assert risk_gate(cfg,tick,info,account,ledger,100,purpose=RiskPurpose.BROKER_DEMO_PREFLIGHT)=="DEMO_ACCOUNT_REQUIRED"

def test_shadow_diagnostics_do_not_require_arm_or_broker_permissions():
    d=execution_diagnostics(facts={"demo_verified":False,"simulation_calendar_ok":True},
        cfg={"mode":"SHADOW"},data={},armed=False,running=False,real=True)
    checks={c["code"]:c for c in d["checks"]}
    for code in ("DEMO_ACCOUNT_REQUIRED","NOT_ARMED","NOT_RUNNING","VERSION_NOT_ELIGIBLE","POSITION_OR_ORDER_OPEN"):
        assert checks[code]["status"]=="NOT_APPLICABLE"
    assert not d["entry_allowed"] and d["scope"]=="SIMULATION_READINESS"
    demo=execution_diagnostics(facts={},cfg={"mode":"DEMO_AUTO"},data={},armed=False,running=False,real=True)
    assert "DEMO_ACCOUNT_REQUIRED" in {c["code"] for c in demo["active_blockers"]}

def test_research_variants_never_enable_demo():
    cfg={**DEFAULT,**style_config("SCALPING"),"research_entry_variant":"SMC_OB_RETEST"}
    assert validate_config({**cfg,"mode":"SHADOW"})["research_entry_variant"]=="SMC_OB_RETEST"
    with pytest.raises(ValueError,match="RESEARCH_VARIANT_SHADOW_ONLY"):
        validate_config({**cfg,"mode":"DEMO_AUTO"})
