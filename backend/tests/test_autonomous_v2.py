import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock

from app import instrument_profile as ip
from app.auto_cost_model import estimate_cost, CostMonitor
from app.candidate_policy import select_choice
from app.research_evidence import EvidenceStore
from app.time_basis_verification import TimeVerifier, check_observed_time, entry_time_check
from app.real_research import virtual_account, research_limits
from app.bot_store import BotStore, DEFAULT, validate_config
from app.exit_planner import plan_exit
from app.auto_mtf import SetupRegistry, CONTEXT, SETUP
from app.position_sizing import risk_gate


def instrument():
    values={k:1 for k in ip.SPEC_FIELDS}
    values.update(name="X",description="Instrument",currency_base="X",currency_profit="USD",
        currency_margin="USD",digits=2,point=.01,trade_tick_size=.01,volume_min=.01,
        volume_max=1,volume_step=.01,volume_limit=0,trade_mode=4,trade_exemode=2,order_mode=49,
        filling_mode=2,swap_mode=0)
    return NS(**values)


class V2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.evidence=EvidenceStore(self.root/"evidence.sqlite")

    def tearDown(self):self.tmp.cleanup()

    def test_time_requires_independent_fresh_matching_samples(self):
        now=1800000000000
        self.evidence.put("clock","system","test",{"status":"VERIFIED","checked_at_msc":now,"offset_ms":10})
        verifier=TimeVerifier(self.evidence)
        args=dict(account_key="a",login=12,server="broker",terminal_path=str(self.root/"terminal64.exe"),
            data_path=str(self.root),build=123,symbol="X",timeframe="M1",forming_ms=now-10000,
            previous_ms=now-70000,interval=60,max_age_ms=10000)
        with patch("app.clock_reference.start_clock_probe"):
            for i in range(4):
                stamp=now+i*2000
                native=dict(login=12,server="broker",data_path=str(self.root),build=123,symbol="X",
                    sample_utc_ms=stamp,gmt_ms=stamp,trade_server_ms=stamp+7200000,
                    tick_ms=stamp,bars={"M1":now-10000})
                r=verifier.check(**args,now_ms=stamp,tick_ms=stamp,native=native)
                self.assertEqual(r["status"],"VERIFIED" if i==3 else "OBSERVED")
            wrong={**native,"login":99}
            r=verifier.check(**args,now_ms=stamp,tick_ms=stamp,native=wrong)
            self.assertEqual(r["reason"],"NATIVE_BINDING_MISMATCH")
            r=verifier.check(**args,now_ms=stamp,tick_ms=stamp,native=native)
            self.assertEqual(r["reason"],"COLLECTING_NATIVE_SAMPLES")

    def test_time_never_corrects_future_ticks_or_session_gaps(self):
        args=dict(now_ms=100000,tick_ms=100001,forming_open_ms=90000,previous_open_ms=30000,
                  interval_seconds=60,max_age_ms=10000,verified_binding=True)
        self.assertEqual(check_observed_time(**args).reason,"TICK_IN_FUTURE")
        self.assertEqual(check_observed_time(**{**args,"tick_ms":99999,"previous_open_ms":0}).status,
                         "SESSION_BOUNDARY_UNVERIFIED")
        verifier=TimeVerifier(self.evidence)
        verifier.request_native("","X")
        self.assertIsNone(verifier.native_request)

    def test_entry_time_is_independent_of_display_timeframe(self):
        verifier=Mock()
        verifier.check.return_value={"status":"VERIFIED"}
        rates=[dict(time=t,open=100,high=101,low=99,close=100,tick_volume=10,
                    real_volume=0,spread=1) for t in (60,120)]
        result=entry_time_check(verifier,"D1",{"status":"SESSION_BOUNDARY_UNVERIFIED"},lambda:rates,
                                symbol="X",now_ms=125000)
        self.assertEqual(result["status"],"VERIFIED")
        self.assertEqual(verifier.check.call_args.kwargs["timeframe"],"M1")
        self.assertEqual(verifier.check.call_args.kwargs["forming_ms"],120000)
        self.assertEqual(entry_time_check(verifier,"H1",{},lambda:[],symbol="X")["reason"],
                         "M1_TIME_EVIDENCE_UNAVAILABLE")

    def test_real_research_still_checks_quote_limits(self):
        from app.position_sizing import RiskPurpose
        cfg={"max_tick_age_sec":10,"max_spread_points":5,"max_drawdown_pct":5,
             "max_daily_loss_pct":2,"min_free_margin":0}
        tick=NS(bid=100,ask=100.02,time_msc=100000)
        account=NS(equity=20,margin_free=20)
        ledger={"peak":20,"day_start_equity":20,"virtual":True}
        purpose=RiskPurpose.SHADOW_SIMULATION
        self.assertIsNone(risk_gate(cfg,tick,NS(point=.01,trade_tick_size=.01),account,ledger,100,purpose=purpose))
        self.assertEqual(risk_gate(cfg,tick,NS(point=.001,trade_tick_size=.01),account,ledger,100,purpose=purpose),"SPREAD_LIMIT")
        self.assertEqual(risk_gate(cfg,tick,NS(point=.01,trade_tick_size=.01),account,ledger,111,purpose=purpose),"STALE_TICK")

    def test_legacy_control_cannot_start_execution(self):
        from fastapi.testclient import TestClient
        from app.main import app
        with patch("app.main.demo_control_enabled",return_value=True):
            response=TestClient(app).post("/api/demo/smc/control",json={"enabled":True},
                headers={"Origin":"http://localhost:3100","X-Studio-Control":"local-demo"})
        self.assertEqual(response.status_code,409)

    def test_binding_requires_cost_policy_and_exact_specification(self):
        info=instrument()
        cost={"status":"VERIFIED","id":"cost1","model":{"verified":True}}
        base=research_limits("X")
        p=ip.discover("account","X","broker",info,"USD",base,cost,self.evidence)
        self.assertEqual(p["status"],"RISK_POLICY_REQUIRED")
        ip.approve_policy(p,p["fingerprint"],self.evidence)
        p=ip.discover("account","X","broker",info,"USD",base,cost,self.evidence)
        self.assertEqual(p["status"],"BINDING_VERIFIED")
        self.assertIsNotNone(ip.resolved_risk(base,p))
        changed=instrument();changed.trade_contract_size=2
        p2=ip.discover("account","X","broker",changed,"USD",base,cost,self.evidence)
        self.assertEqual(p2["status"],"INVALIDATED_BINDING")
        self.assertIsNone(p2["binding"])
        p3=ip.discover("other","X","broker",info,"USD",base,cost,self.evidence)
        self.assertIsNone(p3["binding"])
        self.assertEqual(ip.discover("account","X","broker",info,"USD",base,None,self.evidence)["status"],
                         "COST_MODEL_REQUIRED")
        del info.trade_tick_value
        self.assertIn("trade_tick_value",ip.instrument_metadata(info,"USD","broker","X")["missing"])

    def test_costs_require_complete_round_trips_or_reviewed_schedule(self):
        spec={"trade_tick_size":".01","swap_mode":0}
        args=dict(scope=("account","smc","X"),fingerprint="fp",currency="USD",spec=spec,
                  deals=[],fills=[],since_msc=0,now_msc=100000)
        self.assertEqual(estimate_cost(**args)["status"],"INSUFFICIENT_HISTORY")
        deals=[]
        for i in range(3):
            for entry in (0,1):
                deals.append(dict(symbol="X",type=0,entry=entry,position_id=i+1,volume=.1,
                    time_msc=1000+i*100+entry*50,commission=-.1,fee=-.01,swap=0))
        fills=[dict(time_msc=1000+i,requested_price=100,fill_price=100.01) for i in range(3)]
        result=estimate_cost(**{**args,"deals":deals,"fills":fills})
        self.assertEqual(result["status"],"VERIFIED")
        self.assertEqual(float(result["model"]["commission_per_lot"]),2.5)
        for d in deals:d["fee"]=0
        self.assertEqual(estimate_cost(**{**args,"deals":deals,"fills":fills})["reason"],
                         "ZERO_COST_REQUIRES_BROKER_SCHEDULE")
        schedule=dict(fingerprint="fp",currency="USD",source_ref="https://broker.example/fees",
            approved=True,valid_until_msc=200000,commission_per_lot=2,fee_per_lot=0,
            swap_reserve_per_lot=1,slippage_ticks=3)
        self.assertEqual(estimate_cost(**args,schedule=schedule)["status"],"VERIFIED")
        self.assertNotEqual(estimate_cost(**args,schedule={**schedule,"fingerprint":"other"})["status"],"VERIFIED")

    def test_spread_uses_distinct_observed_ticks(self):
        monitor=ip.ProfileMonitor()
        tick=NS(time_msc=1000,bid=100,ask=100.02)
        monitor.observe_spread("x",tick,.01,1000)
        self.assertEqual(monitor.observe_spread("x",tick,.01,1000)["count"],1)
        tick=NS(time_msc=2000,bid=100,ask=100.04)
        self.assertEqual(monitor.observe_spread("x",tick,.01,2000)["p95_points"],4)
        self.assertIsNone(monitor.observe_spread("x",tick,.01,1000000))

    def test_virtual_equity_is_separate_and_restart_preserves_peak(self):
        store=BotStore(self.root/"real.sqlite");key=("account","smc","X")
        book=NS(virtual_ledger="v",open={})
        account=NS(equity=9999,margin_free=8000,currency="USD")
        store.append(*key,"closed","one",{"virtual_ledger":"v","data_quality":"COMPLETE",
            "net_pnl":"2","closed_at":1000})
        store.append(*key,"closed","other",{"virtual_ledger":"other","data_quality":"COMPLETE",
            "net_pnl":"900","closed_at":1000})
        virtual,ledger=virtual_account(store,key,20,account,book,1,2,lambda *a:None,2000)
        self.assertEqual(virtual.equity,22)
        self.assertEqual(account.equity,9999)
        store.append(*key,"closed","two",{"virtual_ledger":"v","data_quality":"COMPLETE",
            "net_pnl":"-1","closed_at":3000})
        book=NS(virtual_ledger="v",open={})
        virtual,ledger=virtual_account(store,key,20,account,book,1,2,lambda *a:None,4000)
        self.assertEqual((virtual.equity,ledger["peak"]),(21,22))
        with self.assertRaises(ValueError):validate_config({**DEFAULT,"virtual_equity":20})

    def test_selection_and_structural_target_are_causal(self):
        c=NS(direction="BUY",entry_bar_msc=100,entry_timeframe="M1",id="a",
             conditions=[{"passed":True}],reference_price=100)
        zone=NS(strategy="wyckoff",context={"range_high":110,"range_low":90},
                id="zone",available_from_msc=100)
        item=(c,zone,{},[],{"setup_timeframe":"H1"},NS(status="CONFIRMED"))
        self.assertIs(select_choice([item],[1,0]),item)
        self.assertIsNone(select_choice([item],[1,-1]))
        target,_=plan_exit(c,zone,{},99)
        self.assertIsNone(target)
        target,_=plan_exit(c,zone,{},100)
        self.assertEqual((target.price,target.source),(110,"WYCKOFF_RANGE_BOUNDARY"))

    def test_each_setup_frame_has_its_own_cached_engine(self):
        engines=[]
        def make(scope,*args):
            engine=NS(scope=scope,zones={},refresh_zones=Mock(),observe=Mock(),
                      reconcile_closed_bar=Mock(),suspend=Mock())
            engines.append(engine)
            return engine
        frames={tf:{"state":"READY","opening":1000,"bars":(NS(candle=NS(),opened_at_msc=0),),"forming":{}}
                for tf in set(CONTEXT+SETUP)}
        args=dict(slot="smc",account="a",symbol="X",stream="s",epoch=1,revision=1,params={},
                  point=.01,frames=frames,context_tfs=CONTEXT,setup_tfs=SETUP,now=2000,
                  source=2000,price=100,basis="bid")
        with patch("app.auto_mtf.ReactionEngine",side_effect=make), \
             patch("app.auto_mtf.analyze_with_insight",return_value=NS(states=[1],events=[])) as analyze:
            reg=SetupRegistry(None)
            reg.update(**args);reg.update(**args)
            self.assertEqual({e.scope.timeframe for e in engines},set(SETUP))
            self.assertTrue(all(e.refresh_zones.call_count==1 and e.observe.call_count==2 for e in engines))
            self.assertEqual(analyze.call_count,len(set(CONTEXT+SETUP)))
