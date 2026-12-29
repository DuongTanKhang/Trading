import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from decimal import Decimal

from app.spread_policy import (make_spread_quote, check_spread, evaluate_spread,
                               approve_normalized, spread_proposal, SpreadError)
from app.instrument_profile import ProfileMonitor
from app.session_calendar import (parse_calendar, calendar_gate, calendar_status,
                                  install_reviewed_calendar)
from app.research_evidence import EvidenceStore
from app.bot_control_state import classify, Action, control_state
from app.daily_target import daily_target, broker_day_equity, evaluate
from app.bot_store import BotStore
from app.execution_diagnostics import execution_diagnostics
from app.demo_worker import guard
from app.position_sizing import risk_gate, account_risk_snapshot


def tick(bid=100,ask=100.02,stamp=100000):
    return NS(bid=bid,ask=ask,time_msc=stamp)


def spec(point=.01,size=.005):
    return NS(point=point,trade_tick_size=size,name="#BTCUSD.x")


def calendar_row():
    return {"account_key":"account","symbol":"#BTCUSD.x","verified":True,
        "source":"https://broker.example/dated-schedule","known_at_msc":1000,
        "coverage_start_msc":10000,"coverage_end_msc":200000,
        "sessions":[{"trading_day":"day-1","start_msc":10000,"end_msc":80000},
                    {"trading_day":"day-1","start_msc":90000,"end_msc":150000},
                    {"trading_day":"day-2","start_msc":160000,"end_msc":200000}]}


class BrokerAwareTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.evidence=EvidenceStore(self.root/"evidence.sqlite")
        self.store=BotStore(self.root/"bots.sqlite")
        self.policy=approve_normalized(self.evidence,"scope","fp","10")
        self.quote=make_spread_quote(tick(),spec(),100000,1000)
        self.obs={"scope":"scope","fingerprint":"fp","count":20,"p95_bps":"2",
            "source":"OBSERVED_BID_ASK","coverage_ms":5000,
            "session_start_msc":10000,"session_end_msc":200000,
            "observed_at_msc":100000,"last_tick_msc":99900}

    def tearDown(self):self.tmp.cleanup()

    def decision(self,quote=None,policy=None,obs=None):
        return check_spread(quote or self.quote,policy or self.policy,
                            self.obs if obs is None else obs,100000,"scope","fp",True)

    def test_units_and_exact_points(self):
        a=make_spread_quote(tick(49600,49990),spec(.01,.05),100000,1000)
        b=make_spread_quote(tick(49600,49990),spec(.001,.05),100000,1000)
        self.assertEqual(a.price,Decimal("390"))
        self.assertEqual(a.points,Decimal("39000"))
        self.assertEqual(b.points,Decimal("390000"))
        self.assertEqual(a.bps,b.bps)
        self.assertEqual(a.ticks,Decimal("7800"))

    def test_invalid_quotes_fail_closed(self):
        for q,s in [(tick(0,1),spec()),(tick(2,1),spec()),(tick(float("nan"),1),spec()),
                    (tick(1,float("inf")),spec()),(tick(stamp=100001),spec()),
                    (tick(stamp=98000),spec()),(tick(),spec(0)),(tick(),spec(size=0))]:
            with self.subTest(q=q,s=s),self.assertRaises(SpreadError):
                make_spread_quote(q,s,100000,1000)

    def test_legacy_cap_preserved(self):
        cfg={"max_tick_age_sec":5,"max_spread_points":1}
        self.assertEqual(evaluate_spread(cfg,tick(),spec(),100000).code,"SPREAD_LIMIT")
        cfg["max_spread_points"]=2
        self.assertTrue(evaluate_spread(cfg,tick(),spec(),100000).passed)

    def test_normalized_scope_cap_and_outlier(self):
        self.assertTrue(self.decision().passed)
        self.assertEqual(self.decision(policy={**self.policy,"fingerprint":"other"}).code,
                         "SPREAD_POLICY_SCOPE_CHANGED")
        self.assertEqual(self.decision(policy={**self.policy,"max_bps":"1"}).code,"SPREAD_LIMIT")
        self.assertEqual(self.decision(obs={**self.obs,"p95_bps":"1"}).code,"SPREAD_OUTLIER")
        self.assertEqual(self.decision(policy={**self.policy,"max_price":"0.01"}).code,"SPREAD_LIMIT")

    def test_distribution_requires_real_scoped_fresh_samples(self):
        for change in ({"count":19},{"scope":"other"},{"fingerprint":"other"},
                       {"last_tick_msc":60000},{"session_end_msc":100000},{"p95_bps":"NaN"}):
            with self.subTest(change=change):self.assertFalse(self.decision(obs={**self.obs,**change}).passed)

    def test_proposal_requires_verified_costs_and_scoped_history(self):
        profile={"scope":"scope","fingerprint":"fp","cost":{"status":"VERIFIED"}}
        self.assertEqual(spread_proposal(self.quote,self.obs,{**profile,"cost":{"status":"DEMO_ASSUMED"}},100000)["status"],
                         "COST_EVIDENCE_REQUIRED")
        self.assertEqual(spread_proposal(self.quote,{**self.obs,"scope":"other"},profile,100000)["status"],
                         "SPREAD_DISTRIBUTION_REQUIRED")
        proposal=spread_proposal(self.quote,{**self.obs,"p95_bps":"2.001"},profile,100000)
        self.assertEqual((proposal["status"],proposal["max_bps"]),("PENDING_APPROVAL","2.01"))

    def test_baseline_precedes_current_tick_and_deduplicates(self):
        monitor=ProfileMonitor(self.evidence)
        session=NS(start_msc=10000,end_msc=200000)
        read=lambda q:monitor.ingest_quote(("a","smc","X"),q,spec(),q.time_msc,
            profile={"scope":"scope","fingerprint":"fp"},stream="stream",epoch=1,generation=1,
            clock={"status":"VERIFIED","mapping_verified":True,"binding":"clock","time_offset_ms":0,
                   "observed_server_offset_ms":7200000},session=session,verified=True)[1]
        self.assertIsNone(read(tick(stamp=99000)))
        self.assertIsNone(read(tick(stamp=99000)))
        baseline=read(tick(100,110,100000))
        self.assertEqual(baseline["count"],1)
        self.assertEqual(Decimal(baseline["p95_bps"]),self.quote.bps)
        self.assertEqual(read(tick(100,110,100000))["count"],1)
        self.assertEqual(read(tick(stamp=101000))["count"],2)

    def test_preview_and_worker_share_spread_failure(self):
        from app.position_sizing import RiskPurpose
        cfg={"max_tick_age_sec":5,"max_spread_points":1,"max_drawdown_pct":5,
             "max_daily_loss_pct":2,"min_free_margin":0}
        account=NS(equity=100,margin_free=100,trade_allowed=True,trade_expert=True)
        ledger={"peak":100,"day_start_equity":100}
        self.assertEqual(risk_gate(cfg,tick(),spec(),account,{**ledger,"virtual":True},100,
                                   purpose=RiskPurpose.SHADOW_SIMULATION),"SPREAD_LIMIT")
        with self.assertRaisesRegex(RuntimeError,"SPREAD_LIMIT"):
            guard(None,cfg,tick(),spec(),account,ledger,100)
        account.trade_allowed=False
        with self.assertRaisesRegex(RuntimeError,"TRADING_DISABLED"):
            guard(None,cfg,tick(),spec(),account,ledger,100)

    def test_control_wait_does_not_authorize_entry(self):
        for code in ("SPREAD_LIMIT","SPREAD_OUTLIER","CALENDAR_UNVERIFIED","TARGET_REACHED","POSITION_OPEN"):
            self.assertEqual(classify(code),Action.WAIT)
        for code in ("FEED_UNVERIFIED","STALE_TICK","DRAWDOWN_LIMIT","RECONCILIATION_REQUIRED","unknown"):
            self.assertEqual(classify(code),Action.DISARM)
        self.assertEqual(control_state(True,True),"RUNNING_REQUESTED")
        d=execution_diagnostics(facts={"spread_ok":False},cfg={"mode":"DEMO_AUTO"},
                                data={},armed=True,running=True,real=False)
        self.assertFalse(d["entry_allowed"])
        self.assertIn("SPREAD_LIMIT",[c["code"] for c in d["active_blockers"]])
        self.assertEqual(next(c["group"] for c in d["active_blockers"] if c["code"]=="SPREAD_LIMIT"),"SPREAD")

    def test_account_loss_is_visible_before_a_plan(self):
        risk=account_risk_snapshot({"max_drawdown_pct":3,"max_daily_loss_pct":2,"min_free_margin":100},
                                  NS(equity=96.62,margin_free=96.62),{"peak":100,"day_start_equity":100})
        self.assertEqual(Decimal(risk["drawdown"]["observed"]),Decimal("3.38"))
        self.assertFalse(risk["drawdown"]["passed"])
        self.assertFalse(risk["daily_loss"]["passed"])
        self.assertFalse(risk["free_margin"]["passed"])
        d=execution_diagnostics(facts={"account_risk":risk},cfg={"mode":"DEMO_AUTO"},
                                data={},armed=False,running=False,real=False)
        self.assertTrue({"DRAWDOWN_LIMIT","DAILY_LOSS_LIMIT","FREE_MARGIN_LIMIT"} <=
                        {c["code"] for c in d["active_blockers"]})
        self.assertIsNone(account_risk_snapshot({},NS(equity=96.62),{}))

    def test_calendar_requires_reviewed_dated_scope(self):
        path=self.root/"calendars.json"
        row=calendar_row()
        self.assertEqual(calendar_status("account","#BTCUSD.x",100000,path,self.evidence)[1],"MISSING")
        install_reviewed_calendar(row,b"test broker document","account","#BTCUSD.x",100000,path,self.evidence)
        cal,status=calendar_status("account","#BTCUSD.x",100001,path,self.evidence)
        self.assertEqual(status,"VERIFIED_DATED")
        self.assertTrue(calendar_gate(cal,100001)[0])
        self.assertEqual(calendar_status("other","#BTCUSD.x",100001,path,self.evidence)[1],"SCOPE_MISMATCH")
        self.assertEqual(calendar_status("account","#BTCUSD.x",200000,path,self.evidence)[1],"EXPIRED")
        self.assertFalse(calendar_gate(None,100001)[0])

    def test_unapproved_and_weekly_calendar_rejected(self):
        import json
        path=self.root/"calendars.json"
        path.write_text(json.dumps([calendar_row()]))
        self.assertEqual(calendar_status("account","#BTCUSD.x",100000,path,self.evidence)[1],"INVALID_SOURCE")
        path.write_text(json.dumps([{**calendar_row(),"kind":"WEEKLY_TEMPLATE_ONLY"}]))
        self.assertEqual(calendar_status("account","#BTCUSD.x",100000,path,self.evidence)[1],"WEEKLY_TEMPLATE_ONLY")

    def test_calendar_view_exposes_verified_time_and_cutoff(self):
        from app.bot_api import get_calendar
        cal=parse_calendar(calendar_row(),"account","#BTCUSD.x",100000)
        with patch("app.bot_api.scope",return_value=(("account","smc","#BTCUSD.x"),{},False,self.store)), \
             patch("app.session_calendar.calendar_status",return_value=(cal,"VERIFIED_DATED")), \
             patch("app.bot_api.time.time",return_value=100), \
             patch("app.bot_api.market.read",return_value={}):
            view=get_calendar("smc")
        self.assertEqual(view["verified_at_msc"],1000)
        self.assertEqual(view["session"]["cutoff_msc"],150000)

    def test_calendar_template_ipc_round_trip(self):
        from app import demo_state,quad_market
        row={"kind":"WEEKLY_TEMPLATE_ONLY","symbol":"#BTCUSD.x","trade":[],"quote":[]}
        with patch.object(demo_state,"ROOT",self.root):
            quad_market.write("smc","calendar-template",row)
            self.assertEqual(quad_market.read("smc","calendar-template"),row)
            with self.assertRaises(ValueError):quad_market.path("smc","unknown-kind")

    def test_calendar_break_and_future_known(self):
        cal=parse_calendar(calendar_row(),"account","#BTCUSD.x",100000)
        self.assertEqual(calendar_gate(cal,85000)[1],"MARKET_SESSION_CLOSED")
        self.assertEqual(cal.cutoff(100000),150000)
        self.assertIsNone(parse_calendar({**calendar_row(),"known_at_msc":100001},
                                         "account","#BTCUSD.x",100000))

    def test_kpi_off_money_percent_and_latch(self):
        self.assertFalse(daily_target(mode="OFF",value=None,opening_equity=None,realized_net=None,
                         evidence_complete=False,already_latched=False).block_new_entries)
        self.assertEqual(daily_target(mode="MONEY",value=10,opening_equity=None,realized_net=11,
                         evidence_complete=True,already_latched=False).state,"TARGET_REACHED")
        self.assertEqual(daily_target(mode="EQUITY_PERCENT",value=2,opening_equity=None,realized_net=0,
                         evidence_complete=True,already_latched=False).reason,"OPENING_EQUITY_MISSING")
        cal=parse_calendar(calendar_row(),"account","#BTCUSD.x",100000)
        key=("account","smc","#BTCUSD.x")
        cfg={"active_style":"SCALPING","daily_target_mode":"MONEY","daily_target_value":10}
        self.assertEqual(evaluate(self.store,key,cfg,cal,100000,"DEMO",{"complete":True,"net":"11"})["state"],
                         "TARGET_REACHED")
        off={**cfg,"daily_target_mode":"OFF"}
        self.assertTrue(evaluate(self.store,key,off,cal,100001,"DEMO",{"complete":True,"net":"11"})["block_new_entries"])
        self.assertTrue(evaluate(self.store,key,off,None,100002,"DEMO",{})["block_new_entries"])
        self.assertFalse(evaluate(self.store,key,off,cal,170000,"DEMO",{"complete":True,"net":"0"})["block_new_entries"])

    def test_account_opening_equity_shared_by_slot_not_currency(self):
        cal=parse_calendar(calendar_row(),"account","#BTCUSD.x",100000)
        # No later tick may be used as the opening snapshot.
        self.assertIsNone(broker_day_equity(self.store,("account","smc","X"),cal,100000,100,"USD"))
        first=parse_calendar({**calendar_row(),"sessions":[
            {"trading_day":"day-1","start_msc":100000,"end_msc":150000}]},"account","#BTCUSD.x",100000)
        self.assertEqual(broker_day_equity(self.store,("account","smc","X"),first,100000,100,"USD"),"100")
        self.assertEqual(broker_day_equity(self.store,("account","wyckoff","Y"),first,110000,200,"USD"),"100")
        self.assertIsNone(broker_day_equity(self.store,("account","wyckoff","Y"),first,110000,200,"EUR"))


if __name__=="__main__":unittest.main()
