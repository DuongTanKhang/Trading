"""Synthetic TEST fixtures. No broker execution or user databases."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace as NS

from app.bot_store import BotStore
from app.shadow_execution import ShadowBook
from app.shadow_ledger import resolve_ledger, set_control, slot_control_id, new_cohort
from app.real_research import virtual_account
from app.daily_target import evaluate
from app.shadow_recovery import historical_estimate
from app.analysis_trace import stable_id
from app.method_entries import MethodSetup
from app.method_runtime import causal_confirmation
from test_method_entry_v36 import bars, BASE

KEY=("test-account","smc","XAUUSD.test")
COST={"verified":True,"commission_per_lot":"1","fee_per_lot":"0",
      "swap_reserve_per_lot":"0","slippage_ticks":"0"}
SIZE=NS(volume=Decimal(".01"),estimated_loss=Decimal("1"),estimated_margin=Decimal("10"),
        effective_budget=Decimal("2"),reason="READY")


def plan(n):
    return NS(id="plan"+str(n),candidate_id="candidate"+str(n),setup_id="setup"+str(n),
        strategy_version="test-1",created_at_msc=1000,valid_until_msc=864000000,
        zone_id="z",reaction_id="r",entry_timeframe="M3",direction="BUY",
        expected_entry=100,stop_loss=95,take_profit=110,trading_style="")


def book(store,ledger):
    b=ShadowBook(store,*KEY)
    b.virtual_ledger=ledger
    b.cost_model=COST
    return b


def test_isolated_admission_and_quota_restart(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    a,b,c=(book(store,x) for x in ("A","B","C"))
    for x in (a,b,c):
        assert x.start(plan(1),SIZE,2000,max_daily_entries=1).state=="SHADOW_OPENED"
    a.observe(111,111.01,3000,lambda t,p:Decimal("1"))
    assert a.start(plan(2),SIZE,4000,max_daily_entries=1).reason=="DAILY_ENTRY_CAP"
    resumed=book(store,"B")
    resumed.recover()
    assert next(iter(resumed.open.values()))["position_state"]=="SUSPENDED_NO_FEED"
    assert resumed.start(plan(3),SIZE,4000,max_daily_entries=5).reason=="SHADOW_RECOVERY_PENDING"
    assert len(store.page(*KEY,"journey")["rows"])==3


def test_atomic_pause_and_duplicate(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    def start(_):
        return book(store,"A").start(plan(1),SIZE,2000,max_daily_entries=5).state
    with ThreadPoolExecutor(max_workers=6) as pool:
        states=list(pool.map(start,range(12)))
    assert states.count("SHADOW_OPENED")==1
    set_control(store,KEY,slot_control_id(KEY),"KILL")
    assert book(store,"B").start(plan(2),SIZE,2000).reason=="SHADOW_CONTROL_PAUSED"
    set_control(store,KEY,slot_control_id(KEY),"RESUME")
    assert book(store,"B").start(plan(2),SIZE,2000).state=="SHADOW_OPENED"


def test_legacy_scoped_fill_counts_without_rewriting(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    legacy={"id":"old","plan_id":"old-plan","setup_id":"old-setup","mode":"SHADOW",
            "virtual_ledger":"A","opened":2000}
    store.append(*KEY,"journey","old",legacy)
    store.append(*KEY,"closed","old-close",{"journey_id":"old","mode":"SHADOW",
        "virtual_ledger":"A","data_quality":"COMPLETE","net_pnl":"1"})
    assert book(store,"A").start(plan(2),SIZE,4000,max_daily_entries=1).reason=="DAILY_ENTRY_CAP"
    assert store.get(*KEY,"journey","old")==legacy
    assert book(store,"B").start(plan(2),SIZE,4000,max_daily_entries=1).state=="SHADOW_OPENED"


def test_cohort_stable_and_explicit_new_preserves_history(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    store.save_config(*KEY,0,{"mode":"SHADOW"})
    args=dict(style="INTRADAY",variant="BASELINE",lane="PRIMARY",initial=1000,costs=COST,profile="p")
    first,ok=resolve_ledger(store,KEY,**args)
    assert ok
    assert resolve_ledger(store,KEY,**{**args,"initial":900})[0]["ledger"]==first["ledger"]
    assert not resolve_ledger(store,KEY,**{**args,"costs":{**COST,"fee_per_lot":"2"}})[1]
    result=new_cohort(store,KEY,**args,revision=1,expected_ledger=first["ledger"])
    assert result["ledger"]!=first["ledger"]
    assert resolve_ledger(store,KEY,**args)[0]["ledger"]==result["ledger"]
    assert store.page(*KEY,"shadow-cohort")["rows"]


def test_kpi_and_margin_are_ledger_scoped(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    cfg={"active_style":"INTRADAY","daily_target_mode":"MONEY","daily_target_value":"10",
         "_shadow_ledger":"A"}
    evidence={"complete":True,"net":"12","count":1}
    assert evaluate(store,KEY,cfg,None,2000,"SHADOW",evidence)["block_new_entries"]
    assert evaluate(store,KEY,{**cfg,"daily_target_mode":"OFF"},None,2100,"SHADOW",
                    {"complete":True,"net":"0"})["state"]=="TARGET_REACHED"
    assert not evaluate(store,KEY,{**cfg,"_shadow_ledger":"B"},None,2100,"SHADOW",
                        {"complete":True,"net":"0"})["block_new_entries"]
    b=book(store,"B")
    b.start(plan(1),SIZE,2000)
    account,_=virtual_account(store,KEY,1000,NS(currency="USD"),b,100,100.01,lambda t,p:0,2000)
    assert account.margin_free==990


def test_causal_confirmation_survives_next_close_and_invalidates(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    initial=bars([(100,101,99,100)]*5+[(100,104,99.5,103)])
    setup=MethodSetup("s","wyckoff","WYCKOFF_RANGE_CONTINUATION","BUY","M15",
        BASE+4*60000,BASE+12*60000,99,101,90,("e",),{})
    now=initial[-1].closed_at_msc
    first=causal_confirmation(store,KEY,setup,"M1",{"bars":initial},now,102,103)
    assert first.state=="ANALYSIS_READY"
    later=bars([(100,101,99,100)]*5+[(100,104,99.5,103),(103,104,102,103)])
    again=causal_confirmation(store,KEY,setup,"M1",{"bars":later},now+60000,102,103)
    assert again.evidence_ids==first.evidence_ids and again.state=="ANALYSIS_READY"
    invalid=causal_confirmation(store,KEY,setup,"M1",{"bars":later},now+60001,89,90)
    assert invalid.reason=="STRUCTURAL_INVALIDATED"
    assert causal_confirmation(store,KEY,setup,"M1",{"bars":later},now+60002,102,103).state=="WAIT"


def test_history_preserves_same_millisecond_order_and_is_estimate():
    result=historical_estimate({"direction":"BUY","sl":95,"tp":110},
        [(1001,94,95),(1001,111,112)],1000,1003)
    assert result["quality"]=="HISTORICAL_ESTIMATE"
    assert result["first_exit_estimate"]["reason"]=="STOP_LOSS"
    assert result["reason"]=="COVERAGE_NOT_CERTIFIED"


def test_replay_labels_fixture_and_accepts_same_millisecond_quotes():
    from app.style_replay import replay_styles
    rows=replay_styles(symbol="TEST",datasets={},events=[
        {"tick_msc":5000,"received_at_msc":5000,"bid":99,"ask":100},
        {"tick_msc":5000,"received_at_msc":5001,"bid":100,"ask":101}],
        spec={"tick_size":1,"point":1,"stops_level":0,"freeze_level":0,"volume_min":1,
              "volume_step":1,"volume_max":2,"money_per_price_unit_per_lot":1,"margin_per_lot":1},
        costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,
               "slippage_ticks":0},calendar_data=None,equity=100,risk_mode="MONEY",risk_value=1,
        hard_risk_pct=1,compare_entry_variants=True,data_source="SYNTHETIC_FIXTURE")
    assert len(rows)==36 and all(r["data_quality"]=="SYNTHETIC_FIXTURE" for r in rows)


def test_observation_gap_never_invents_a_close(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    b=book(store,"A")
    b.start(plan(1),SIZE,2000,quote={"bid":100,"ask":100.01})
    b.observe(111,111.01,8000,lambda t,p:Decimal("1"))
    assert next(iter(b.open.values()))["position_state"]=="UNRESOLVED_PATH"
    assert not store.page(*KEY,"closed")["rows"]


def test_changed_profile_cannot_close_with_current_contract(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    b=book(store,"A");b.profile_binding="original"
    b.start(plan(1),SIZE,2000,quote={"bid":100,"ask":100.01})
    b.observe(111,111.01,3000,lambda t,p:Decimal("1"),profile="changed",verify_profile=True)
    assert next(iter(b.open.values()))["position_reason"]=="PROFILE_BINDING_CHANGED"
    assert not store.page(*KEY,"closed")["rows"]


def test_verified_journal_replay_is_scoped_and_append_only(tmp_path):
    store=BotStore(tmp_path/"test.sqlite")
    b=book(store,"A")
    b.profile_binding="profile"
    b.time_offset_ms=0
    result=b.start(plan(1),SIZE,2000,quote={"bid":100,"ask":100.01})
    b.interrupt()
    b.observe(100,100.01,3000,lambda t,p:Decimal("1"))
    proof={"source":"SEQUENCED_TICK_JOURNAL","source_ref":"synthetic-test-journal",
        "virtual_ledger":"A","profile_binding":"profile","time_offset_ms":0,"start":2000,"end":4000,
        "ticks":[[1,2000,100,100.01],[2,3000,111,111.01],[3,4000,111,111.01]]}
    uid=stable_id("shadow-verified-path",result.journey_id)
    store.append(*KEY,"shadow-verified-path",uid,proof)
    b.observe(111,111.01,4000,lambda t,p:Decimal("1"))
    assert not b.open
    closed=store.page(*KEY,"closed")["rows"]
    assert len(closed)==1 and closed[0]["net_pnl"]=="1"
    assert closed[0]["recovery_evidence"]=="synthetic-test-journal"
