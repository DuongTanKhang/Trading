import tempfile
import unittest
from pathlib import Path

from app.bot_store import BotStore
from app.demo_learning import lesson, record, report
from app.trade_review import review


class DemoLearningTests(unittest.TestCase):
    def test_only_owned_demo_trades_are_reported_and_grouped(self):
        with tempfile.TemporaryDirectory() as directory:
            store=BotStore(Path(directory)/"bot.sqlite")
            key=("account","smc","X")
            base={"mode":"DEMO","bot_owned":True,"trading_style":"SCALPING","version":"multi-style-3.0",
                  "style_version":"scalp-lab-1.0","management_policy_version":"position-management-1.0",
                  "cost_basis":"DEMO_SPREAD_ONLY","data_quality":"COMPLETE","gap":True,"initial_risk":"10",
                  "net_pnl":"-5","spread_expansion":True,"exit_reason":"STOP_LOSS"}
            for i in range(3):
                trade={**base,"id":str(i),"closed_at":1000+i}
                store.append(*key,"closed",trade["id"],trade)
                record(store,*key,trade,review(trade,exit_reason="STOP_LOSS"))
            unflagged={**base,"id":"unflagged","spread_expansion":False,"net_pnl":"10"}
            store.append(*key,"closed",unflagged["id"],unflagged)
            for trade in ({**base,"id":"manual","bot_owned":False},
                          {**base,"id":"shadow","mode":"SHADOW"}):
                store.append(*key,"closed",trade["id"],trade)
                self.assertIsNone(lesson(trade,review(trade)))
            other={**base,"id":"swing","trading_style":"SWING","net_pnl":None}
            store.append(*key,"closed",other["id"],other)
            result=report(store,*key)
            self.assertEqual(result["count"],5)
            self.assertEqual(len(result["cohorts"]),2)
            scalp=next(c for c in result["cohorts"] if c["style"]=="SCALPING")
            self.assertEqual(scalp["mean_r"],-.125)
            self.assertTrue(scalp["observations"][0]["review_suggested"])
            self.assertEqual(scalp["observations"][0]["mean_r_observed"],-.5)
            self.assertEqual(scalp["observations"][0]["mean_r_other"],1)
            self.assertEqual(len(store.page(*key,"demo-lesson")["rows"]),3)
            self.assertTrue(result["recent"][0]["path_incomplete"])
