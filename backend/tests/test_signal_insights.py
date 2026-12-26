import hashlib
import json
import random
import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime,timedelta,timezone
from pathlib import Path

from app.advanced import ADVANCED, IDS, analyze, analyze_with_insight, impulse, correction, Pivot
from app.data import Candle
from app.signal_insights import build, SignalStore, close_time

def sample(seed=7,n=240):
    rng=random.Random(seed);bars=[];price=100
    for i in range(n):
        o=price;c=o+rng.uniform(-2,2);h=max(o,c)+rng.uniform(.1,1.3);l=min(o,c)-rng.uniform(.1,1.3)
        bars.append(Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),
                           o,h,l,c,rng.randrange(10,150),1));price=c
    return bars

def digest(states,events):
    raw=json.dumps([states,[asdict(e) for e in events]],sort_keys=True,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()

def snapshot(bars,slot="wyckoff",new=False):
    p=next(a["defaults"] for a in ADVANCED if a["id"]==slot)
    result=analyze_with_insight(bars,slot,p)
    return build(result,bars,slot=slot,account_key="private-scope",symbol="XAUUSD",
                 timeframe="M15",params=p,seconds=900,new_bar=new)

class SignalTests(unittest.TestCase):
    def test_original_engine_parity_and_causality(self):
        golden=json.loads((Path(__file__).parent/"fixtures/advanced_v030_parity.json").read_text())
        for seed in (7,19,42):
            bars=sample(seed)
            for a in ADVANCED:
                slot=a["id"];p=a["defaults"]
                full=analyze_with_insight(bars,slot,p)
                self.assertEqual(digest(full.states,full.events),golden[f"{seed}:{slot}"])
                self.assertEqual(digest(*analyze(bars,slot,p)),golden[f"{seed}:{slot}"])
                for n in (75,130,190):
                    short=analyze_with_insight(bars[:n],slot,p)
                    self.assertEqual(short.decisions,full.decisions[:n])
                    self.assertEqual(short.states,full.states[:n])
                self.assertEqual([r["target"] for r in full.decisions],full.states)
                for row in full.decisions:
                    if row["target"] and row["target"]!=row["previous_target"]:
                        self.assertTrue(all(c["status"]=="PASS" for c in row["conditions"] if c["required_for_signal"]))

    def test_lifecycle_dedup_scope_and_history(self):
        bars=sample(19)
        for slot in IDS:
            current,records=snapshot(bars,slot,True)
            ids=[r["signal"]["id"] for r in records]
            self.assertEqual(len(ids),len(set(ids)))
            self.assertTrue(all(r["signal"]["direction"] in ("BUY","SELL") for r in records))
            if current["signal"]["direction"]=="WAIT":
                self.assertNotEqual(current["signal"]["lifecycle"],"NEW")
            reloaded,_=snapshot(bars,slot,False)
            self.assertNotEqual(reloaded["signal"]["lifecycle"],"NEW")
        p=ADVANCED[0]["defaults"];result=analyze_with_insight(bars,"wyckoff",p)
        a,rs=build(result,bars,slot="wyckoff",account_key="one",symbol="X",timeframe="M15",params=p,seconds=900)
        b,rt=build(result,bars,slot="wyckoff",account_key="two",symbol="X",timeframe="M15",params=p,seconds=900)
        if rs:self.assertNotEqual(rs[0]["signal"]["id"],rt[0]["signal"]["id"])
        with tempfile.TemporaryDirectory() as tmp:
            store=SignalStore(Path(tmp)/"signals.sqlite")
            store.save("one","wyckoff","X","M15",rs)
            store.save("one","wyckoff","X","M15",rs)
            page=store.page("one","wyckoff","X","M15",1)
            self.assertLessEqual(len(page["rows"]),1)
            self.assertEqual(store.page("two","wyckoff","X","M15")["rows"],[])
            if rs:self.assertIsNotNone(store.get("one","wyckoff","X","M15",rs[0]["signal"]["id"]))

    def test_close_time_does_not_invent_session_boundaries(self):
        self.assertIsNone(close_time("2025-01-01T00:00:00+00:00","2025-01-01T01:00:00+00:00",900))
        self.assertIsNone(close_time("2025-01-01T00:00:00+00:00",None,None))
        self.assertEqual(close_time("2025-01-01T00:00:00+00:00","2025-01-01T00:15:00+00:00",900),
                         "2025-01-01T00:15:00+00:00")

    def test_hybrid_votes_and_confirmed_pivot_metadata(self):
        bars=sample(42)
        p=ADVANCED[3]["defaults"]
        h=analyze_with_insight(bars,"hybrid",p)
        children=[analyze_with_insight(bars,s,p) for s in IDS[:3]]
        for i,row in enumerate(h.decisions):
            votes=[c.states[i] for c in children]
            self.assertEqual([v["target"] for v in row["votes"]],votes)
            expected=1 if votes.count(1)>=2 and -1 not in votes else -1 if votes.count(-1)>=2 and 1 not in votes else 0
            self.assertEqual(h.states[i],expected)
        e=analyze_with_insight(bars,"elliott",p)
        for row in e.decisions:
            for pivot in row.get("pivots",[]):
                self.assertLessEqual(pivot["occurred_at"],pivot["confirmed_bar_time"])
                self.assertLessEqual(pivot["confirmed_bar_time"],row["bar_time"])


    def test_wyckoff_spring_sos_and_upthrust_sow(self):
        p={"period":12,"confirm":2,"hold":3}
        def bars(mirror=False):
            vals=[(100,102,98,100)]*12+[(99,101,96,100),(100,103,99,102)]
            out=[]
            for i,(o,h,l,c) in enumerate(vals):
                if mirror:o,h,l,c=200-o,200-l,200-h,200-c
                out.append(Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),o,h,l,c,100))
            return out
        for mirror,d in ((False,1),(True,-1)):
            result=analyze_with_insight(bars(mirror),"wyckoff",p)
            self.assertEqual(result.states[-1],d)
            row=result.decisions[-1]
            self.assertEqual(row["trigger"],"SOW" if mirror else "SOS")
            self.assertTrue(all(c["status"]=="PASS" for c in row["conditions"] if c["required_for_signal"]))
            self.assertTrue(any("Spring" in e["kind"] or "UT" in e["kind"] for e in row["evidence"]))
            sweep=next(c for c in row["conditions"] if c["id"]=="wyckoff.sweep")
            kinds={e["id"]:e["kind"] for e in row["evidence"]}
            self.assertTrue(sweep["evidence_event_ids"])
            self.assertTrue(all(kinds[e] in ("Spring / Phase C","UT / Phase C") for e in sweep["evidence_event_ids"]))
        pending=analyze_with_insight(bars()[:-1],"wyckoff",p)
        self.assertEqual(pending.states[-1],0)
        self.assertEqual(pending.decisions[-1]["setup_stage"],"Sweep candidate")
        base=bars()
        bad=Candle(base[-1].time,100,101,95,99,100)
        invalid=analyze_with_insight(base[:-1]+[bad],"wyckoff",p)
        self.assertEqual(invalid.decisions[-1]["termination"],"INVALIDATED")
        flat=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),100,101,99,100,100) for i in range(14,17)]
        expired=analyze_with_insight(base[:-1]+flat,"wyckoff",p)
        self.assertTrue(any(r["termination"]=="EXPIRED" for r in expired.decisions))

    def test_smc_sweep_displacement_fvg_both_directions(self):
        p={"period":12,"confirm":2,"hold":3}
        for mirror,d in ((False,1),(True,-1)):
            vals=[(100,102,98,100)]*12+[(99,101,96,100),(103,107,103,106)]
            out=[]
            for i,(o,h,l,c) in enumerate(vals):
                if mirror:o,h,l,c=200-o,200-l,200-h,200-c
                out.append(Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),o,h,l,c,100))
            result=analyze_with_insight(out,"smc",p)
            self.assertEqual(result.states[-1],d)
            self.assertEqual(result.decisions[-1]["trigger"],"MSS / sweep confirmation")
            row=result.decisions[-1]
            sweep=next(c for c in row["conditions"] if c["id"]=="smc.sweep")
            kinds={e["id"]:e["kind"] for e in row["evidence"]}
            self.assertTrue(sweep["evidence_event_ids"])
            self.assertTrue(all(kinds[e]=="Liquidity sweep" for e in sweep["evidence_event_ids"]))
            self.assertTrue(all(c["status"]=="PASS" for c in result.decisions[-1]["conditions"] if c["required_for_signal"]))
            no_gap=analyze_with_insight(out[:-1]+[Candle(out[-1].time,100,102,99,101,100)],"smc",p)
            self.assertEqual(no_gap.states[-1],0)
            self.assertTrue(any(c["id"]=="smc.fvg" and c["status"]=="FAIL" for c in no_gap.decisions[-1]["conditions"]))

    def test_elliott_rules_and_consensus(self):
        from app.advanced import consensus
        q=[Pivot(k,p,i,i+2) for i,(k,p) in enumerate([(-1,100),(1,110),(-1,105),(1,125),(-1,115),(1,135)])]
        self.assertEqual(impulse(q),1)
        inverse=[Pivot(-p.kind,240-p.price,p.index,p.known) for p in q]
        self.assertEqual(impulse(inverse),-1)
        bad=[*q[:-1],Pivot(1,120,5,7)]
        self.assertEqual(impulse(bad),0)
        abc=[Pivot(k,p,i,i+2) for i,(k,p) in enumerate([(-1,118),(1,126),(-1,112)])]
        self.assertEqual(correction(q,abc,1),"Zigzag candidate")
        self.assertIsNone(correction(q,[Pivot(-1,90,0,2),*abc[1:]],1))
        self.assertEqual([consensus(v) for v in ([1,1,0],[-1,-1,0],[1,1,-1],[0,0,0])],[1,-1,0,0])

    def test_hold_does_not_repeat_new_signal(self):
        p={"period":12,"confirm":2,"hold":5}
        vals=[(100,102,98,100)]*12+[(99,101,96,100),(100,103,99,102),
             (102,103,100,102),(102,103,100,102),(102,103,100,102)]
        bars=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),o,h,l,c,100)
              for i,(o,h,l,c) in enumerate(vals)]
        result=analyze_with_insight(bars,"wyckoff",p)
        current,records=build(result,bars,slot="wyckoff",account_key="k",symbol="X",timeframe="M15",params=p,seconds=900,new_bar=True)
        self.assertEqual(current["signal"]["lifecycle"],"ACTIVE")
        self.assertEqual(len(records),1)

    def test_new_only_on_closed_transition_and_expiration(self):
        p={"period":12,"confirm":2,"hold":3}
        vals=[(100,102,98,100)]*12+[(99,101,96,100),(100,103,99,102)]
        vals += [(102,103,100,102)]*3
        bars=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),
                     o,h,l,c,100) for i,(o,h,l,c) in enumerate(vals)]
        def view(n,new):
            subset=bars[:n]
            return build(analyze_with_insight(subset,"wyckoff",p),subset,slot="wyckoff",
                         account_key="k",symbol="X",timeframe="M15",params=p,seconds=900,new_bar=new)
        first,records=view(14,True)
        self.assertEqual(first["signal"]["lifecycle"],"NEW")
        self.assertEqual(records[0]["origin"],"OBSERVED")
        self.assertEqual(view(14,False)[1][0]["origin"],"HISTORICAL_RECONSTRUCTION")
        self.assertEqual(view(14,False)[0]["signal"]["lifecycle"],"ACTIVE")
        self.assertEqual(view(15,True)[0]["signal"]["id"],first["signal"]["id"])
        self.assertEqual(view(15,True)[0]["signal"]["lifecycle"],"ACTIVE")
        ended,history=view(17,True)
        self.assertEqual(ended["signal"]["direction"],"WAIT")
        self.assertEqual(ended["signal"]["lifecycle"],"EXPIRED")
        self.assertEqual(history[0]["signal"]["lifecycle"],"EXPIRED")
        self.assertEqual(history[0]["signal"]["id"],records[0]["signal"]["id"])

    def test_pivot_requires_right_closed_bars(self):
        from app.advanced import confirmed_pivot
        bars=[Candle(str(i),100,h,90,100,100) for i,h in enumerate([101,102,110,103,102,101])]
        self.assertIsNone(confirmed_pivot(bars[:4],3,2))
        pivot=confirmed_pivot(bars[:5],4,2)
        self.assertEqual((pivot.kind,pivot.index,pivot.known),(1,2,4))

    def test_history_keeps_original_confirmation_when_lifecycle_ends(self):
        import copy
        record={"signal":{"id":"stable","lifecycle":"ACTIVE","confirmed_bar_time":"2025-01-01"},
                "insight":{"summary":"Original confirmation"}}
        ended=copy.deepcopy(record)
        ended["signal"].update(lifecycle="EXPIRED",ended_bar_time="2025-01-02",invalidation_reason="Hold ended")
        ended["insight"]["summary"]="Recomputed after reconnect"
        with tempfile.TemporaryDirectory() as tmp:
            store=SignalStore(Path(tmp)/"signals.sqlite")
            store.save("k","wyckoff","X","M15",[record])
            store.save("k","wyckoff","X","M15",[ended])
            saved=store.get("k","wyckoff","X","M15","stable")
            self.assertEqual(saved["insight"]["summary"],"Original confirmation")
            self.assertEqual(saved["signal"]["lifecycle"],"EXPIRED")

    def test_elliott_integrated_impulse_and_abc_mirrored(self):
        prices=[104,103,102,101,100,102,104,106,108,110,108,106,105,109,113,117,
                121,125,122,119,115,120,125,130,135,132,129,126,123,127,131,128,125,120,123,126]
        for mirror in (False,True):
            vals=[240-v if mirror else v for v in prices]
            bars=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),
                         v,v+.2,v-.2,v,100) for i,v in enumerate(vals)]
            p={"period":12,"confirm":2,"hold":12}
            full=analyze_with_insight(bars,"elliott",p)
            self.assertEqual(full.states[25],0)
            self.assertEqual(full.states[26],1 if mirror else -1)
            self.assertEqual(full.states[35],-1 if mirror else 1)
            self.assertEqual(full.decisions[35]["trigger"],"Zigzag candidate")
            for i in (26,35):
                self.assertTrue(all(c["status"]=="PASS" for c in full.decisions[i]["conditions"]
                                    if c["required_for_signal"]))
            self.assertEqual(analyze_with_insight(bars[:27],"elliott",p).decisions,full.decisions[:27])

    def test_smc_gap_without_displacement_waits(self):
        vals=[(100,102,98,100)]*12+[(99,101,96,100),(105.9,107,103,106)]
        bars=[Candle((datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)).isoformat(),
                     o,h,l,c,100) for i,(o,h,l,c) in enumerate(vals)]
        r=analyze_with_insight(bars,"smc",{"period":12,"confirm":2,"hold":3})
        self.assertEqual(r.states[-1],0)
        checks={c["id"]:c["status"] for c in r.decisions[-1]["conditions"]}
        self.assertEqual(checks["smc.fvg"],"PASS")
        self.assertEqual(checks["smc.displacement"],"FAIL")
