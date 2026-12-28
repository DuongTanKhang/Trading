from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.bot_store import DEFAULT, validate_config
from app.main import app


def test_shadow_can_be_selected_while_risk_is_pending():
    cfg={**DEFAULT,"mode":"SHADOW"}
    assert validate_config(cfg)["risk_value"] is None
    with pytest.raises(ValueError,match="RISK_BUDGET_REQUIRED"):
        validate_config({**cfg,"mode":"DEMO_AUTO"})
    with pytest.raises(ValueError,match="RISK_BUDGET_REQUIRED"):
        validate_config(cfg,real=True)


def test_shadow_save_clears_unverified_binding_and_reports_pending():
    store=Mock();store.save_config.return_value=1
    cfg={**DEFAULT,"mode":"SHADOW","profile_binding":"a"*24}
    headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
    with patch("app.bot_api.scope",return_value=(("a","smc","XAUUSD"),{},False,store)), \
         patch("app.bot_api.research_profile",return_value=None), \
         patch("app.bot_api.snapshot",return_value={"instrument_binding":None}), \
         patch("app.bot_api.state.command"):
        response=TestClient(app).post("/api/demo/smc/bot/config",headers=headers,
            json={"expected_revision":0,"config":cfg})
    assert response.status_code==200,response.text
    assert response.json()["shadow_pending"]==["RISK_BUDGET_REQUIRED","PROFILE_DATA_UNAVAILABLE"]
    assert store.save_config.call_args.args[-1]["profile_binding"] is None
    assert store.save_config.call_args.args[-1]["cost_model"] is None


def test_shadow_save_uses_current_profile_without_waiting_for_old_worker_snapshot():
    from app.demo_cost_assumption import MODEL
    store=Mock();store.save_config.return_value=2
    profile={"status":"DEMO_ASSUMED_BINDING","binding":"a"*24,"policy_approved":True,
             "cost":{"model":MODEL}}
    cfg={**DEFAULT,"mode":"SHADOW","risk_value":1}
    headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
    with patch("app.bot_api.scope",return_value=(("a","smc","XAUUSD"),{},False,store)), \
         patch("app.bot_api.research_profile",return_value=profile), \
         patch("app.bot_api.snapshot",return_value={"instrument_binding":None}), \
         patch("app.bot_api.state.command"):
        response=TestClient(app).post("/api/demo/smc/bot/config",headers=headers,
            json={"expected_revision":1,"config":cfg})
    assert response.status_code==200,response.text
    assert response.json()["shadow_pending"]==[]
    saved=store.save_config.call_args.args[-1]
    assert saved["profile_binding"]==profile["binding"] and saved["cost_model"]==MODEL


def test_shadow_reports_cost_policy_and_save_independently():
    from app.shadow_readiness import shadow_pending
    cfg={"risk_value":10,"profile_binding":None}
    assert shadow_pending(cfg,{"status":"COST_MODEL_REQUIRED","policy_approved":True})==["COST_MODEL_REQUIRED"]
    assert shadow_pending(cfg,{"status":"COST_MODEL_REQUIRED","policy_approved":False})==[
        "COST_MODEL_REQUIRED","RISK_POLICY_REQUIRED"]
    profile={"status":"BINDING_VERIFIED","policy_approved":True,"binding":"a"*24}
    assert shadow_pending(cfg,profile,None,check_runtime=True)==["SHADOW_SAVE_REQUIRED","PROFILE_REFRESH_PENDING"]
    assert shadow_pending({**cfg,"profile_binding":"a"*24},profile,"a"*24,check_runtime=True)==[]


def test_demo_auto_still_rejects_unbound_profile():
    store=Mock()
    cfg={**DEFAULT,"mode":"DEMO_AUTO","risk_value":1}
    headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
    with patch("app.bot_api.scope",return_value=(("a","smc","XAUUSD"),{},False,store)), \
         patch("app.bot_api.research_profile",return_value=None), \
         patch("app.bot_api.snapshot",return_value={"instrument_binding":None}):
        response=TestClient(app).post("/api/demo/smc/bot/config",headers=headers,
            json={"expected_revision":0,"config":cfg})
    assert response.status_code==422
    store.save_config.assert_not_called()


def test_shadow_worker_waits_without_budget_or_broker_execution(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from app import demo_state, quad_market
    from app.autonomous_bot import BotRuntime
    from app.bot_store import BotStore
    monkeypatch.setattr(demo_state,"ROOT",tmp_path)
    store=BotStore(tmp_path/"bots.sqlite")
    key=("account","smc","XAUUSD")
    store.save_config(*key,0,validate_config({**DEFAULT,"mode":"SHADOW"}))
    execute=Mock(side_effect=AssertionError("Shadow must not execute"))
    bot=BotRuntime(store=store)
    try:
        bot.step(slot=key[1],account_key=key[0],symbol=key[2],stream="stream",epoch=1,
            display_generation=0,read=Mock(),info=SimpleNamespace(),tick=SimpleNamespace(),
            account=SimpleNamespace(),ledger={},base={"research_profile":{},"research_risk":None},
            live=True,execute=execute)
        snap=quad_market.read("smc","bot")
        assert snap["mode"]=="SHADOW" and snap["state"]=="WAIT"
        assert snap["reason"]=="RISK_BUDGET_REQUIRED"
        assert not snap["armed"] and not snap["running"]
        execute.assert_not_called()
    finally:bot.close("smc")


def test_unverified_history_gaps_are_research_only():
    from types import SimpleNamespace
    from app.mtf_market import MarketCache
    now=1_800_000_030_000; seconds=60; opening=now//60000*60000
    rows=[dict(time=(opening-i*60000-(172800000 if i>=4 else 0))//1000,
               open=100,high=101,low=99,close=100,tick_volume=10,real_volume=0,spread=1)
          for i in range(301,-1,-1)]
    def read(tf,start,count):
        return rows[-count:] if start==0 else rows[-count-1:-1]
    cache=MarketCache(); info=SimpleNamespace(point=.01)
    research=cache.refresh("scope",("M1",),now,read,info,allow_unverified_history_gaps=True)["M1"]
    assert research["state"]=="READY" and research["history_gaps"]>0
    assert all(b.verification_status=="OBSERVED_WITH_GAPS" for b in research["bars"])
    strict=cache.refresh("scope",("M1",),now,read,info)["M1"]
    assert strict["state"]=="UNAVAILABLE" and strict["reason"]=="CLOSED_HISTORY_GAP"
