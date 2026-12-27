import unittest, time
from types import SimpleNamespace as NS
from app.advanced import IDS, analyze
from app.strategies import validate_params,signals
from app.data import synthetic
from app.demo_worker import require_demo,guard,verify_config

class TestAdvanced(unittest.TestCase):
    def test_causal_prefix(self):
        bars=synthetic(320)
        for s in IDS:
            p=validate_params(s,{})
            full,events=analyze(bars,s,p)
            for n in (75,150,225):
                short,se=analyze(bars[:n],s,p)
                self.assertEqual(short,full[:n],s)
                self.assertEqual(se,[e for e in events if e.time<=bars[n-1].time])
            self.assertEqual(len(full),len(bars))
            self.assertTrue(set(full)<= {-1,0,1})
    def test_hybrid_vote(self):
        a=synthetic(700)
        p=validate_params("hybrid",{})
        h=analyze(a,"hybrid",p)[0]
        votes=[analyze(a,s,p)[0] for s in IDS[:3]]
        for i,val in enumerate(h):
            if val:
                self.assertGreaterEqual(sum(v[i]==val for v in votes),2)
                self.assertFalse(any(v[i]==-val for v in votes))
    def test_bad_param(self):
        with self.assertRaises(ValueError):validate_params("smc",{"hold":0})
    def test_real_wrong_account_rejected(self):
        m=NS(ACCOUNT_TRADE_MODE_DEMO=0,account_info=lambda:NS(trade_mode=2,login=42,server="Demo"))
        with self.assertRaises(RuntimeError):require_demo(m,{"login":42,"server":"Demo"})
        m.account_info=lambda:NS(trade_mode=0,login=43,server="Demo")
        with self.assertRaises(RuntimeError):require_demo(m,{"login":42,"server":"Demo"})
        m.account_info=lambda:NS(trade_mode=0,login=42,server="Demo")
        self.assertEqual(require_demo(m,{"login":42,"server":"Demo"}).login,42)
    def test_risk_guard(self):
        now=time.time()
        c={"max_tick_age_sec":5,"max_spread_points":20,"max_drawdown_pct":3,"min_free_margin":100}
        t=NS(bid=1.1,ask=1.1001,time_msc=now*1000)
        i=NS(point=.00001,trade_tick_size=.00001)
        a=NS(equity=1000,margin_free=500,trade_allowed=True,trade_expert=True)
        self.assertEqual(guard(None,c,t,i,a,{},now),1000)
        with self.assertRaises(RuntimeError):guard(None,c,t,i,a,{},now+10)
        with self.assertRaises(RuntimeError):guard(None,c,t,i,a,{"peak":2000},now)
        t.ask=1.2
        with self.assertRaises(RuntimeError):guard(None,c,t,i,a,{},now)
    def test_adapter_rejects_real_before_order_request(self):
        from app.demo_worker import attempt_open
        called=[]
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,account_info=lambda:NS(trade_mode=2,login=1,server="real"),
              order_send=lambda r:called.append(r))
        with self.assertRaises(RuntimeError):
            attempt_open(mt,"wyckoff",{"login":1,"server":"real"},synthetic(80),1,None,None,None,{})
        self.assertEqual(called,[])
