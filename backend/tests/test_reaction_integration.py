import tempfile
import unittest
from collections import deque
from pathlib import Path
from threading import Condition
from unittest.mock import patch

from app.data import synthetic
from app.advanced import analyze_with_insight
from app.strategies import validate_params
from app.strategy_zones import ReactionScope, millis
from app.reaction_adapter import ReactionAdapter, AsyncReactionAdapter
from app.reaction_store import ReactionStore
from app.reaction_replay import replay
from app import reaction_api


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=ReactionStore(Path(self.tmp.name)/"journal.sqlite")
        self.scope=ReactionScope("wyckoff","private","XAUUSD","H1","stream",1,2)
        self.params=validate_params("wyckoff",{})
        self.bars=synthetic(100)

    def tearDown(self):
        self.tmp.cleanup()

    def test_adapter_publishes_only_verified_price_and_scoped_snapshot(self):
        a=ReactionAdapter();a.store=self.store
        result=analyze_with_insight(self.bars,"wyckoff",self.params)
        opening=millis(self.bars[-1].time)+3600000
        a.closed(self.scope,self.params,.00001,self.bars,result,opening,False)
        payload={**self.scope.public(),"market_state":"LIVE","basis_verified":True,"price_basis":"bid",
                 "bar_open_time_msc":opening,"chart_revision":opening,"sequence":1,
                 "worker_published_at_ms":opening+100,
                 "tick":{"source_time_msc":opening+100,"received_at_msc":opening+100,"bid":1.1},
                 "forming_bar":{}}
        written=[]
        with patch("app.reaction_adapter.market.write",side_effect=lambda *args:written.append(args)):
            a.update(payload)
            self.assertIsNotNone(a.engine)
            self.assertTrue(written)
            z=next(iter(a.engine.zones.values())).zone
            payload={**payload,"sequence":2,"worker_published_at_ms":opening+200,
                     "tick":{"source_time_msc":opening+200,"received_at_msc":opening+200,
                             "bid":(z.low+z.high)/2}}
            a.update(payload)
            self.assertTrue(any(e["phase"]=="TESTING" for e in a.engine.events))
            a.update({**payload,"basis_verified":False})
            self.assertEqual(a.engine.feed_state,"INTERRUPTED")
        self.assertEqual(written[-1][2]["account_key"],"private")

    def test_public_snapshot_fences_and_delta(self):
        raw={**self.scope.public(),"account_key":"private","chart_revision":1,"zones_revision":2,
             "reaction_sequence":2,"feed_state":"OBSERVED_REALTIME","active_zones":[{"id":"a"}],
             "recent_events":[]}
        view={**self.scope.public(),"connected":True}
        with patch("app.reaction_api.market.read",return_value=raw), \
             patch("app.main.selection_stable",return_value=True):
            public=reaction_api.current("wyckoff",view,"private")
            self.assertNotIn("account_key",public)
            self.assertIsNone(reaction_api.current("wyckoff",{**view,"generation":3},"private"))
            self.assertIsNone(reaction_api.current("wyckoff",view,"other"))
        change=reaction_api.update(public,{**public,"zones_revision":3,"reaction_sequence":3,
                                           "active_zones":[{"id":"b"}]})
        self.assertFalse(change["snapshot"])
        self.assertEqual(change["data"]["removed"],["a"])
        self.assertEqual(change["data"]["zones"],[{"id":"b"}])

    def test_replay_uses_only_supplied_ticks(self):
        i=90;bars=self.bars[:i+1];p=self.params["period"]
        low=min(b.low for b in bars[i-p:i])
        high=max(b.high for b in bars[i-p:i])
        opening=millis(bars[i].time)
        from statistics import median
        mr=median(b.high-b.low for b in bars[i-p:i])
        prices=[high,low,low-.05*mr,low+2*max(.01,.15*mr)]
        ticks=[{"tick_msc":opening+100*n,"bar_open_msc":opening,"price":price,
                "price_basis":"bid","forming":{"tick_volume":10000}} for n,price in enumerate(prices,1)]
        report=replay(bars,ticks,self.scope,self.params,.00001,self.store)
        self.assertEqual(report["mode"],"OBSERVED_TICK_REPLAY")
        self.assertEqual(report["observations"],4)
        self.assertGreaterEqual(report["events_by_phase"].get("TESTING",0),1)
        self.assertGreaterEqual(report["events_by_phase"].get("TRIGGERED",0),1)

    def test_queue_overflow_breaks_continuity(self):
        a=AsyncReactionAdapter.__new__(AsyncReactionAdapter)
        a.capacity=2;a.pending=deque([("update",({},)),("update",({},))])
        a.condition=Condition();a.latest_closed=("context",);a.stopping=False
        a._enqueue("update",({"sequence":4},))
        self.assertEqual([kind for kind,_ in a.pending],["disconnect","closed","update"])


if __name__=="__main__":unittest.main()
