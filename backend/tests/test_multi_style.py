import tempfile
import unittest
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.trading_styles import *
from app.bot_store import BotStore, DEFAULT, validate_config
from app.session_calendar import parse_calendar
from app.position_manager import *
from app.position_sizing import style_cost_gate
from app.mtf_market import MarketCache, KnownBar
from app.data import Candle
from app.style_replay import replay_styles, pack_frames
from app.management_research import replay_management, VARIANTS
from app.style_research import binding, summarize, evaluate_style
from app.strategy_versions import demo_eligible
from app.demo_position_adapter import pending_management, reconcile_management
from app.trade_plan import TradePlan
from app.bot_api import replay_dataset, StyleReplayBody, replay_styles_api, style_replay_history, style_replay_report
from fastapi import HTTPException


def calendar_row():
    return {"account_key":"a","symbol":"X","verified":True,"source":"broker dated export",
        "known_at_msc":1000,"coverage_start_msc":1000,"coverage_end_msc":1000000,
        "sessions":[{"trading_day":"day1","start_msc":10000,"end_msc":100000},
                    {"trading_day":"day1","start_msc":120000,"end_msc":200000},
                    {"trading_day":"day2","start_msc":300000,"end_msc":400000}],
        "native_bars":[{"timeframe":"D1","open_msc":10000,"close_msc":200000}]}


def snapshot(**kw):
    base=ManagementSnapshot("p",2000,True,True,True,1,100,95,115,108,109,1000,10000,None,
                            min_stop_distance=1,tick_size=1)
    return replace(base,**kw)


class StyleTests(unittest.TestCase):
    def test_policy_matrix(self):
        self.assertEqual(len(STYLE_POLICIES),3)
        self.assertEqual(get_style_policy("SCALPING").max_hold_seconds,1800)
        self.assertEqual(get_style_policy("INTRADAY").max_hold_seconds,43200)
        self.assertEqual(get_style_policy("SWING").context_tfs,("W1","D1","H4"))
        self.assertEqual(get_style_policy("SWING").entry_tfs,("M30","M15","M5"))
        self.assertFalse(get_style_policy("SCALPING").overnight_allowed)

    def test_config_style_is_separate_from_mode_and_approval(self):
        for style in TradingStyle:
            c=validate_config({**DEFAULT,**style_config(style),"risk_value":"0.5","mode":"SHADOW"})
            self.assertEqual(c["active_style"],style.value)
            with self.assertRaises(ValueError):validate_config({**c,"entry_timeframes":["M1"]})
            with self.assertRaises(ValueError):validate_config({**c,"demo_direct":True})
            with self.assertRaises(ValueError):validate_config({**c,"mode":"DEMO_AUTO"},real=True)
        with tempfile.TemporaryDirectory() as d:
            store=BotStore(Path(d)/"bot.sqlite")
            self.assertFalse(demo_eligible(store,"a","smc","X",c))

    def test_approval_binding_changes_with_risk_style_and_cost(self):
        c={**DEFAULT,**style_config("SCALPING"),"risk_value":"1"}
        k=binding("a","smc","X",c)
        for changed in ({"risk_value":"2"},{"active_style":"SWING"},{"cost_model":{"verified":True}}):
            self.assertNotEqual(k,binding("a","smc","X",{**c,**changed}))

    def test_store_backup_and_revision(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"bot.sqlite";s=BotStore(path)
            s.save_config("a","smc","X",0,dict(DEFAULT))
            c={**DEFAULT,**style_config("SWING")}
            s.save_config("a","smc","X",1,c)
            self.assertTrue(path.with_name(path.name+".pre-style-v3.bak").exists())
            self.assertEqual(s.config("a","smc","X")["revision"],2)
            with self.assertRaises(ValueError):s.save_config("a","smc","X",1,c)

    def test_calendar_scope_break_and_cutoff(self):
        c=parse_calendar(calendar_row(),"a","X",50000)
        self.assertEqual(c.cutoff(50000),200000)
        self.assertIsNone(c.session_at(110000))
        self.assertTrue(c.closed_between(100000,120000))
        self.assertFalse(c.closed_between(90000,120000))
        self.assertIsNone(parse_calendar(calendar_row(),"b","X",50000))
        self.assertIsNone(parse_calendar({**calendar_row(),"verified":False},"a","X",50000))
        self.assertIsNone(c.bar_close("D1",10000,100000))
        self.assertEqual(c.bar_close("D1",10000,200000),200000)

    def test_calendar_expiry_overlap_and_future_evidence(self):
        r=calendar_row();r["sessions"][1]["start_msc"]=90000
        self.assertIsNone(parse_calendar(r,"a","X",50000))
        self.assertIsNone(parse_calendar(calendar_row(),"a","X",999))
        self.assertEqual(MarketCache().refresh("x",["W1"],50000,lambda *x:None,NS(),calendar=None)["W1"]["state"],
                         "CALENDAR_UNVERIFIED")

    def test_management_guards_and_symmetric_exits(self):
        self.assertEqual(decide_management(snapshot(broker_owned=False)).reason,"OWNERSHIP_UNVERIFIED")
        self.assertEqual(decide_management(snapshot(fresh=False)).kind,"HOLD")
        self.assertEqual(decide_management(snapshot(bid=110,ask=109)).kind,"HOLD")
        self.assertEqual(decide_management(snapshot(now_msc=10000)).reason,"MAX_HOLD_REACHED")
        self.assertEqual(decide_management(snapshot(cutoff_msc=1500)).reason,"SESSION_CUTOFF")
        self.assertEqual(decide_management(snapshot(thesis_invalidated=True)).kind,"HOLD")
        self.assertEqual(decide_management(snapshot(thesis_invalidated=True,evidence_id="x")).kind,"EXIT_REMAINDER")

    def test_stop_grid_no_increase_and_freeze(self):
        s=snapshot(structural_trailing_enabled=True,proposed_structural_sl=103.8,evidence_id="pivot")
        self.assertEqual(decide_management(s).stop,D(103))
        self.assertFalse(structural_stop_allowed(s,94))
        self.assertFalse(structural_stop_allowed(s,108))
        sell=snapshot(direction=-1,entry=100,current_sl=105,current_tp=85,bid=91,ask=92,
                      structural_trailing_enabled=True,proposed_structural_sl=97.2,evidence_id="pivot")
        self.assertEqual(decide_management(sell).stop,D(98))
        self.assertFalse(structural_stop_allowed(sell,106))

    def test_partial_and_break_even_costs(self):
        self.assertIsNone(split_volume(".01",".5",".01",".01"))
        self.assertEqual(split_volume(".03",".5",".01",".01"),(D(".01"),D(".02")))
        self.assertEqual(break_even_price(direction=1,entry=100,tick_size=1,low=100,high=110,
                         net_at_price=lambda p:p-102),D(102))
        self.assertEqual(break_even_price(direction=-1,entry=100,tick_size=1,low=90,high=100,
                         net_at_price=lambda p:98-p),D(98))
        self.assertIsNone(break_even_price(direction=1,entry=100,tick_size=1,low=100,high=110,
                          net_at_price=lambda p:float("nan")))

    def test_position_snapshot_uses_actual_fill(self):
        plan={"id":"p","trading_style":"SWING","style_version":"s","strategy_version":"v","setup_id":"u",
              "entry_timeframe":"M15","management_timeframes":["H1"],"direction":"BUY","stop_loss":90,
              "take_profit":120,"setup_invalidation":89,"max_hold_seconds":10,"management_policy_version":"m"}
        snap=position_intent(plan,5000,"20")
        self.assertEqual(snap.max_hold_until_msc,15000)
        self.assertEqual(snap.opened_at_msc,5000)

    def test_swing_requires_overnight_evidence(self):
        p=NS(trading_style="SWING",direction="BUY",symbol="X",expected_entry=100,take_profit=110)
        costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0}
        self.assertEqual(style_cost_gate(None,p,{"cost_model":costs},NS(),99,100,1,now_msc=5000),
                         "OVERNIGHT_COST_UNVERIFIED")

    def test_scalp_spread_requires_fresh_session_distribution(self):
        p=NS(trading_style="SCALPING",direction="BUY",symbol="X",expected_entry=100,take_profit=120)
        mt=NS(ORDER_TYPE_BUY=0,ORDER_TYPE_SELL=1,order_calc_profit=lambda t,s,v,a,b:(b-a)*v)
        info=NS(trade_tick_size=1,point=1)
        costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0}
        cfg={"cost_model":costs,"research_binding":{"spread_scope":"s","fingerprint":"f"},
             "spread_observations":{"count":20,"p95_bps":110,"source":"OBSERVED_BID_ASK","scope":"s",
             "fingerprint":"f","coverage_ms":10000,"session_start_msc":1000,
             "session_end_msc":50000,"observed_at_msc":20000,"last_tick_msc":19900}}
        self.assertIsNone(style_cost_gate(mt,p,cfg,info,99,100,1,now_msc=20000))
        self.assertEqual(style_cost_gate(mt,p,cfg,info,99,102,1,now_msc=20000),"SPREAD_OUTLIER")
        self.assertEqual(style_cost_gate(mt,p,cfg,info,99,100,1,now_msc=51000),"SPREAD_DISTRIBUTION_REQUIRED")
        self.assertEqual(style_cost_gate(mt,p,{"cost_model":costs},info,99,100,1,now_msc=20000),"SPREAD_DISTRIBUTION_REQUIRED")

    def test_management_intent_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            s=BotStore(Path(d)/"b.sqlite")
            self.assertTrue(s.reserve_management("a","smc","X","i",{"time":1000,"position_id":1,"before_volume":"1"}))
            self.assertFalse(s.reserve_management("a","smc","X","i",{}))
            self.assertEqual(len(pending_management(s,"a","smc","X")),1)
            s.append("a","smc","X","management-result","r",{"intent_id":"i","state":"SENDING"})
            class NoDeals:
                def history_deals_get(self,*a):return []
                DEAL_ENTRY_OUT=1;DEAL_ENTRY_OUT_BY=3
            reconcile_management(NoDeals(),s,"a","smc","X",9)
            self.assertEqual(len(pending_management(s,"a","smc","X")),1)

    def test_evaluation_never_approves_empty_samples(self):
        with tempfile.TemporaryDirectory() as d:
            s=BotStore(Path(d)/"b.sqlite")
            c={**DEFAULT,**style_config("INTRADAY"),"risk_value":"1"}
            self.assertEqual(evaluate_style(s,"a","smc","X",c)["status"],"COLLECTING")
            self.assertIsNone(summarize([])["net_expectancy_r"])

    def test_frames_never_use_forming_or_unavailable_bars(self):
        rows=[Candle(datetime.fromtimestamp(i*60,timezone.utc).isoformat(),1,2,.5,1,1) for i in range(1,64)]
        opens=[int(datetime.fromisoformat(c.time).timestamp()*1000) for c in rows]
        now=opens[-1]+1000
        f=pack_frames({"M1":(opens,rows)},None,now,0)["M1"]
        self.assertEqual(f["state"],"READY")
        self.assertTrue(all(b.closed_at_msc<=now and b.opened_at_msc<opens[-1] for b in f["bars"]))
        self.assertEqual(pack_frames({"W1":(opens,rows)},None,now,0)["W1"]["state"],"UNAVAILABLE")

    def test_replay_rejects_overlapping_or_mislabeled_frames(self):
        rows=[Candle(datetime.fromtimestamp(i*60,timezone.utc).isoformat(),1,2,.5,1,1) for i in range(1,64)]
        opens=[int(datetime.fromisoformat(c.time).timestamp()*1000) for c in rows]
        self.assertEqual(pack_frames({"M5":(opens,rows)},None,opens[-1]+1000,0)["M5"]["state"],"HISTORY_UNVERIFIED")

    def test_replay_requires_declared_bid_and_timeframe(self):
        row={"source":"uploaded_csv","summary":{"provenance":{"price_basis":"bid","timeframe":"M5"}},"candles":[1]}
        self.assertEqual(replay_dataset(row,"M5"),[1])
        for bad,tf in (({**row,"source":"synthetic"},"M5"),(row,"M1"),({**row,"summary":{}},"M5")):
            with self.assertRaises(HTTPException):replay_dataset(bad,tf)

    def test_replay_report_is_stored_separately_and_can_be_loaded(self):
        from app import demo_state,db
        row={"symbol":"X","quote_currency":"USD","source":"uploaded_csv","candles":[],
             "summary":{"provenance":{"price_basis":"bid","timeframe":"M5"}}}
        body=StyleReplayBody(datasets={"M5":"dataset"},events=[{"tick_msc":1000}],specification={},costs={},
            calendar={},initial_equity=100,risk_mode="MONEY",risk_value=1,hard_risk_pct=1)
        with tempfile.TemporaryDirectory() as d,patch.object(demo_state,"ROOT",Path(d)), \
             patch("app.bot_api.local"),patch.object(db,"load_dataset",return_value=row), \
             patch("app.style_replay.replay_styles",return_value=[{"method":"smc","style":"SCALPING"}]):
            result=replay_styles_api(body,None)
            uid=result[0]["replay_id"]
            self.assertEqual(style_replay_history()[0]["id"],uid)
            report=style_replay_report(uid)
            self.assertEqual(report["request"]["datasets"],{"M5":"dataset"})
            self.assertEqual(report["results"][0]["method"],"smc")

    def test_replay_rejects_out_of_order_receipts_and_skips_stale_quotes(self):
        args=dict(symbol="X",datasets={},spec={"tick_size":1,"point":1,"stops_level":0,"freeze_level":0,
                  "volume_min":1,"volume_step":1,"volume_max":2,"money_per_price_unit_per_lot":1,"margin_per_lot":1},
                  costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0},
                  calendar_data=None,equity=100,risk_mode="MONEY",risk_value=1,hard_risk_pct=1)
        with self.assertRaises(ValueError):replay_styles(**args,events=[
            {"tick_msc":1000,"received_at_msc":3000,"bid":1,"ask":2},
            {"tick_msc":2000,"received_at_msc":2500,"bid":1,"ask":2}])
        rows=replay_styles(**args,events=[{"tick_msc":1000,"received_at_msc":12000,"bid":1,"ask":2}])
        self.assertTrue(all(r["skip_reasons"].get("STALE_QUOTE")==1 for r in rows))

    def test_replay_delay_rechecks_candidate_on_a_later_quote(self):
        cal={**calendar_row(),"account_key":"research"}
        zone=NS(id="z",direction="BUY")
        rt=NS(status="TRIGGERED",triggered_at_msc=19000,closed_signal_id=None)
        engine=NS(events=[{"zone_id":"z","phase":"TRIGGERED","id":"reaction"}])
        candidate=NS(setup_id="setup",id="candidate")
        frames={tf:{"state":"READY"} for tf in ("H1","M30","M15","H4","D1","W1")}
        spec={"tick_size":1,"point":1,"stops_level":0,"freeze_level":0,"volume_min":1,"volume_step":1,
              "volume_max":2,"money_per_price_unit_per_lot":1,"margin_per_lot":1}
        costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0}
        events=[{"tick_msc":t,"received_at_msc":t,"bid":99,"ask":100} for t in (20000,20500,21000)]
        with patch("app.style_replay.pack_frames",return_value=frames), \
             patch("app.style_replay.SetupRegistry") as registry, \
             patch("app.style_replay.scan",return_value=[]), \
             patch("app.style_replay.select",return_value=candidate), \
             patch("app.style_replay.select_choice",side_effect=lambda choices,votes:choices[0] if choices else None), \
             patch("app.style_replay.build_plan",side_effect=ValueError("TEST_NO_PLAN")) as plan:
            registry.return_value.update.return_value=({},[1],{},[("M15",engine,rt)])
            rt.zone=zone
            rows=replay_styles(symbol="X",datasets={},events=events,spec=spec,costs=costs,calendar_data=cal,
                equity=100,risk_mode="MONEY",risk_value=1,hard_risk_pct=1,execution_delay_msc=1000)
        self.assertEqual(plan.call_count,12)
        self.assertTrue(all(call.kwargs["now"]==21000 for call in plan.call_args_list))
        self.assertTrue(all(r["skip_reasons"]["EXECUTION_DELAY"]==2 for r in rows))

    def test_replay_has_twelve_isolated_books_and_no_fake_fills(self):
        r=replay_styles(symbol="X",datasets={},events=[{"tick_msc":5000,"received_at_msc":5000,"bid":99,"ask":100}],
            spec={"tick_size":1,"point":1,"stops_level":0,"freeze_level":0,"volume_min":1,"volume_step":1,
                  "volume_max":2,"money_per_price_unit_per_lot":1,"margin_per_lot":1},
            costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0},
            calendar_data=None,equity=100,risk_mode="MONEY",risk_value=1,hard_risk_pct=1)
        self.assertEqual(len(r),12)
        self.assertTrue(all(x["metrics"]["count"]==0 for x in r))
        compared=replay_styles(symbol="X",datasets={},events=[{"tick_msc":5000,"received_at_msc":5000,"bid":99,"ask":100}],
            spec={"tick_size":1,"point":1,"stops_level":0,"freeze_level":0,"volume_min":1,"volume_step":1,
                  "volume_max":2,"money_per_price_unit_per_lot":1,"margin_per_lot":1},
            costs={"verified":True,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0,"slippage_ticks":0},
            calendar_data=None,equity=100,risk_mode="MONEY",risk_value=1,hard_risk_pct=1,compare_entry_variants=True)
        self.assertEqual(len(compared),36)
        self.assertEqual(len({(x["method"],x["style"],x["entry_variant"]) for x in compared}),36)

    def test_management_variants_keep_unknown_open(self):
        pos={"id":"p","direction":1,"entry":100,"sl":95,"tp":115,"volume":1,"opened":1000,
             "deadline":10000,"cutoff":None,"invalidation":94,"management_tfs":["M1"]}
        info=NS(trade_tick_size=1,point=1,trade_stops_level=0,trade_freeze_level=0,volume_min=1,volume_step=1)
        costs={"slippage_ticks":0,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0}
        r=replay_management(pos,[(1000,1000,101,102)],lambda t:{},None,info,costs,1)
        self.assertEqual(set(r),set(VARIANTS))
        self.assertTrue(all(x["net_pnl"] is None for x in r.values()))

    def test_fixed_and_timed_management_are_distinct_and_ignore_stale_quotes(self):
        cal=parse_calendar(calendar_row(),"a","X",20000)
        pos={"id":"p","direction":1,"entry":100,"sl":95,"tp":115,"volume":1,"opened":20000,
             "deadline":30000,"cutoff":None,"invalidation":94,"management_tfs":["M1"]}
        info=NS(trade_tick_size=1,point=1,trade_stops_level=0,trade_freeze_level=0,volume_min=1,volume_step=1)
        costs={"slippage_ticks":0,"commission_per_lot":0,"fee_per_lot":0,"swap_reserve_per_lot":0}
        result=replay_management(pos,[(30000,30000,101,102)],lambda t:{},cal,info,costs,1)
        self.assertIsNone(result["FIXED"]["net_pnl"])
        self.assertEqual(result["TIME_SESSION"]["exit_reason"],"MAX_HOLD_REACHED")
        stale=replay_management(pos,[(30000,50000,90,91)],lambda t:{},cal,info,costs,1)
        self.assertTrue(all(r["net_pnl"] is None for r in stale.values()))

if __name__=="__main__":unittest.main()
