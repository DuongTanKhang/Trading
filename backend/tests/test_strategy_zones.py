import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from app.advanced import analyze_with_insight, confirmed_pivot
from app.data import synthetic
from app.strategies import validate_params
from app.strategy_zones import ZonePlanner, ReactionScope, intersect_zones, retracement_band, millis
from test_price_reaction import zone


class PlannerTests(unittest.TestCase):
    def planner(self, slot):
        return ZonePlanner(ReactionScope(slot,"private", "XAUUSD","M15","stream",1,1),
                           validate_params(slot,{}), .01)

    def test_intersection_requires_distinct_aligned_methods(self):
        a=zone("smc",zid="a");b=zone("smc",zid="b")
        self.assertIsNone(intersect_zones([a,b]))
        self.assertEqual(intersect_zones([a,replace(b,strategy="elliott",low=101)]),(101,102))
        self.assertIsNone(intersect_zones([a,replace(b,strategy="elliott",direction="SELL")]))
        self.assertIsNone(intersect_zones([a,replace(b,strategy="elliott",low=103,high=104)]))

    def test_projection_validation(self):
        self.assertEqual(retracement_band(100,110,(.2,.6)),(104,108))
        self.assertEqual(retracement_band(110,100,(.2,.6)),(102,106))
        self.assertIsNone(retracement_band(100,100))
        with self.assertRaises(ValueError):retracement_band(float("nan"),100)

    def test_hybrid_builds_only_distinct_method_overlaps(self):
        planner=self.planner("hybrid");bars=synthetic(90)
        def method(strategy, bars, analysis, at):
            return [zone(strategy, zid=strategy)]
        with patch.object(planner,"_method",side_effect=method), \
             patch("app.strategy_zones.analyze_with_insight",return_value=NS()):
            zones=planner.plan(bars,NS(),millis(bars[-1].time)+900000)
        visible=[z for z in zones if not z.context.get("hidden")]
        self.assertEqual(len(visible),3)
        self.assertTrue(all(len(set(z.context["methods"]))==2 for z in visible))

    def test_causal_plans_and_stable_identity(self):
        bars=synthetic(240)
        for slot in ("wyckoff","smc","elliott","hybrid"):
            planner=self.planner(slot);params=validate_params(slot,{})
            for n in (90,150,220):
                analysis=analyze_with_insight(bars[:n],slot,params)
                at=millis(bars[n-1].time)+900000
                a=planner.plan(bars[:n],analysis,at)
                b=planner.plan(bars[:n],analysis,at+500)
                self.assertEqual([z.id for z in a],[z.id for z in b])
                for z in a:
                    self.assertLessEqual(millis(z.known_bar_time),at)
                    self.assertEqual(z.available_from_msc,at)
                    if "anchors" in z.context:
                        self.assertTrue(all(millis(p["confirmed_at"])<=at for p in z.context["anchors"]))
                        self.assertTrue(all(millis(p["occurred_at"])<=millis(p["confirmed_at"])
                                            for p in z.context["anchors"]))
                if slot=="wyckoff":self.assertGreaterEqual(len(a),2)

    def test_smc_lifecycle_uses_structured_events(self):
        from app.advanced import Event
        bars=synthetic(90);t=bars[-3].time
        events=[Event(t,"FVG",101,"ignored",direction=1,zone_low=100,zone_high=102),
                Event(bars[-1].time,"FVG mitigated",101,"ignored",direction=1,zone_low=100,zone_high=102)]
        plan=self.planner("smc").plan(bars,NS(events=events),millis(bars[-1].time)+900000)
        self.assertFalse(any(z.kind=="FVG" for z in plan))

    def test_confirmed_pivot_has_right_bar_delay(self):
        from app.data import Candle
        bars=[Candle(str(i),v,v+1,v-1,v) for i,v in enumerate([2,4,8,4,2])]
        self.assertIsNone(confirmed_pivot(bars,3,2))
        p=confirmed_pivot(bars,4,2)
        self.assertEqual((p.index,p.known,p.kind),(2,4,1))

    def test_elliott_projection_and_confirmed_wave_structure(self):
        from app.data import Candle
        prices=[104,103,102,101,100,102,104,106,108,110,108,106,105,109,113,117,
                121,125,122,119,115,120,125,130,135,132,129,126,123,127,131,128,125,120,123,126]
        bars=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),
                     v,v+.2,v-.2,v,100) for i,v in enumerate(prices)]
        p={"period":12,"confirm":2,"hold":12}
        planner=ZonePlanner(ReactionScope("elliott","private","TEST","M15","s",1,1),p,.01)
        early=analyze_with_insight(bars[:27],"elliott",p)
        zones=planner.plan(bars[:27],early,millis(bars[26].time)+900000)
        self.assertEqual(len(zones),1)
        self.assertEqual(zones[0].direction,"BUY")
        self.assertEqual([v["label"] for v in planner.structure_points],["Origin","W1","W2","W3","W4","W5"])
        full=analyze_with_insight(bars,"elliott",p)
        self.assertEqual(planner.plan(bars,full,millis(bars[-1].time)+900000),[])
        self.assertEqual([v["label"] for v in planner.structure_points][-3:],["A","B","C"])


if __name__=="__main__":unittest.main()
