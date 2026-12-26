import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from app import demo_state as state, quad_market as q
from app.advanced import IDS


def symbol(name="EURUSD.a", path="Forex", base="EUR", profit="USD"):
    return NS(name=name, description="Euro dollar", path=path, currency_base=base,
              currency_profit=profit, digits=5, point=.00001, trade_mode=0,
              visible=False, chart_mode=0, volume_min=.01, volume_max=1,
              volume_step=.01, trade_contract_size=100000)


def bar(t, **kw):
    return {"time":t,"open":1.1,"high":1.2,"low":1.0,"close":1.15,
            "tick_volume":12,"real_volume":0,"spread":1, **kw}


class QuadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.patch=patch.object(state,"ROOT",self.root)
        self.patch.start()
        self.slot=IDS[0]

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_catalog_categories_suffix_and_unlisted(self):
        mt=NS(symbols_get=Mock(return_value=[symbol(),symbol("XAUUSDm","Metals","XAU"),
             symbol("US30","Indices"),symbol("WTI","Energy"),symbol("BTCUSD","Crypto"),
             symbol("AAPL","Stocks"),symbol("OTHER","Misc","ABC","XYZ")]))
        rows=q.catalog(mt)
        self.assertEqual({r["category"] for r in rows},{"Forex","Metals","Indices","Energies","Crypto","Stocks","Other"})
        self.assertIn("EURUSD.a",[r["symbol"] for r in rows])
        self.assertFalse(next(r for r in rows if r["symbol"]=="EURUSD.a")["visible"])
        mt.symbols_get.assert_called_once()
        with self.assertRaises(RuntimeError):q.catalog(NS(symbols_get=lambda:None))

    def test_search_pagination(self):
        rows=q.catalog(NS(symbols_get=lambda:[symbol("EURUSD.a"),symbol("EURUSDm"),symbol("XAU","Metals","XAU")]))
        q.write(self.slot,"catalog",{"symbols":rows,"updated_at":1})
        page=q.list_symbols(self.slot,"eurusd","Forex",1,0)
        self.assertEqual(page["total"],2)
        self.assertEqual(page["next_cursor"],1)
        self.assertIsNone(q.list_symbols(self.slot,"EURUSD","Forex",1,1)["next_cursor"])
        self.assertEqual(q.list_symbols(self.slot,"dollar","Metals")["total"],1)

    def test_rate_validation_and_volume(self):
        r=q.rates([bar(100),bar(160)])
        self.assertEqual(r[0]["time"],100000)
        self.assertEqual(r[0]["tick_volume"],12)
        self.assertEqual(r[0]["real_volume"],0)
        for raw in ([bar(100),bar(100)],[bar(100,high=.5)],[bar(100,close=float("nan"))]):
            with self.assertRaises(RuntimeError):q.rates(raw)

    def test_countdown_requires_adjacent_broker_bars(self):
        for tf,seconds in q.TIMEFRAMES.items():
            if seconds:
                self.assertEqual(q.close_time(tf,{"time":seconds*1000},[{"time":0}]),seconds*2000)
                self.assertIsNone(q.close_time(tf,{"time":seconds*2000},[{"time":0}]))
        self.assertIsNone(q.close_time("D1",{"time":86400000},[{"time":0}]))
        self.assertIsNone(q.close_time("M1",None,[]))

    def test_selection_cas_and_ack_cannot_overwrite_newer(self):
        state.command(self.slot,True)
        a=q.request_selection(self.slot,"EURUSD.a","M5",0)
        old=q.read(self.slot,"selection")
        b=q.request_selection(self.slot,"GBPUSD","H1",a["generation"])
        self.assertFalse(state.read(self.slot,"control")["enabled"])
        self.assertFalse(q.acknowledge(self.slot,old,"applied",account_key="key"))
        with self.assertRaises(RuntimeError):q.request_selection(self.slot,"XAUUSD","M15",0)
        self.assertTrue(q.acknowledge(self.slot,q.read(self.slot,"selection"),"applied",account_key="key"))
        self.assertEqual(q.read(self.slot,"active")["generation"],b["generation"])
        self.assertEqual(q.selection(self.slot)["state"],"applied")

    def test_corrupt_selection_fails_closed(self):
        q.path(self.slot,"selection").write_text("{bad",encoding="utf-8")
        with self.assertRaises(RuntimeError):q.request_selection(self.slot,"X","M1",0)

    def test_risk_profile_is_symbol_specific(self):
        base={"symbol":"EURUSD","volume":.01,"max_drawdown_pct":5}
        self.assertIsNone(q.risk_config(base,"XAUUSD"))
        profile={"verified":True,"volume":.01,"max_spread_points":20,"max_tick_age_sec":10,
                 "stop_points":30,"take_points":40,"fill_mode":"IOC","max_loss_pct":.5,
                 "max_drawdown_pct":99}
        base["risk_profiles"]={"XAUUSD":profile}
        result=q.risk_config(base,"XAUUSD")
        self.assertEqual(result["symbol"],"XAUUSD")
        self.assertEqual(result["max_drawdown_pct"],5)
        self.assertIsNone(q.risk_config(base,"EURUSD"))
        profile["verified"]=False
        self.assertIsNone(q.risk_config(base,"XAUUSD"))

    def test_stream_snapshot_tick_gap_and_revision(self):
        common={"slot":self.slot,"symbol":"XAUUSD","timeframe":"M1","generation":2,"stream_id":"s","chart_revision":10}
        q.write(self.slot,"chart",{**common,"closed_bars":[],"events":[]})
        q.write(self.slot,"market",{**common,"sequence":1})
        msg,key=q.stream_update(self.slot,None)
        self.assertEqual(msg["type"],"snapshot")
        self.assertIsNone(q.stream_update(self.slot,key)[0])
        q.write(self.slot,"market",{**common,"sequence":2})
        msg,key=q.stream_update(self.slot,key)
        self.assertEqual(msg["type"],"tick")
        q.write(self.slot,"market",{**common,"sequence":5})
        msg,key=q.stream_update(self.slot,key)
        self.assertEqual(msg["type"],"snapshot")
        q.write(self.slot,"market",{**common,"sequence":6,"chart_revision":20})
        self.assertIsNone(q.chart_snapshot(self.slot))
        q.write(self.slot,"chart",{**common,"chart_revision":20,"closed_bars":[]})
        self.assertEqual(q.stream_update(self.slot,key)[0]["type"],"snapshot")
        key=q.stream_update(self.slot,key)[1]
        q.write(self.slot,"market",{**common,"chart_revision":20,"sequence":7,"forming_bar":{"time":20,"close":1}})
        msg,key=q.stream_update(self.slot,key)
        self.assertEqual(msg["type"],"forming_bar")
        q.write(self.slot,"chart",{**common,"chart_revision":30,"closed_bars":[{"time":20}]})
        q.write(self.slot,"market",{**common,"chart_revision":30,"sequence":8})
        self.assertEqual(q.stream_update(self.slot,key)[0]["type"],"closed_bar")

    def seed(self,slot=None,**changes):
        slot=slot or self.slot
        now=time.time()
        status={"storage_id":state.storage_id(),"heartbeat":now,"connected":True,"demo_verified":True,
                "runtime_mode":"WINDOWS_MT5_DEMO","source":"mt5_demo","state":"PAUSED",
                "account_key":"a"*64,"login_key":"b"*64,"stream_id":"s","symbol":"EURUSD.a",
                "timeframe":"M5","tick_epoch":now,"positions_data":[],"orders_data":[],
                "reconciliation_required":False,"trade_ready":True,"armed":True,**changes}
        state.write(slot,"status",status)
        q.write(slot,"catalog",{"account_key":"a"*64,"stream_id":"s",
                              "symbols":q.catalog(NS(symbols_get=lambda:[symbol(),symbol("XAUUSDm","Metals","XAU")]))})
        return status

    def test_api_selection_and_local_gate(self):
        from app import main
        from fastapi.testclient import TestClient
        self.seed()
        headers={"origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        body={"symbol":"XAUUSDm","timeframe":"M15","expected_generation":0}
        with patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as api:
            url="/api/demo/"+self.slot
            self.assertEqual(api.get(url+"/symbols?query=xau").json()["total"],1)
            self.assertEqual(api.get(url+"/symbol-info",params={"symbol":"XAUUSD"}).status_code,404)
            self.assertEqual(api.post(url+"/selection",json=body).status_code,403)
            self.assertEqual(api.post(url+"/selection",json={**body,"extra":1},headers=headers).status_code,422)
            self.assertEqual(api.post(url+"/selection",json={**body,"timeframe":"W1"},headers=headers).status_code,422)
            self.assertEqual(api.post(url+"/selection",json=body,headers=headers).status_code,200)
            self.assertEqual(api.post(url+"/selection",json=body,headers=headers).status_code,409)
            self.assertEqual(api.post(url+"/control",json={"enabled":True},headers=headers).status_code,409)
            self.assertEqual(len(api.get("/api/demo/timeframes").json()),7)

    def test_switch_blocked_for_positions_and_unknown(self):
        from app import main
        from fastapi.testclient import TestClient
        headers={"origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        with patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as api:
            for change in ({"positions_data":[{"ticket":1}]},{"orders_data":None},{"reconciliation_required":True}):
                self.seed(**change)
                self.assertEqual(api.post("/api/demo/"+self.slot+"/selection",headers=headers,
                    json={"symbol":"XAUUSDm","timeframe":"M15","expected_generation":0}).status_code,409)

    def test_history_is_scoped_to_account_and_magic(self):
        from app import main
        from fastapi.testclient import TestClient
        self.seed()
        q.write(self.slot,"history",{"account_key":"a"*64,"stream_id":"s","strategy_magic":7,
            "rows":[{"ticket":1,"symbol":"EURUSD.a","magic":7,"time_msc":1},
                    {"ticket":2,"symbol":"XAUUSDm","magic":8,"time_msc":2}]})
        with TestClient(main.app) as api:
            url="/api/demo/"+self.slot+"/broker-history"
            self.assertEqual(api.get(url).json()["total"],2)
            self.assertEqual(api.get(url+"?scope=strategy").json()["total"],1)
            self.assertEqual(api.get(url+"?symbol=XAUUSDm").json()["rows"][0]["ticket"],2)
            self.seed(stream_id="other")
            self.assertEqual(api.get(url).status_code,503)

    def test_four_slot_state_is_independent(self):
        for i,slot in enumerate(IDS):
            q.request_selection(slot,"SYM"+str(i),"M1",0)
        self.assertEqual([q.selection(s)["symbol"] for s in IDS],["SYM0","SYM1","SYM2","SYM3"])

    def test_worker_switch_reads_closed_only_and_never_sends(self):
        from app import quad_worker as worker, demo_worker as w
        now=int(time.time())//3600*3600
        raw=[bar(now-3600*(80-i)) for i in range(80)]
        forming=bar(now)
        account=NS(trade_mode=0,login=1,server="demo",equity=10000.,balance=10000.,
                   margin_free=1000.,trade_allowed=True,trade_expert=True,currency="USD",profit=0.)
        info=NS(**{**vars(symbol()),"filling_mode":2,"trade_exemode":2,"trade_stops_level":1})
        tick=NS(bid=1.1,ask=1.1001,last=0.,time_msc=int(time.time()*1000))
        calls=[]
        def copy(sym,tf,start,count):
            calls.append((sym,start,count))
            return [forming] if start==0 else raw
        send=Mock(side_effect=AssertionError("No broker sends"))
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,TIMEFRAME_H1=1,TIMEFRAME_M15=2,initialize=lambda **kw:True,
              terminal_info=lambda:NS(data_path=str(self.root)),account_info=lambda:account,
              symbols_get=lambda:[symbol(),symbol("XAUUSDm","Metals","XAU")],symbol_select=lambda *a:True,
              symbol_info=lambda *a:info,symbol_info_tick=lambda *a:tick,copy_rates_from_pos=copy,
              positions_get=lambda:[],orders_get=lambda:[],history_deals_get=lambda *a:[],
              shutdown=Mock(),order_send=send)
        cfg={"terminal_path":str(self.root/"terminal64.exe"),"login":1,"server":"demo",
             "symbol":"EURUSD.a","timeframe":"H1","magic":123,"max_tick_age_sec":10,"max_drawdown_pct":5}
        step=[0]
        snapshots=[]
        original_write=state.write
        def capture(slot,kind,value):
            if kind=="status":snapshots.append(value)
            return original_write(slot,kind,value)
        def sleep(_):
            step[0]+=1
            if step[0]==2:q.request_selection(self.slot,"XAUUSDm","M15",0)
            if step[0]==4:raise KeyboardInterrupt
        with patch.dict("sys.modules",{"MetaTrader5":mt}),patch.object(w,"analyze",return_value=([0]*80,[])) as analyze, \
             patch.object(state,"write",side_effect=capture),patch.object(worker.time,"sleep",side_effect=sleep):
            with self.assertRaises(KeyboardInterrupt):worker.run(self.slot,cfg,False)
        self.assertEqual(analyze.call_count,2)
        self.assertTrue(any((v.get("risk") or {}).get("blocked_reason") for v in snapshots))
        self.assertEqual(q.selection(self.slot)["state"],"applied")
        self.assertEqual(q.read(self.slot,"chart")["symbol"],"XAUUSDm")
        self.assertTrue(any(start==0 for _,start,_ in calls))
        self.assertTrue(any(start==1 for _,start,_ in calls))
        send.assert_not_called()
        self.assertFalse(state.read(self.slot,"control")["enabled"])


if __name__=="__main__":unittest.main()
