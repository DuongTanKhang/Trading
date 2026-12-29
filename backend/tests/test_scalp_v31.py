import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from app.bot_store import BotStore, DEFAULT, validate_config
from app.trading_styles import style_config
from app.scalp_policy import SCALP_POLICIES, context_allows
from app.scalp_confirmation import confirm_scalp_entry
from app.scalp_replan import may_replan, drift_limit
from app.strategy_zones import SignalZone
from app.mtf_market import KnownBar
from app.data import Candle
from app.entry_engine import scan
from app.demo_ledger import IntentLedger
from app.daily_target import daily_target, evaluate, demo_evidence, broker_day_equity
from app.session_calendar import BrokerCalendar, Session
from app.style_research import binding
from app.strategy_versions import demo_eligible
from app.execution_diagnostics import execution_diagnostics


def config(variant="TREND_SCALP", confirmation="LOWER_TF_CONFIRMATION"):
    return {**DEFAULT, **style_config("SCALPING"), "risk_value":"1",
            "scalp_variant":variant, "scalp_policy_version":SCALP_POLICIES[variant].version,
            "scalp_confirmation":confirmation}


def zone():
    return SignalZone("zone","smc","FVG","SELL",99,102,"2026-01-01T00:00:00Z",
        1000000,("fvg",),"setup",3,110,100,"strategy","reaction",{},
        {"median_range":2,"provisional":False})


def bars(tf, interval, direction=-1):
    out=[]
    for i in range(8):
        opened=1440000-(8-i)*interval
        low=[99,98,95,98,99,98,99,99][i]
        high=[101,102,103,104,105,103,102,101][i]
        c=Candle(str(i),100,high,low,100,20)
        if i==7:
            c=Candle(str(i),100,101,93,94,30) if direction==-1 else Candle(str(i),100,107,99,106,30)
        out.append(KnownBar(tf,opened,opened+interval,opened+interval,c))
    return tuple(out)


class ScalpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.store=BotStore(self.root/"bots.sqlite")

    def tearDown(self):self.tmp.cleanup()

    def test_policy_opt_in_and_approval_is_scoped(self):
        c=validate_config(config())
        self.assertIsNone(validate_config({**DEFAULT,**style_config("SCALPING")})["scalp_variant"])
        with self.assertRaises(ValueError):validate_config({**c,"active_style":"SWING"})
        self.assertNotEqual(binding("a","smc","X",c),binding("a","smc","X",config("RANGE_REVERSAL_SCALP")))
        c.update(mode="DEMO_AUTO",demo_direct=True)
        self.assertFalse(demo_eligible(self.store,"a","smc","X",c))
        b=binding("a","smc","X",c)
        self.store.append("a","smc","X","style-approval","style-approval:"+b,{"binding":b})
        self.assertTrue(demo_eligible(self.store,"a","smc","X",c))
        self.assertFalse(demo_eligible(self.store,"a","smc","X",{**c,"scalp_confirmation":"SETUP_CLOSE_REQUIRED"}))

    def confirmation(self, **kw):
        args=dict(scope="account",slot="smc",variant="TREND_SCALP",
            policy=SCALP_POLICIES["TREND_SCALP"].version,confirmation="LOWER_TF_CONFIRMATION",
            zone=zone(),reaction={"id":"reaction","status":"TRIGGERED","triggered_at_msc":1350000},
            frames={"M3":{"state":"READY","bars":bars("M3",180000)}},entry_tf="M3",
            setup_tf="M5",now=1440000,direction="SELL",context_valid=True,fresh=True)
        return confirm_scalp_entry(**{**args,**kw})

    def test_lower_confirmation_keeps_setup_signal_separate(self):
        r=self.confirmation()
        self.assertEqual(r.state,"ANALYSIS_READY")
        self.assertTrue(r.id)
        self.assertEqual(r.bar_times[-1],1440000)
        self.assertEqual(self.confirmation(confirmation="SETUP_CLOSE_REQUIRED").reason,"WAIT_SETUP_CLOSE")
        self.assertNotEqual(r.id,self.confirmation(scope="other").id)

    def test_future_gap_expiry_and_invalidated(self):
        self.assertEqual(self.confirmation(fresh=False).state,"WAIT")
        self.assertEqual(self.confirmation(reaction={"status":"INVALIDATED"}).reason,"WAIT_SETUP_REACTION")
        self.assertEqual(self.confirmation(now=1620000).reason,"ENTRY_EXPIRED_OR_GAP")
        bs=list(bars("M3",180000))
        bs[-2]=replace(bs[-2],opened_at_msc=bs[-2].opened_at_msc-1000)
        self.assertEqual(self.confirmation(frames={"M3":{"state":"READY","bars":bs}}).reason,"ENTRY_EXPIRED_OR_GAP")
        bs=list(bars("M3",180000));bs[-1]=replace(bs[-1],available_at_msc=1500000)
        self.assertNotEqual(self.confirmation(frames={"M3":{"state":"READY","bars":bs}}).state,"ANALYSIS_READY")

    def test_buy_sell_and_context(self):
        r=self.confirmation(direction="BUY",frames={"M3":{"state":"READY","bars":bars("M3",180000,1)}})
        self.assertEqual(r.state,"ANALYSIS_READY")
        self.assertFalse(context_allows("TREND_SCALP",-1,{"M15":{"state":"READY","direction":1}},zone()))
        self.assertTrue(context_allows("TREND_SCALP",-1,{"M15":{"state":"READY","direction":-1},
            "H1":{"direction":1}},zone()))
        self.assertEqual(self.confirmation(slot="elliott").reason,"METHOD_EVIDENCE_PENDING")
        self.assertEqual(self.confirmation(slot="hybrid").state,"WAIT")

    def test_wyckoff_range_reversal_needs_sweep_and_tick_activity(self):
        shift=3560000
        entry=[replace(b,opened_at_msc=b.opened_at_msc+shift,closed_at_msc=b.closed_at_msc+shift,
                       available_at_msc=b.available_at_msc+shift) for b in bars("M3",180000)]
        entry[-1]=replace(entry[-1],candle=Candle("last",105,111,93,94,30))
        setup=tuple(KnownBar("M5",1200000+i*300000,1500000+i*300000,1500000+i*300000,
                    Candle(str(i),100,110,90,100,20)) for i in range(12))
        args=dict(slot="wyckoff",variant="RANGE_REVERSAL_SCALP",
            policy=SCALP_POLICIES["RANGE_REVERSAL_SCALP"].version,
            frames={"M3":{"state":"READY","bars":entry},"M5":{"state":"READY","bars":setup}},
            now=5000000,reaction={"id":"r","status":"TRIGGERED","triggered_at_msc":4910000})
        self.assertEqual(self.confirmation(**args).state,"ANALYSIS_READY")
        entry[-1]=replace(entry[-1],candle=Candle("last",105,109,93,94,30))
        self.assertEqual(self.confirmation(**args).state,"WAIT")

    def test_hybrid_requires_two_agreeing_methods_without_opposition(self):
        z=replace(zone(),context={"median_range":2,"methods":["smc","wyckoff"]})
        frames={"M3":{"state":"READY","bars":bars("M3",180000)},
                "M5":{"state":"READY","bars":bars("M5",300000)}}
        with patch("app.style_rules.method_votes",return_value={"smc":-1,"wyckoff":-1,"elliott":0}):
            self.assertEqual(self.confirmation(slot="hybrid",zone=z,frames=frames).state,"ANALYSIS_READY")
        with patch("app.style_rules.method_votes",return_value={"smc":-1,"wyckoff":-1,"elliott":1}):
            self.assertEqual(self.confirmation(slot="hybrid",zone=z,frames=frames).state,"WAIT")

    def test_scan_produces_lineage_without_setup_close(self):
        c=config();c.update(_style="SCALPING",_style_version="scalp-lab-1.0",_scope="a",
            _params={},_scalp_context_evidence={"M15":{"state":"READY","direction":-1}},
            _feed_verified=True,context_timeframes=["M15"],setup_timeframe="M5",entry_timeframes=["M3"])
        rows=scan(slot="smc",symbol="X",zone=zone(),reaction={"id":"r","status":"TRIGGERED",
            "triggered_at_msc":1350000},frames={"M3":{"state":"READY","bars":bars("M3",180000)}},
            config=c,now=1440000,bid=95,ask=96)
        candidate=rows[0]["candidate"]
        self.assertIsNotNone(candidate)
        self.assertIsNone(candidate.closed_signal_id)
        self.assertEqual(candidate.entry_evidence["candidate_id"],candidate.id)
        self.assertEqual(rows[0]["state"],"ANALYSIS_READY")

    def test_replan_bounds(self):
        a=dict(now_msc=100,expires_at_msc=200,zone_active=True,confirmation_valid=True,
            quote_fresh=True,original_entry=100,current_entry=100.01,allowed_drift=.02,send_ever_entered=False)
        self.assertTrue(may_replan(**a).allowed)
        for change,reason in [({"current_entry":101},"MISSED_ENTRY"),({"send_ever_entered":True},"RECONCILIATION_REQUIRED"),
            ({"now_msc":200},"ENTRY_EXPIRED"),({"quote_fresh":False},"STALE_TICK"),
            ({"revision":3},"REPLAN_LIMIT"),({"current_entry":"NaN"},"INVALID_QUOTE")]:
            self.assertEqual(may_replan(**{**a,**change}).reason,reason)
        self.assertEqual(str(drift_limit(.01,2)),"0.02")

    def test_preflight_retry_keeps_one_logical_intent(self):
        ledger=IntentLedger(self.root/"intent.sqlite")
        link={"setup_id":"s","candidate_id":"c","scalp_variant":"TREND_SCALP"}
        uid=ledger.reserve("smc","a","bar","X",-1,{"volume":1},link)
        ledger.transition(uid,"RESERVED","CANCELLED",{"reason":"QUOTE_CHANGED_BEFORE_SEND"})
        self.assertEqual(uid,ledger.reserve("smc","a","bar","X",-1,{"volume":2},{**link,"revision_no":1}))
        ledger.transition(uid,"RESERVED","SENDING")
        ledger.transition(uid,"SENDING","UNKNOWN")
        with self.assertRaises(RuntimeError):ledger.reserve("smc","a","bar","X",-1,{},link)
        with ledger.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM intent_preflights").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM intents").fetchone()[0],1)

    def test_check_rejection_never_retries(self):
        ledger=IntentLedger(self.root/"intent.sqlite")
        link={"setup_id":"s","candidate_id":"c","scalp_variant":"TREND_SCALP"}
        uid=ledger.reserve("smc","a","bar","X",1,{},link)
        ledger.transition(uid,"RESERVED","CHECK_REJECTED",{"retcode":10019})
        self.assertIsNone(ledger.reserve("smc","a","bar","X",1,{},link))

    def test_mock_worker_quote_change_before_send_can_revalidate(self):
        from test_autonomous_bot import BotTests
        from app import demo_state, demo_worker
        from app.position_sizing import broker_size
        mt,cfg,plan,size,account,tick,info,ledger=BotTests.execution_fixture(self)
        plan=replace(plan,scalp_variant="TREND_SCALP",entry_bar_msc=plan.created_at_msc)
        moved=NS(bid=100.02,ask=100.03,time_msc=tick.time_msc)
        from unittest.mock import Mock
        mt.symbol_info_tick=Mock(side_effect=[tick,tick,moved])
        with patch.object(demo_state,"ROOT",self.root):
            demo_state.command("smc",True)
            args=(mt,"smc",cfg,[NS(time="bar")],1,account,tick,info,ledger)
            self.assertEqual(demo_worker.attempt_open(*args,plan=plan,size=size,valid=lambda:True),
                             "PREFLIGHT_QUOTE_CHANGED")
            mt.order_send.assert_not_called()
            self.assertNotIn("last_bar",ledger)
            mt.symbol_info_tick=Mock(return_value=moved)
            revised=replace(plan,id="revision",expected_entry=moved.ask,revision_of=plan.id,revision_no=1)
            sized=broker_size(mt,revised,cfg,info,account,ledger)
            self.assertEqual(demo_worker.attempt_open(*args,plan=revised,size=sized,valid=lambda:True),"FILLED")
            mt.order_send.assert_called_once()
            self.assertEqual(len(IntentLedger(self.root/"intents.sqlite").rows("smc")),1)

    def test_daily_target_persists_and_separates_scopes(self):
        cal=BrokerCalendar("test",1,1,600000,(Session("day1",100000,500000),),{})
        c={**config(),"daily_target_mode":"MONEY","daily_target_value":"10"}
        key=("a","smc","X")
        r=evaluate(self.store,key,c,cal,200000,"DEMO",{"complete":True,"net":"12","count":2})
        self.assertTrue(r["block_new_entries"])
        r=evaluate(BotStore(self.root/"bots.sqlite"),key,{**c,"daily_target_mode":"OFF"},cal,210000,"DEMO",
                   {"complete":True,"net":"8","count":2})
        self.assertEqual(r["state"],"TARGET_REACHED")
        shadow_cfg={**c,"_shadow_ledger":"ledger-A"}
        self.assertFalse(evaluate(self.store,key,shadow_cfg,cal,210000,"SHADOW",
                                  {"complete":True,"net":"0"})["block_new_entries"])
        self.assertFalse(evaluate(self.store,key,{**c,"active_style":"SWING"},cal,210000,"DEMO",
                                  {"complete":True,"net":"0"})["block_new_entries"])

    def test_percent_requires_boundary_and_complete_costs(self):
        self.assertEqual(daily_target(mode="EQUITY_PERCENT",value=2,opening_equity=None,realized_net=3,
            evidence_complete=True,already_latched=False).state,"TARGET_UNVERIFIED")
        self.assertTrue(daily_target(mode="MONEY",value=10,opening_equity=None,realized_net=0,
            evidence_complete=False,already_latched=False).block_new_entries)
        cal=BrokerCalendar("test",1,1,600000,(Session("day1",100000,500000),),{})
        c={**config(),"daily_target_mode":"EQUITY_PERCENT","daily_target_value":"2"}
        key=("a","smc","X");e={"complete":True,"net":"-1","count":1}
        self.assertEqual(evaluate(self.store,key,c,cal,120000,"DEMO",e,100)["state"],"TARGET_UNVERIFIED")
        self.assertEqual(evaluate(self.store,key,c,cal,100000,"DEMO",e,100)["target"],"2")
        self.assertEqual(evaluate(self.store,key,c,cal,130000,"DEMO",e,200)["target"],"2")
        self.assertEqual(broker_day_equity(self.store,key,cal,130000,200),"100")
        self.assertEqual(evaluate(self.store,key,{**c,"active_style":"SWING","scalp_variant":None},
                                  cal,130000,"DEMO",e,200)["target"],"2")

    def test_broker_day_loss_guard_cannot_relax_utc_guard(self):
        from app.position_sizing import risk_gate,RiskPurpose
        cfg={"max_tick_age_sec":10,"max_spread_points":10,"max_drawdown_pct":10,
             "max_daily_loss_pct":2,"min_free_margin":0,"broker_day_start_equity":110}
        acct=NS(equity=105,margin_free=100,trade_allowed=True,trade_expert=True)
        tick=NS(bid=100,ask=100.01,time_msc=100000)
        self.assertEqual(risk_gate(cfg,tick,NS(point=.01),acct,{"peak":110,"day_start_equity":100,"virtual":True},100,
                                   purpose=RiskPurpose.SHADOW_SIMULATION),
                         "BROKER_DAY_LOSS_LIMIT")

    def test_demo_evidence_ignores_manual_and_floating(self):
        ledger=IntentLedger(self.root/"intent.sqlite")
        link={"setup_id":"s","candidate_id":"c","scalp_variant":"TREND_SCALP","trading_style":"SCALPING"}
        uid=ledger.reserve("smc","a","bar","X",1,{},link)
        ledger.transition(uid,"RESERVED","SENDING")
        ledger.transition(uid,"SENDING","FILLED",{"deal":1})
        comment="D"+uid[:22]
        base=dict(symbol="X",magic=7,position_id=10,volume=1,commission=-1,swap=0,fee=0,profit=0)
        deals=[{**base,"ticket":1,"entry":0,"comment":comment,"time_msc":202000},
               {**base,"ticket":2,"entry":1,"profit":15,"time_msc":302000},
               {**base,"ticket":3,"entry":0,"magic":0,"position_id":20,"profit":100,"time_msc":302000}]
        cal=BrokerCalendar("test",1,1,600000,(Session("day1",100000,500000),),{})
        args=dict(key=("a","smc","X"),cfg={**config(),"magic":7},calendar=cal,now=350000,
                  deals=deals,positions=[],offset=2000,history_fresh=True)
        self.assertEqual(demo_evidence(ledger,**args)["net"],"13")
        self.assertEqual(demo_evidence(ledger,**{**args,"positions":[{"identifier":10}]})["count"],0)
        bad=[{**d,"fee":None} if d["ticket"]==2 else d for d in deals]
        self.assertFalse(demo_evidence(ledger,**{**args,"deals":bad})["complete"])

    def test_diagnostics_do_not_claim_real_or_unknown_is_ready(self):
        d=execution_diagnostics(facts={},cfg={"mode":"DEMO_AUTO"},data={},armed=True,running=True,real=True)
        self.assertEqual(d["reason"],"DEMO_ACCOUNT_REQUIRED")
        self.assertTrue(any(c["passed"] is None for c in d["checks"]))


if __name__=="__main__":unittest.main()
