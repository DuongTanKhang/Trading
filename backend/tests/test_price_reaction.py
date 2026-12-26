import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.price_reaction import Observation, ReactionEngine, Runtime, wyckoff_pending_conditions
from app.reaction_store import ReactionStore
from app.strategy_zones import ReactionScope, SignalZone


def scope(slot="smc"):
    return ReactionScope(slot, "private-account", "XAUUSD", "M1", "stream", 1, 2)


def zone(strategy="smc", kind="FVG", direction="BUY", zid="z", **context):
    return SignalZone(zid, strategy, kind, direction, 100, 102, "2025-01-01T00:00:00Z",
        1000, ("source",), "setup", 3, 95 if direction=="BUY" else 107, 102,
        "0.3.0", "reaction-1.0", {"period": 30},
        {"median_range": 10, "median_tick_volume": 100, **context})


class ReactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReactionStore(Path(self.tmp.name)/"journal.sqlite")
        self.scope = scope()
        self.engine = ReactionEngine(self.scope, {"period":30,"confirm":3,"hold":12}, .01, self.store)
        self.engine._bar_interval = 60000
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, z=None):
        z = z or zone()
        rt = Runtime(z)
        self.engine.zones[z.id] = rt
        self.engine._event(rt, "WATCHING", self.scope, 1000, 0, None, "ZONE_CREATED", [])
        return rt

    def tick(self, price, *, stamp=None, verified=True, fresh=True, basis="bid", volume=100, s=None):
        self.n += 1
        stamp = stamp or 1000+self.n*10
        self.engine.observe(Observation(s or self.scope, 1000, stamp, stamp, self.n, price, basis,
                                       verified, fresh, {"tick_volume": volume}))

    def test_touch_trigger_close_and_append_only(self):
        rt = self.add()
        self.tick(105); self.assertEqual(rt.status, "WATCHING")
        self.tick(101); self.assertEqual(rt.status, "TESTING")
        self.assertEqual(rt.touch_sequence, 2)
        self.tick(102); self.assertEqual(rt.status, "TESTING")
        self.tick(104); self.assertEqual(rt.status, "TRIGGERED")
        self.tick(105); self.assertEqual(rt.status, "TRIGGERED")
        self.engine.reconcile_closed_bar({"time":1000,"close":104}, 2000)
        self.assertEqual(rt.status, "CONFIRMED")
        self.assertIsNone(rt.closed_signal_id)
        self.engine.reconcile_closed_bar({"time":2000,"close":104}, 3000)
        self.engine.reconcile_closed_bar({"time":3000,"close":104}, 4000)
        rows=self.store.page("private-account","smc","XAUUSD","M1")["rows"]
        self.assertEqual([e["phase"] for e in rows],
                         ["EXPIRED","CONFIRMED","TRIGGERED","TESTING","WATCHING"])
        self.assertEqual(len({e["id"] for e in rows}),5)
        self.assertEqual(rows[2]["bar_open_msc"],1000)

    def test_invalidation_and_close_failure_keep_marker(self):
        rt=self.add();self.tick(101);self.tick(104);self.tick(102)
        self.assertEqual(rt.status,"INVALIDATED")
        self.assertIsNotNone(rt.triggered_bar_msc)
        self.assertEqual(self.engine.events[-1]["reason_code"],"REACTION_LOST")
        self.assertIn("TRIGGERED",[e["phase"] for e in self.engine.events])
        rt=self.add(zone(zid="other"));self.tick(101);self.tick(104)
        self.engine.reconcile_closed_bar({"time":1000,"close":101},2000)
        self.assertEqual(rt.status,"INVALIDATED")
        self.assertEqual(self.engine.events[-1]["reason_code"],"CLOSE_REACTION_LOST")

    def test_gap_crossing_is_uncertain_and_no_touch(self):
        rt=self.add();self.tick(99);self.tick(103)
        self.assertEqual(rt.status,"WATCHING")
        self.assertIsNone(rt.first_touch_msc)
        self.assertEqual(self.engine.events[-1]["reason_code"],"GAP_OR_CROSSING_UNCERTAIN")

    def test_duplicate_out_of_order_and_unverified(self):
        rt=self.add();self.tick(101,stamp=1100)
        self.tick(104,stamp=1100);self.tick(104,stamp=1050)
        self.assertEqual(rt.status,"TESTING")
        self.tick(104,verified=False)
        self.assertEqual(rt.status,"INTERRUPTED")
        self.assertNotIn("TRIGGERED",[e["phase"] for e in self.engine.events])

    def test_stale_unknown_basis_and_scope_isolation(self):
        for kwargs in ({"fresh":False},{"basis":"unknown"},{"s":replace(self.scope,generation=3)}):
            self.engine.previous=None
            rt=self.add(zone(zid=str(kwargs)));self.tick(101,**kwargs)
            self.assertEqual(rt.status,"INTERRUPTED")
        self.assertEqual(self.store.page("other-account","smc","XAUUSD","M1")["rows"],[])

    def test_gap_and_restart_interrupt(self):
        rt=self.add();self.tick(101,stamp=1100);self.tick(104,stamp=20000)
        self.assertEqual(rt.status,"INTERRUPTED")
        rt=self.add(zone(zid="restart"));self.tick(101,stamp=20100)
        restarted=ReactionEngine(replace(self.scope,stream_id="new"),{"period":30},.01,self.store)
        rows=self.store.page("private-account","smc","XAUUSD","M1")["rows"]
        self.assertEqual(rows[0]["reason_code"],"OBSERVER_RESTART")
        self.assertEqual(rows[0]["zone"]["first_touch_msc"],20100)
        self.assertEqual(restarted.zones,{})

    def test_wyckoff_requires_sweep_recovery_and_tick_activity(self):
        rt=self.add(zone("wyckoff","Spring",range_low=101,range_high=120))
        self.tick(101,volume=80);self.tick(100,volume=80);self.tick(103,volume=90)
        self.assertEqual(rt.status,"TRIGGERED")
        self.assertTrue(all(c["passed"] for c in rt.conditions))
        rt2=self.add(zone("wyckoff","Spring",zid="low-volume",range_low=101,range_high=120))
        self.tick(100,volume=20);self.tick(103,volume=100)
        self.assertEqual(rt2.status,"TESTING")

    def test_pending_wyckoff_threshold_and_extreme(self):
        self.assertTrue(all(x["passed"] for x in wyckoff_pending_conditions(1,104,99,104,102,99,10)))
        self.assertFalse(wyckoff_pending_conditions(1,104,98,104,102,99,10)[0]["passed"])
        self.assertTrue(all(x["passed"] for x in wyckoff_pending_conditions(-1,98,98,105,100,105,10)))

    def test_closed_signal_requires_same_setup_and_direction(self):
        rt=self.add()
        row={"bar_time":"2025-01-01T00:01:00Z","evidence":[{"time":rt.zone.known_bar_time,
             "kind":"FVG","direction":1,"zone_low":100,"zone_high":102}]}
        analysis=NS(states=[0,1],decisions=[row])
        self.assertIsNotNone(self.engine._closed_signal(rt,{"time":1000},analysis))
        row["evidence"][0]["zone_low"]=99
        self.assertIsNone(self.engine._closed_signal(rt,{"time":1000},analysis))
        row["evidence"][0]["zone_low"]=100
        analysis.states=[1,1]
        self.assertIsNone(self.engine._closed_signal(rt,{"time":1000},analysis))

    def test_wyckoff_close_requires_closed_tick_volume(self):
        rt=self.add(zone("wyckoff","Spring",range_low=101,range_high=120))
        self.tick(100,volume=80);self.tick(103,volume=90)
        self.assertEqual(rt.status,"TRIGGERED")
        self.engine.reconcile_closed_bar({"time":1000,"close":103,"volume":60},2000)
        self.assertEqual(rt.status,"INVALIDATED")

    def test_elliott_origin_and_smc_rejection(self):
        rt=self.add(zone("elliott","Impulse correction projection",origin=90))
        self.tick(101);self.tick(96)
        self.assertEqual(rt.status,"TESTING")
        self.tick(104);self.assertEqual(rt.status,"TRIGGERED")
        self.assertIsNone(rt.closed_signal_id)

    def test_hybrid_requires_distinct_methods_and_no_opposition(self):
        a=self.add(zone("smc","FVG",zid="a"))
        b=self.add(zone("smc","OB",zid="b"))
        c=self.add(replace(zone("elliott","projection",zid="c"),low=108,high=110))
        h=self.add(zone("hybrid","overlap",zid="h",members=["a","b","c"]))
        self.tick(101)
        self.tick(104);self.assertEqual(h.status,"TESTING")
        self.tick(109);self.tick(112);self.assertEqual(h.status,"TRIGGERED")
        self.assertEqual(self.engine._hybrid(h)[0]["observed"],["elliott","smc"])
        opposite=self.add(zone("wyckoff","UT","SELL",zid="opposite"))
        opposite.status="TRIGGERED";opposite.triggered_bar_msc=1000
        self.assertFalse(self.engine._hybrid(h)[1]["passed"])

    def test_pagination_retention_and_no_execution_import(self):
        self.add();self.tick(101);self.tick(104)
        page=self.store.page("private-account","smc","XAUUSD","M1",2)
        self.assertEqual(len(page["rows"]),2);self.assertIsNotNone(page["next_cursor"])
        rest=self.store.page("private-account","smc","XAUUSD","M1",2,page["next_cursor"])
        self.assertEqual(len(rest["rows"]),1)
        with patch.dict("sys.modules",{"MetaTrader5":None,"app.demo_worker":None}):
            import importlib, app.price_reaction
            importlib.reload(app.price_reaction)

    def test_preview_is_not_a_tradable_zone(self):
        from app.data import Candle
        bars=[Candle("2025-01-01T00:00:00Z",90,91,89,90,100),
              Candle("2025-01-01T00:01:00Z",95,96,94,95,100)]
        self.engine.preview_range=2
        self.engine.update_preview(bars,{"time":1000,"open":94,"high":98,"low":93,"close":97},2000)
        self.assertTrue(self.engine.preview["context"]["provisional"])
        self.assertEqual(self.engine.zones,{})
        self.engine.update_preview(bars,{"time":1000,"open":94,"high":98,"low":90,"close":97},2001)
        self.assertIsNone(self.engine.preview)


if __name__ == "__main__":
    unittest.main()
