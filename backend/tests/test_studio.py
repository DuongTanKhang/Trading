import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app import db
from sqlalchemy import create_engine
from app.data import Candle,parse_csv,synthetic
from app.strategies import signals,validate_params
from app.backtest import BacktestConfig,run_backtest

def csvdata(rows):
    return "timestamp,open,high,low,close,volume\n"+"\n".join(f"{r.time},{r.open},{r.high},{r.low},{r.close},{r.volume}" for r in rows)

class TestData(unittest.TestCase):
    def test_roundtrip_and_timezone(self):
        rows=synthetic(80)
        self.assertEqual(parse_csv(csvdata(rows))[0].time,rows[0].time)
        local=csvdata(rows).replace("Z","")
        self.assertNotEqual(parse_csv(local,420)[0].time,rows[0].time)
    def test_duplicate_and_invalid(self):
        c=synthetic(80)
        with self.assertRaises(ValueError):parse_csv(csvdata([c[0],c[0],*c[2:]]))
        with self.assertRaises(ValueError):parse_csv(csvdata([replace(c[0],high=0.01),*c[1:]]))
    def test_backtest_not_lookahead(self):
        a=synthetic(100)
        for strategy in ["sma_cross","breakout","mean_reversion"]:
            self.assertEqual(signals(a,strategy,{})[:80],signals(a[:80],strategy,{}))
    def test_backtest_segment_and_costs(self):
        a=synthetic(300)
        c=BacktestConfig(dataset_id="test",segment="holdout",params={"fast":4,"slow":8})
        r=run_backtest(a,c,"synthetic","EURUSD","USD")
        self.assertEqual(r["period"]["start"],a[210].time)
        self.assertTrue(all(t["entry_time"]>=r["period"]["start"] for t in r["trades"]))
        self.assertAlmostEqual(sum(t["pnl"] for t in r["trades"]),r["metrics"]["net_pnl"],places=2)
        r0=run_backtest(a,c.model_copy(update={"commission_per_side":0,"spread_bps":0,"slippage_bps":0}),"synthetic","EURUSD","USD")
        self.assertLessEqual(r["metrics"]["final_balance"],r0["metrics"]["final_balance"])
    def test_next_open_fill(self):
        a=synthetic(200)
        c=BacktestConfig(dataset_id="test",segment="full",params={"fast":3,"slow":5},spread_bps=0,slippage_bps=0,commission_per_side=0)
        r=run_backtest(a,c,"synthetic","EURUSD","USD")
        bytime={x.time:x.open for x in a}
        self.assertGreater(len(r["trades"]),0)
        for trade in r["trades"]:self.assertAlmostEqual(trade["entry"],bytime[trade["entry_time"]],places=6)
    def test_invalid_strategy(self):
        with self.assertRaises(ValueError):validate_params("sma_cross",{"fast":50,"slow":20})

class IsolatedDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.engine=create_engine("sqlite:///"+str(Path(self.tmp.name)/"test.sqlite"),
                                  connect_args={"check_same_thread":False})
        self.engine_patch=patch.object(db,"engine",self.engine)
        self.engine_patch.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.engine_patch.stop)


class TestApi(IsolatedDatabaseTest):
    def test_websocket_research_only(self):
        with TestClient(app) as api:
            with api.websocket_connect("/ws/status") as ws:
                msg=ws.receive_json()
                self.assertEqual(msg["mode"],"RESEARCH_ONLY")
                self.assertFalse(msg["live_execution"])
    def test_complete_flow(self):
        with TestClient(app) as api:
            self.assertFalse(api.get("/health").json()["live_execution"])
            samples=api.get("/api/datasets").json()
            self.assertTrue(samples)
            data=api.get("/api/datasets/synthetic-eurusd-1?limit=30").json()
            self.assertEqual(len(data["candles"]),30)
            self.assertEqual(api.get("/api/strategies").status_code,200)
            run=api.post("/api/backtests",json={"dataset_id":"synthetic-eurusd-1"})
            self.assertEqual(run.status_code,201)
            self.assertEqual(api.get("/api/backtests/"+run.json()["id"]).status_code,200)
            file=api.post("/api/datasets",json={"name":"Test","symbol":"EURUSD","csv_text":csvdata(synthetic(80))})
            self.assertEqual(file.status_code,201)
            self.assertEqual(file.json()["summary"]["count"],80)
            self.assertEqual(api.post("/api/backtests",json={"dataset_id":"bad"}).status_code,404)
            self.assertEqual(api.post("/api/datasets",json={"name":"bad","symbol":"EURUSD","csv_text":"invalid"}).status_code,422)
            self.assertEqual(api.post("/api/orders",json={}).status_code,404)

class TestCommandCenter(IsolatedDatabaseTest):
    def test_compare_four_and_annotations(self):
        with TestClient(app) as api:
            r=api.post("/api/research/compare",json={"dataset_id":"synthetic-eurusd-1","segment":"holdout"})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual([x["config"]["strategy"] for x in r.json()],["wyckoff","smc","elliott","hybrid"])
            self.assertEqual(len({x["period"]["start"] for x in r.json()}),1)
            self.assertEqual(len(api.get("/api/research/annotations/synthetic-eurusd-1").json()["panels"]),4)
    def test_controls_fail_closed_and_status(self):
        from app import demo_state
        with tempfile.TemporaryDirectory() as d, patch.object(demo_state,"ROOT",Path(d)), TestClient(app) as api:
            self.assertEqual(len(api.get("/api/demo/status").json()["panels"]),4)
            self.assertEqual(api.post("/api/demo/all/control",json={"enabled":True}).status_code,403)
            headers={"origin":"http://localhost:3000","X-Studio-Control":"local-demo"}
            with patch("app.main.demo_control_enabled",return_value=False):
                self.assertEqual(api.post("/api/demo/all/control",json={"enabled":True},headers=headers).status_code,403)
            with patch("app.main.demo_control_enabled",return_value=True):
                self.assertEqual(api.post("/api/demo/all/control",json={"enabled":True},headers=headers).status_code,409)
            self.assertEqual(api.post("/api/demo/all/control",json={"enabled":False},headers=headers).status_code,200)

class TestV3Api(IsolatedDatabaseTest):
    def test_bracket_and_walk_forward(self):
        with TestClient(app) as api:
            r=api.post("/api/research/bracket/compare",json={"dataset_id":"synthetic-eurusd-1"})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(len(r.json()),4)
            self.assertTrue(all(x["config"]["execution_model"]=="bracket_v1" for x in r.json()))
            r=api.post("/api/research/walk-forward",json={"dataset_id":"synthetic-eurusd-1","train_bars":300,"test_bars":100,"max_folds":3})
            self.assertEqual(r.status_code,200,r.text)
            folds=r.json()["folds"]
            self.assertEqual(len(folds),3)
            self.assertTrue(all(a["test_end"]<b["test_start"] for a,b in zip(folds,folds[1:])))
            self.assertEqual(api.get("/api/research/engine").json()["version"],"0.3.0")
