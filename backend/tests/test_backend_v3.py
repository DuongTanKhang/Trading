import csv,tempfile,unittest,time
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch
from app.data import Candle,synthetic,parse_csv
from app.advanced import confirmed_pivot,impulse,correction,Pivot
from app.bracket import BracketConfig,run_bracket
from app.demo_ledger import IntentLedger
from app import demo_state
from app.demo_worker import guard,reconcile,require_demo,attempt_open

class TestPatterns(unittest.TestCase):
    def test_pivot_delay(self):
        a=synthetic(80)
        a[25]=replace(a[25],high=2.)
        earlier=confirmed_pivot(a,26,2)
        self.assertTrue(earlier is None or earlier.index!=25)
        p=confirmed_pivot(a,27,2)
        self.assertIsNotNone(p)
        self.assertEqual((p.index,p.known),(25,27))
    def test_impulse_rules_bull_bear(self):
        v=[10,12,11,16,13,18]
        q=[Pivot((-1)**(i+1),x,i,i+2) for i,x in enumerate(v)]
        self.assertEqual(impulse(q),1)
        self.assertEqual(impulse([Pivot(-p.kind,30-p.price,p.index,p.known) for p in q]),-1)
        self.assertEqual(impulse(q[:4]+[replace(q[4],price=11.9),q[5]]),0)
        self.assertEqual(correction(q,[Pivot(-1,16,6,8),Pivot(1,17.2,7,9),Pivot(-1,15,8,10)],1),"Zigzag candidate")
    def test_mt5_tick_volume_points(self):
        a=synthetic(80)
        data="<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<SPREAD>\n"
        data+="\n".join(f"{b.time[:10]}\t{b.time[11:19]}\t{b.open}\t{b.high}\t{b.low}\t{b.close}\t123\t20" for b in a)
        b=parse_csv(data,point=.00001)
        self.assertEqual(b[0].volume,123);self.assertAlmostEqual(b[0].spread_bps,20*.00001/b[0].close*10000)
        self.assertIsNone(parse_csv(data)[0].spread_bps)

class TestBracket(unittest.TestCase):
    def fixture(self):
        b=[replace(x,open=1.,high=1.0001,low=.9999,close=1.,spread_bps=0) for x in synthetic(80)]
        d=[0]*len(b);d[40]=1
        cfg=BracketConfig(dataset_id="x",segment="full",units=1000,point=.0001,stop_points=10,take_points=20,max_loss_pct=1,spread_bps=0,slippage_bps=0,commission_per_side=0,params={"period":12,"confirm":2,"hold":5})
        return b,d,cfg
    def run_case(self,b,d,c):
        return run_bracket(b,c,"synthetic","EURUSD","USD",override_states=d)
    def test_next_bar_and_both_touched(self):
        a,d,c=self.fixture();a[41]=replace(a[41],high=1.003,low=.998)
        r=self.run_case(a,d,c);t=r["trades"][0]
        self.assertEqual(t["entry_time"],a[41].time)
        self.assertEqual(t["signal_time"],a[40].time)
        self.assertEqual(t["reason"],"STOP_BOTH_TOUCHED")
        self.assertAlmostEqual(r["metrics"]["net_pnl"],-1)
    def test_gap_stop(self):
        a,d,c=self.fixture();a[42]=replace(a[42],open=.997,high=.998,low=.996,close=.997)
        r=self.run_case(a,d,c)
        self.assertEqual(r["trades"][0]["reason"],"STOP_GAP")
        self.assertAlmostEqual(r["metrics"]["net_pnl"],-3)
    def test_short_take(self):
        a,d,c=self.fixture();d[40]=-1;a[42]=replace(a[42],low=.996)
        r=self.run_case(a,d,c)
        self.assertEqual(r["trades"][0]["reason"],"TAKE")
        self.assertAlmostEqual(r["metrics"]["net_pnl"],2)
    def test_risk_cap_and_spread(self):
        a,d,c=self.fixture()
        c=c.model_copy(update={"max_loss_pct":.00001})
        r=self.run_case(a,d,c);self.assertEqual(r["metrics"]["trades"],0);self.assertEqual(r["metrics"]["skipped_reasons"]["STOP_RISK"],1)
        a[41]=replace(a[41],spread_bps=500)
        r=self.run_case(a,d,c);self.assertEqual(r["metrics"]["skipped_reasons"]["SPREAD"],1)
    def test_fees_reconcile(self):
        a,d,c=self.fixture();a[42]=replace(a[42],high=1.004)
        r=self.run_case(a,d,c.model_copy(update={"commission_per_side":.2}))
        self.assertAlmostEqual(sum(t["pnl"] for t in r["trades"]),r["metrics"]["net_pnl"],places=3)
        self.assertAlmostEqual(r["metrics"]["explicit_costs"],.4)
    def test_fold_no_stale_entry(self):
        a,d,c=self.fixture();d[39]=1;d[40]=1
        r=run_bracket(a,c,"synthetic","EURUSD","USD",override_states=d,bounds=(41,80))
        self.assertEqual(r["metrics"]["trades"],0)

class TestIntents(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_duplicate_and_ambiguous(self):
        l=IntentLedger(self.root/"db");key=l.account_key("demo",1)
        z=l.reserve("wyckoff",key,"bar","EURUSD",1,{"volume":.01})
        l.transition(z,"RESERVED","SENDING")
        with self.assertRaises(RuntimeError):l.reserve("wyckoff",key,"bar2","EURUSD",1,{"volume":.01})
        l.transition(z,"SENDING","UNKNOWN")
        with self.assertRaises(RuntimeError):l.reserve("wyckoff",key,"bar2","EURUSD",1,{"volume":.01})
        l.transition(z,"UNKNOWN","RECONCILED",{"deal":1})
        self.assertIsNone(l.reserve("wyckoff",key,"bar","EURUSD",-1,{}))
        self.assertIsNone(l.reserve("smc",key,"bar","EURUSD",1,{}))
        self.assertIsNotNone(l.reserve("smc",key,"bar2","EURUSD",1,{}))
        self.assertEqual(l.rows("wyckoff")[0]["status"],"RECONCILED")
    def test_restart_reserved_safe_cancel_and_reconcile_known(self):
        l=IntentLedger(self.root/"db");key=l.account_key("demo",1)
        cfg={"server":"demo","login":1,"magic":123,"symbol":"EURUSD"}
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,DEAL_ENTRY_IN=0,account_info=lambda:NS(trade_mode=0,login=1,server="demo"),history_deals_get=lambda *a:[])
        z=l.reserve("smc",key,"bar","EURUSD",1,{"volume":.01})
        self.assertFalse(reconcile(mt,"smc",cfg,l));self.assertEqual(l.rows("smc")[0]["status"],"CANCELLED")
        z=l.reserve("smc",key,"bar2","EURUSD",1,{"volume":.01});l.transition(z,"RESERVED","SENDING")
        self.assertTrue(reconcile(mt,"smc",cfg,l))
        mt.history_deals_get=lambda *a:[NS(comment="D"+z[:22],magic=123,symbol="EURUSD",entry=0,volume=.01,ticket=99,price=1.02,time=time.time())]
        self.assertFalse(reconcile(mt,"smc",cfg,l));self.assertEqual(l.rows("smc")[0]["status"],"RECONCILED")
    def test_guard_daily_loss(self):
        now=time.time();cfg={"max_tick_age_sec":5,"max_spread_points":20,"max_drawdown_pct":10,"min_free_margin":10,"max_daily_loss_pct":2}
        with self.assertRaises(RuntimeError):guard(None,cfg,NS(bid=1.,ask=1.0001,time_msc=now*1000),NS(point=.00001),NS(equity=970,margin_free=500,trade_allowed=True,trade_expert=True),{"day_start_equity":1000},now)

    def test_mock_demo_send_and_no_duplicate(self):
        # No MT5 import, all broker calls are fake.
        from app.demo_worker import attempt_open
        calls=[];now=time.time()
        cfg={"login":1,"server":"demo","symbol":"EURUSD","volume":.01,"max_tick_age_sec":10,"max_spread_points":30,"max_drawdown_pct":10,"min_free_margin":10,"stop_points":30,"take_points":50,"max_loss_pct":1,"magic":44,"fill_mode":"IOC"}
        acct=NS(trade_mode=0,login=1,server="demo",equity=10000.,margin_free=1000.,trade_allowed=True,trade_expert=True)
        tick=NS(bid=1.,ask=1.0001,time_msc=now*1000)
        info=NS(point=.00001,trade_tick_size=.00001,digits=5,volume_min=.01,volume_max=1.,volume_step=.01,trade_stops_level=1)
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,ORDER_TYPE_BUY=0,ORDER_TYPE_SELL=1,TRADE_ACTION_DEAL=1,ORDER_TIME_GTC=0,ORDER_FILLING_IOC=1,TRADE_RETCODE_DONE=10009,
              account_info=lambda:acct,positions_get=lambda:[],orders_get=lambda:[],order_calc_margin=lambda *a:10.,order_calc_profit=lambda *a:-1.,order_check=lambda req:NS(retcode=0),
              symbol_info_tick=lambda s:tick,order_send=lambda req:(calls.append(req) or NS(retcode=10009,deal=77,order=88,price=req["price"])))
        with patch.object(demo_state,"ROOT",self.root):
            demo_state.command("wyckoff",True)
            b=synthetic(80);ledger={}
            attempt_open(mt,"wyckoff",cfg,b,1,acct,tick,info,ledger)
            attempt_open(mt,"wyckoff",cfg,b,1,acct,tick,info,{})
            self.assertEqual(len(calls),1)
            self.assertEqual(IntentLedger().rows("wyckoff")[0]["status"],"FILLED")
            # Next bar result None -> UNKNOWN, subsequent bar cannot send.
            mt.order_send=lambda req:(calls.append(req) or None)
            with self.assertRaises(RuntimeError):attempt_open(mt,"wyckoff",cfg,synthetic(81),1,acct,tick,info,ledger)
            self.assertEqual(IntentLedger().rows("wyckoff")[0]["status"],"UNKNOWN")
            with self.assertRaises(RuntimeError):attempt_open(mt,"wyckoff",cfg,synthetic(82),1,acct,tick,info,{})
            self.assertEqual(len(calls),2)
            # Corrupt control must not be treated as active or silently replaced.
            demo_state.path("wyckoff","control").write_text("{bad")
            with self.assertRaises(RuntimeError):demo_state.read_strict("wyckoff","control")
