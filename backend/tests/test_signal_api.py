import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

from app import demo_state as state, quad_market as market
from app.advanced import IDS
from app.signal_insights import SignalStore
from app import main

class SignalApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.p=patch.object(state,"ROOT",self.root);self.p.start()
        self.slot=IDS[0]
        self.key="a"*64
        self.bar="2025-01-01T00:00:00Z"
        self.status={"heartbeat":time.time(),"storage_id":state.storage_id(),"connected":True,
            "demo_verified":True,"configured_key":self.key,"account_key":self.key,"stream_id":"stream",
            "stream_epoch":1,"generation":3,"symbol":"XAUUSD","timeframe":"M15","last_bar":self.bar,
            "market_state":"STALE","armed":False,"tick_epoch":time.time()-30}
        state.write(self.slot,"status",self.status)
        self.raw={"slot":self.slot,"strategy":self.slot,"strategy_version":"0.3.0","symbol":"XAUUSD",
            "timeframe":"M15","analysis_id":"analysis","bar_time":self.bar,"stream_id":"stream",
            "stream_epoch":1,"generation":3,"account_key":self.key,"market_bias":"Bullish",
            "signal":{"id":"one","direction":"BUY","target":1,"lifecycle":"NEW","confirmed_bar_time":self.bar},
            "insight":{"summary":"Confirmed","conditions":[],"evidence":[],"levels":[],"caveats":[],
                       "params":{},"votes":[],"methodology":"Rule","missing_conditions":[]}}
        market.write(self.slot,"insight",self.raw)
    def tearDown(self):
        self.p.stop();self.tmp.cleanup()
    def test_fenced_read_only_last_known_and_history(self):
        with TestClient(main.app) as api:
            r=api.get("/api/demo/wyckoff/signal").json()
            self.assertEqual(r["freshness"],"LAST_KNOWN")
            self.assertEqual(r["signal"]["lifecycle"],"ACTIVE")
            self.assertEqual(r["execution"]["mode"],"READ_ONLY")
            self.assertFalse(r["execution"]["entry_allowed"])
            self.assertNotIn("account_key",r)
            self.assertEqual(api.get("/api/demo/wyckoff/insight").json()["analysis_id"],"analysis")
            rows=[]
            for i in range(3):
                rows.append({**self.raw,"signal":{**self.raw["signal"],"id":str(i),"lifecycle":"ACTIVE",
                                                  "confirmed_bar_time":f"2025-01-0{i+1}T00:00:00Z"}})
            SignalStore(self.root/"signals.sqlite").save(self.key,self.slot,"XAUUSD","M15",rows)
            page=api.get("/api/demo/wyckoff/signals?limit=2").json()
            self.assertEqual(len(page["rows"]),2);self.assertEqual(page["next_cursor"],2)
            self.assertEqual(len(api.get("/api/demo/wyckoff/signals?limit=2&cursor=2").json()["rows"]),1)
            self.assertEqual(api.get("/api/demo/wyckoff/signals/1").status_code,200)
            state.write(self.slot,"status",{**self.status,"stream_epoch":2})
            self.assertIsNone(api.get("/api/demo/wyckoff/signal").json())
            state.write(self.slot,"status",{**self.status,"symbol":"EURUSD"})
            self.assertIsNone(api.get("/api/demo/wyckoff/signal").json())
            self.assertEqual(api.get("/api/demo/wyckoff/signals/1").status_code,404)
    def test_sse_signal_update(self):
        class Request:
            async def is_disconnected(self):return False
        async def read():
            response=await main.demo_stream(Request())
            messages=[]
            for _ in range(15):
                msg=await anext(response.body_iterator)
                messages.append(json.loads(msg.removeprefix("data: ").strip()))
                if any(x.get("type")=="signal_update" and x.get("slot")==self.slot for x in messages):break
            await response.body_iterator.aclose()
            return messages
        messages=asyncio.run(read())
        update=next(x for x in messages if x.get("type")=="signal_update" and x.get("slot")==self.slot)
        self.assertEqual(update["data"]["signal"]["direction"],"BUY")
        self.assertNotIn("account_key",update["data"])


    def test_execution_is_separate_and_switches_are_fenced(self):
        from app.signal_api import execution
        self.assertEqual(execution({"armed":False,"positions":1})["mode"],"POSITION_OPEN")
        self.assertEqual(execution({"armed":True,"orders_data":[{}],"trade_ready":True})["mode"],"GUARD_BLOCKED")
        self.assertEqual(execution({"armed":True,"trade_ready":False})["mode"],"GUARD_BLOCKED")
        self.assertEqual(execution({"armed":True,"trade_ready":True,"requested":False})["mode"],"PAUSED")
        self.assertTrue(execution({"armed":True,"trade_ready":True,"requested":True})["entry_allowed"])
        with TestClient(main.app) as api:
            for change in ({"generation":4},{"timeframe":"H1"},{"stream_id":"new"}):
                state.write(self.slot,"status",{**self.status,**change})
                self.assertIsNone(api.get("/api/demo/wyckoff/signal").json())
