import ast
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import demo_state as state, quad_market as market, main
from app.account_manager import AccountStore, account_mode, profile_key, managed_status
from app.advanced import IDS
from app.real_market_worker import RealMarketReader, ReadOnlySessionError, run
from app.signal_api import execution

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
import launcher_core


class FakeMT:
    ACCOUNT_TRADE_MODE_REAL=2
    ACCOUNT_TRADE_MODE_DEMO=0
    TIMEFRAME_H1=60

    def __init__(self,folder):
        self.folder=folder
        self.account=NS(login=123,server="Live-Test",trade_mode=2,trade_allowed=False,
            balance=1000,equity=1012.5,profit=12.5,margin=20,margin_free=992.5,margin_level=5062.5,
            leverage=100,currency="USD")
        self.calls=[]
        self.tick_reads=0
        self.info=NS(name="BTCUSD",description="Bitcoin",path="Crypto\\BTCUSD",point=.01,digits=2,
            trade_mode=1,visible=True,chart_mode=0,currency_base="BTC",currency_profit="USD",
            volume_min=.01,volume_max=1,volume_step=.01,trade_contract_size=1)

    def initialize(self,**kw):self.calls.append(("initialize",kw));return True
    def shutdown(self):self.calls.append(("shutdown",))
    def terminal_info(self):return NS(connected=True,data_path=str(self.folder))
    def account_info(self):return self.account
    def symbols_get(self):return [self.info]
    def symbol_info(self,s):return self.info if s=="BTCUSD" else None
    def symbol_select(self,s,enable):return s=="BTCUSD" and enable
    def symbol_info_tick(self,s):
        self.tick_reads+=1
        return NS(bid=100,ask=101,last=100,time_msc=int(time.time()*1000))
    def copy_rates_from_pos(self,s,tf,start,count):
        opening=int(time.time()//3600)*3600
        times=[opening] if start==0 else [opening-3600*i for i in range(count,0,-1)]
        return [{"time":t,"open":100,"high":102,"low":98,"close":100,"tick_volume":100,
                 "real_volume":0,"spread":2} for t in times]
    def positions_get(self):
        return [NS(ticket=17,symbol="BTCUSD",type=0,volume=.1,price_open=100,price_current=112.5,
                   sl=90,tp=120,profit=12.5,swap=-.1,time=1700000000,comment="private")]
    def orders_get(self):
        return [NS(ticket=18,symbol="BTCUSD",type=2,volume_initial=.1,volume_current=.1,
                   price_open=95,price_current=100,sl=90,tp=110,time_setup=1700000000)]
    def last_error(self):return (0,"")
    def __getattr__(self,name):
        if name in ("login","order_send","order_check","positions_get","orders_get","history_deals_get"):
            raise AssertionError("Forbidden SDK capability: "+name)
        raise AttributeError(name)


class RealMarketTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.patch=patch.object(state,"ROOT",self.root);self.patch.start()
        self.store=AccountStore()
        self.profiles={}
        self.terminals={}
        self.assignments={}
        for i,slot in enumerate(IDS):
            pid="p"+str(i);tid="t"+str(i)
            self.terminals[tid]={"id":tid,"label":tid,"path":str(self.root/tid/"terminal64.exe")}
            self.profiles[pid]={"id":pid,"label":pid,"login":100+i,"server":"Demo-"+str(i),
                "terminal_id":tid,"symbol":"EURUSD","timeframe":"H1"}
            self.assignments[slot]=pid
        self.real={"id":"real","label":"Crypto feed","login":123,"server":"Live-Test",
                   "terminal_id":"tr","symbol":"BTCUSD","timeframe":"H1","account_mode":"REAL_READ_ONLY"}
        self.terminals["tr"]={"id":"tr","label":"tr","path":str(self.root/"tr"/"terminal64.exe")}
        self.profiles["real"]=self.real
        self.store.path.write_text(json.dumps({"version":1,"profiles":self.profiles,"terminals":self.terminals,
            "assignments":self.assignments,"generation":dict.fromkeys(IDS,0),"switches":{},"opens":{}}))
        self.mt=FakeMT(self.root/"tr")

    def tearDown(self):
        self.patch.stop();self.tmp.cleanup()

    def test_legacy_defaults_and_separate_scope(self):
        self.assertEqual(self.store.read()["profiles"]["p0"]["account_mode"],"DEMO")
        self.assertEqual(account_mode(self.real).value,"REAL_READ_ONLY")
        self.assertNotEqual(profile_key(self.real),profile_key({**self.real,"id":"other"}))
        self.assertNotEqual(profile_key(self.real),profile_key({**self.real,"account_mode":"DEMO"}))
        self.assertEqual(launcher_core.worker_module("REAL_READ_ONLY"),"app.real_market_worker")
        self.assertEqual(launcher_core.worker_module("DEMO"),"app.demo_worker")
        with self.assertRaises(ValueError):launcher_core.worker_module("UNKNOWN")
        d=self.store.read()
        self.store.update(lambda x:x["assignments"].update({IDS[0]:"real"}))
        sup=launcher_core.Supervisor();sup.state=self.root;sup.python=sys.executable
        argv,_=sup.argv(IDS[0])
        self.assertIn("app.real_market_worker",argv)
        self.assertNotIn("--arm-demo",argv)

    def test_reader_checks_identity_portable_mode_and_permission(self):
        reader=RealMarketReader(self.mt,self.real,self.root/"tr"/"terminal64.exe")
        self.assertTrue(reader.connect())
        self.assertEqual(self.mt.calls[0][1],{"path":str(self.root/"tr"/"terminal64.exe"),"timeout":10000,"portable":True})
        for field,value in (("login",999),("server","wrong"),("trade_mode",0),("trade_allowed",True),("trade_allowed",None)):
            old=getattr(self.mt.account,field);setattr(self.mt.account,field,value)
            with self.assertRaises(ReadOnlySessionError):reader.read_tick("BTCUSD")
            setattr(self.mt.account,field,old)
        with self.assertRaises(ReadOnlySessionError):
            RealMarketReader(self.mt,self.real,self.root/"wrong"/"terminal64.exe").verify_session()
        self.assertEqual(self.mt.tick_reads,0)

    def test_worker_publishes_only_verified_market_and_analysis(self):
        saved=[]
        original=state.write
        def capture(slot,kind,data):
            if kind=="status":saved.append(dict(data))
            return original(slot,kind,data)
        with patch("app.real_market_worker.terminal_path",side_effect=lambda p:str(p)), \
             patch("app.real_market_worker.stop_requested",side_effect=lambda:self.mt.tick_reads>=1), \
             patch.object(state,"write",side_effect=capture):
            run(IDS[0],self.real,self.store,mt=self.mt)
        self.assertTrue(any(v["market_data_verified"] and not v["demo_verified"] for v in saved))
        self.assertTrue(all(not v["armed"] and not v["trade_ready"] and not v["entry_allowed"] for v in saved))
        ready=next(v for v in saved if v.get("portfolio_state")=="READY")
        self.assertEqual(ready["floating_pnl"],12.5)
        self.assertEqual(ready["positions_data"][0]["profit"],12.5)
        self.assertEqual(ready["positions_data"][0]["side"],"BUY")
        self.assertEqual(ready["orders_data"][0]["side"],"BUY LIMIT")
        self.assertNotIn("comment",ready["positions_data"][0])
        self.assertNotIn("login",ready["account_details"])
        chart=market.chart_snapshot(IDS[0])
        self.assertEqual(chart["symbol"],"BTCUSD")
        self.assertEqual(len(chart["closed_bars"]),300)
        self.assertEqual(market.read(IDS[0],"catalog")["symbols"][0]["symbol"],"BTCUSD")
        self.assertEqual(market.read(IDS[0],"insight")["signal"]["direction"],"WAIT")
        self.assertFalse((self.root/"intents.sqlite").exists())
        self.assertEqual(market.read(IDS[0],"real-verification")["reason_code"],"VERIFIED")
        self.assertTrue(market.read(IDS[0],"real-verification")["checks"]["trade_allowed_false"])
        self.assertTrue((self.root/"signals-real.sqlite").exists())
        self.assertFalse((self.root/"signals.sqlite").exists())

    def test_portfolio_never_publishes_after_identity_changes(self):
        reader=RealMarketReader(self.mt,self.real,self.root/"tr"/"terminal64.exe")
        reader.connect()
        original=self.mt.positions_get
        def change_account():
            rows=original()
            self.mt.account.login=999
            return rows
        with patch.object(self.mt,"positions_get",side_effect=change_account):
            with self.assertRaises(ReadOnlySessionError) as err:reader.read_portfolio()
        self.assertEqual(err.exception.code,"ACCOUNT_MISMATCH")

    def test_portfolio_unavailable_is_not_an_empty_account(self):
        reader=RealMarketReader(self.mt,self.real,self.root/"tr"/"terminal64.exe")
        reader.connect()
        from app.quad_diagnostics import StageError
        with patch.object(self.mt,"positions_get",return_value=None):
            with self.assertRaises(StageError):reader.read_portfolio()
        with patch.object(self.mt,"positions_get",return_value=[]),patch.object(self.mt,"orders_get",return_value=[]):
            result=reader.read_portfolio()
        self.assertEqual(result["positions_data"],[])
        self.assertEqual(result["orders_data"],[])

    def test_permission_change_stops_publication(self):
        reader=RealMarketReader(self.mt,self.real,self.root/"tr"/"terminal64.exe")
        reader.connect()
        self.mt.account.trade_allowed=True
        with self.assertRaises(ReadOnlySessionError):reader.get_symbols()
        with self.assertRaises(ReadOnlySessionError):reader.select_symbol("BTCUSD")
        with self.assertRaises(ReadOnlySessionError):reader.read_bars("BTCUSD",60,1,300)

    def test_api_gates_and_catalog_isolation(self):
        slot=IDS[0]
        self.store.update(lambda d:d["assignments"].update({slot:"real"}))
        key=profile_key(self.real)
        raw={"heartbeat":time.time(),"storage_id":state.storage_id(),"connected":True,
             "account_mode":"REAL_READ_ONLY","account_verified":True,"market_data_verified":True,
             "market_connected":True,"demo_verified":False,"account_key":key,"configured_key":key,
             "stream_id":"real-stream","stream_epoch":1,"generation":0,"symbol":"BTCUSD","timeframe":"H1",
             "market_state":"LIVE","tick_epoch":time.time(),"armed":True,"trade_ready":True,
             "balance":999,"positions_data":[{"secret":"private"}]}
        state.write(slot,"status",raw)
        market.write(slot,"catalog",{"account_key":key,"stream_id":"real-stream","stream_epoch":1,
                                     "updated_at":time.time(),"symbols":[{"symbol":"BTCUSD","description":"Bitcoin","category":"Crypto"}]})
        view=managed_status(slot,include_private=True)
        self.assertTrue(view["connected"]);self.assertFalse(view["demo_verified"])
        self.assertFalse(view["armed"]);self.assertNotIn("balance",view);self.assertNotIn("positions_data",view)
        self.assertFalse(main.can_start(view))
        self.assertEqual(execution(view)["mode"],"READ_ONLY")
        headers={"origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        with patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as api:
            self.assertEqual(api.post("/api/demo/"+slot+"/control",json={"enabled":True},headers=headers).status_code,403)
            self.assertEqual(api.post("/api/demo/all/control",json={"enabled":True},headers=headers).status_code,403)
            self.assertEqual(api.post("/api/demo/all/control",json={"enabled":False},headers=headers).status_code,200)
            self.assertEqual(api.get("/api/demo/"+slot+"/symbols?query=BTCUSD").json()["total"],1)
            self.assertEqual(api.get("/api/demo/"+IDS[1]+"/symbols?query=BTCUSD").json()["total"],0)
            self.assertEqual(api.get("/api/demo/"+slot+"/broker-history").status_code,403)
            self.assertEqual(api.get("/api/demo/"+slot+"/intents").status_code,403)
            market.write(slot,"catalog",{"account_key":"different","stream_id":"real-stream","stream_epoch":1,
                                         "updated_at":time.time(),"symbols":[]})
            self.assertEqual(api.get("/api/demo/"+slot+"/symbol-info?symbol=BTCUSD").status_code,409)

    def test_real_worker_has_no_execution_imports_or_calls(self):
        path=Path(__file__).resolve().parents[1]/"app"/"real_market_worker.py"
        tree=ast.parse(path.read_text())
        names={n.func.attr for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)}
        self.assertFalse(names.intersection({"order_send","order_check","login","history_deals_get","attempt_open"}))
        imports=[n.module or "" for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)]
        self.assertFalse(any("demo_worker" in m or "quad_worker" in m or "demo_ledger" in m for m in imports))


    def test_permission_change_during_read_stops_before_chart_publish(self):
        original=self.mt.symbol_info_tick
        def revoke(symbol):
            tick=original(symbol)
            self.mt.account.trade_allowed=True
            return tick
        statuses=[]
        write=state.write
        def capture(slot,kind,data):
            if kind=="status":statuses.append(dict(data))
            return write(slot,kind,data)
        with patch("app.real_market_worker.terminal_path",side_effect=lambda p:str(p)), \
             patch("app.real_market_worker.stop_requested",side_effect=lambda:self.mt.tick_reads>=1), \
             patch.object(self.mt,"symbol_info_tick",side_effect=revoke),patch.object(state,"write",side_effect=capture):
            run(IDS[0],self.real,self.store,mt=self.mt)
        self.assertIsNone(market.read(IDS[0],"chart"))
        self.assertTrue(any(v.get("reason")=="INVESTOR_READ_ONLY_REQUIRED" and not v["connected"] for v in statuses))
        evidence=market.read(IDS[0],"real-verification")
        self.assertEqual(evidence["reason_code"],"INVESTOR_READ_ONLY_REQUIRED")
        self.assertFalse(evidence["checks"]["trade_allowed_false"])

    def test_switch_away_from_mismatched_read_only_session(self):
        import account_switch
        from app.account_manager import profile_key
        slot=IDS[0]
        def setup(d):
            d["assignments"][slot]="real"
            d["profiles"]["p0"]["terminal_id"]="tr"
        self.store.update(setup)
        class Proc:
            def poll(self):return None
        class Sup:
            state=self.root
            processes={slot:Proc()}
            records={slot:{}}
        ctrl=account_switch.SwitchController(Sup())
        req=self.store.request(slot,"p0",0)
        snap={"heartbeat":time.time(),"storage_id":state.storage_id(),"armed":False,
              "connected":False,"state":"BLOCKED",
              "account_mode":"REAL_READ_ONLY","configured_key":profile_key(self.real),
              "connection_state":"ACCOUNT_MISMATCH"}
        with patch.object(account_switch,"same_process",return_value=True):
            state.write(slot,"status",snap)
            self.assertTrue(ctrl.can_release_read_only_session(slot,req))
            for change in ({"armed":True},{"heartbeat":0},{"configured_key":"wrong"},
                           {"account_mode":"DEMO"},{"connection_state":"PORTABLE_MISMATCH"}):
                state.write(slot,"status",{**snap,**change})
                self.assertFalse(ctrl.can_release_read_only_session(slot,req))
            state.write(slot,"status",snap)
            ctrl.tick();ctrl.tick()
        self.assertEqual(self.store.pending(slot)["phase"],"PAUSING")
        self.assertEqual(self.store.read()["assignments"][slot],"real")

    def test_switch_real_then_demo_uses_verified_profile_and_preserves_assignment(self):
        import account_switch
        slot=IDS[0]
        class Proc:
            dead=False
            def poll(self):return 0 if self.dead else None
        class Sup:
            state=self.root
            def __init__(self):
                self.processes={slot:Proc()};self.records={slot:{}}
                self.slot_stops={slot:self.state/"stop"};self.spawns=[]
            def spawn(self,s,candidate=None):
                self.spawns.append(candidate);self.processes[s]=Proc()
        sup=Sup();ctrl=account_switch.SwitchController(sup)
        with patch.object(account_switch,"same_process",return_value=True):
            for pid in ("real","p0"):
                gen=self.store.read()["generation"][slot]
                req=self.store.request(slot,pid,gen)
                ctrl.tick()
                from app.account_manager import atomic
                atomic(self.root/(slot+".switch-validation.json"),
                       {"request_id":req["request_id"],"generation":gen,"ok":True,"time":time.time()})
                ctrl.tick();ctrl.tick();sup.processes[slot].dead=True;ctrl.tick()
                phase=self.store.pending(slot)["phase"]
                self.assertEqual(phase,"CONNECTING_NEW_PROFILE" if pid=="real" else "CONNECTING_NEW_DEMO")
                profile=self.store.read()["profiles"][pid]
                sup2=launcher_core.Supervisor();sup2.state=self.root;sup2.python=sys.executable
                argv,_=sup2.argv(slot,req["request_id"])
                self.assertIn("app.real_market_worker" if pid=="real" else "app.demo_worker",argv)
                real=pid=="real";key=profile_key(profile)
                state.write(slot,"status",{"heartbeat":time.time(),"storage_id":state.storage_id(),
                    "switch_request_id":req["request_id"],"connected":True,"account_key":key,
                    "connection_state":"CONNECTED_MARKET_DATA" if real else "CONNECTED_DEMO",
                    "demo_verified":not real,"market_data_verified":real,"market_connected":real,
                    "catalog_state":"ready","stream_id":"candidate","stream_epoch":2,
                    **({} if real else {"account_details":{},"positions_data":[],"orders_data":[]})})
                market.write(slot,"catalog",{"account_key":key,"stream_id":"candidate","stream_epoch":2,
                                             "updated_at":time.time(),"symbols":[]})
                ctrl.tick();ctrl.tick();ctrl.tick()
                self.assertEqual(self.store.read()["assignments"][slot],pid)
                self.assertFalse(state.read(slot,"control")["enabled"])
        self.assertEqual(self.store.read()["generation"][slot],2)

    def test_market_selection_and_insight_are_fenced_to_profile(self):
        slot=IDS[0];key=profile_key(self.real)
        self.store.update(lambda d:d["assignments"].update({slot:"real"}))
        raw={"heartbeat":time.time(),"storage_id":state.storage_id(),"connected":True,
             "account_mode":"REAL_READ_ONLY","account_verified":True,"market_data_verified":True,
             "market_connected":True,"demo_verified":False,"account_key":key,"configured_key":key,
             "stream_id":"real-stream","stream_epoch":1,"generation":0,"symbol":"BTCUSD","timeframe":"H1",
             "market_state":"LIVE","tick_epoch":time.time(),"last_bar":"2025-01-01T00:00:00Z"}
        state.write(slot,"status",raw)
        market.write(slot,"catalog",{"account_key":key,"stream_id":"real-stream","stream_epoch":1,
            "updated_at":time.time(),"symbols":[{"symbol":"BTCUSD","description":"Bitcoin","category":"Crypto"}]})
        market.write(slot,"active",{"account_key":key,"symbol":"BTCUSD","timeframe":"H1","generation":0})
        market.write(slot,"insight",{"account_key":key,"stream_id":"real-stream","stream_epoch":1,
            "generation":0,"symbol":"BTCUSD","timeframe":"H1","bar_time":raw["last_bar"],
            "signal":{"direction":"BUY","lifecycle":"NEW"},"insight":{"summary":"Test"}})
        headers={"origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
        with patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as api:
            sig=api.get("/api/demo/"+slot+"/signal").json()
            self.assertEqual(sig["execution"]["mode"],"READ_ONLY")
            self.assertFalse(sig["execution"]["entry_allowed"])
            r=api.post("/api/demo/"+slot+"/selection",headers=headers,
                       json={"symbol":"BTCUSD","timeframe":"M15","expected_generation":0})
            self.assertEqual(r.status_code,200)
            self.store.update(lambda d:d["assignments"].update({slot:"p0"}))
            self.assertIsNone(api.get("/api/demo/"+slot+"/signal").json())
            self.assertEqual(api.get("/api/demo/"+slot+"/symbols?query=BTCUSD").json()["total"],0)

    def test_migration_persists_demo_defaults_without_changing_assignments(self):
        before=json.loads(self.store.path.read_text())
        after=self.store.migrate(self.root/"unused.json")
        self.assertEqual(before["assignments"],after["assignments"])
        stored=json.loads(self.store.path.read_text())
        self.assertTrue(all(stored["profiles"]["p"+str(i)]["account_mode"]=="DEMO" for i in range(4)))
        self.assertEqual(stored["profiles"]["real"]["account_mode"],"REAL_READ_ONLY")

    def test_stale_other_profile_is_never_exposed(self):
        slot=IDS[0]
        self.store.update(lambda d:d["assignments"].update({slot:"real"}))
        state.write(slot,"status",{"heartbeat":time.time()-100,"storage_id":state.storage_id(),
            "connected":True,"demo_verified":True,"configured_key":"old","account_key":"old",
            "balance":999,"candles":[{"close":123}],"events":[{"kind":"old"}]})
        view=managed_status(slot)
        self.assertFalse(view["connected"])
        self.assertEqual(view["state"],"PROFILE_MISMATCH")
        for field in ("balance","candles","events"):self.assertNotIn(field,view)

    def test_snapshot_is_hidden_as_soon_as_switch_is_requested(self):
        slot=IDS[0]
        view={"connected":True,"stream_id":"old","stream_epoch":1,"generation":0}
        message={"stream_id":"old","stream_epoch":1,"generation":0,"tick":{}}
        self.assertIsNotNone(main.public_snapshot(slot,message,view))
        self.store.request(slot,"real",0)
        self.assertIsNone(main.public_snapshot(slot,message,view))

    def test_profile_mode_persists_and_unassigned_profile_can_be_corrected(self):
        pid=self.store.add("Live",999,"Live-Server","tr","BTCUSD","H1","REAL_READ_ONLY")
        self.assertEqual(self.store.read()["profiles"][pid]["account_mode"],"REAL_READ_ONLY")
        old=self.store.add("Mislabelled",998,"Other-Live","tr","BTCUSD","H1")
        self.assertEqual(self.store.read()["profiles"][old]["account_mode"],"DEMO")
        self.assertEqual(self.store.mark_real_read_only(old)["account_mode"],"REAL_READ_ONLY")
        with self.assertRaises(RuntimeError):self.store.mark_real_read_only("p0")
        self.store.request(IDS[0],pid,0)
        with self.assertRaises(RuntimeError):self.store.mark_real_read_only(pid)

    def test_same_terminal_real_handoff_waits_for_manual_investor_login(self):
        import account_switch
        slot=IDS[0]
        self.store.update(lambda d:d["profiles"]["real"].update(terminal_id="t0"))
        req=self.store.request(slot,"real",0)
        for phase in ("VALIDATING_OLD_ACCOUNT","PAUSING","STOPPING_WORKER","CONNECTING_NEW_PROFILE"):
            req=self.store.phase(slot,req["request_id"],phase)
        state.write(slot,"status",{"switch_request_id":req["request_id"],"connection_state":"ACCOUNT_MISMATCH"})
        proc=NS(poll=lambda:None)
        ctrl=account_switch.SwitchController(NS(state=self.root,processes={slot:proc}))
        for connection,reason in (("ACCOUNT_MISMATCH","ACCOUNT_MISMATCH"),
                ("AUTH_REQUIRED","LOGIN_REQUIRED"),("MARKET_DATA_BLOCKED","INVESTOR_READ_ONLY_REQUIRED"),
                ("MARKET_DATA_BLOCKED","BROKER_DISCONNECTED")):
            state.write(slot,"status",{"switch_request_id":req["request_id"],
                        "connection_state":connection,"reason":reason,"connected":False})
            ctrl.advance(slot,req,{"since":time.monotonic(),"mode":"normal"})
            self.assertEqual(self.store.pending(slot)["phase"],"CONNECTING_NEW_PROFILE")
        state.write(slot,"status",{"switch_request_id":req["request_id"],
                    "connection_state":"MARKET_DATA_BLOCKED","reason":"INVESTOR_READ_ONLY_REQUIRED"})
        ctrl.advance(slot,req,{"since":time.monotonic()-91,"mode":"normal"})
        failure=self.store.read()["switches"][slot]
        self.assertEqual(failure["phase"],"LOGIN_REQUIRED")
        self.assertEqual(failure["failed_phase"],"CONNECTING_NEW_PROFILE")
        self.assertEqual(failure["error_code"],"INVESTOR_READ_ONLY_REQUIRED")
        self.assertEqual(failure["worker_reason"],"INVESTOR_READ_ONLY_REQUIRED")
        self.assertTrue(failure["worker_snapshot"]["request_matches"])
        self.assertEqual(failure["timeline"][-1]["phase"],"LOGIN_REQUIRED")
        self.assertEqual(self.store.read()["assignments"][slot],"p0")

    def test_candidate_verification_distinguishes_login_and_server_without_identity(self):
        reader=RealMarketReader(self.mt,self.real,self.root/"tr"/"terminal64.exe")
        self.mt.account.login=999
        with self.assertRaises(ReadOnlySessionError) as err:reader.verify_session()
        self.assertEqual(err.exception.code,"ACCOUNT_MISMATCH")
        self.assertFalse(err.exception.checks["login_matches"])
        self.assertTrue(err.exception.checks["server_matches"])
        self.mt.account.login=123;self.mt.account.server="Other"
        with self.assertRaises(ReadOnlySessionError) as err:reader.verify_session()
        self.assertTrue(err.exception.checks["login_matches"])
        self.assertFalse(err.exception.checks["server_matches"])
        self.assertTrue(all(v is None or isinstance(v,bool) for v in err.exception.checks.values()))

    def test_diagnostic_mode_never_calls_saved_demo_login(self):
        from app.quad_worker import connect_saved_demo, SavedLoginRequired
        mt=NS(account_info=lambda:NS(login=999,server="Other",trade_mode=0),
              ACCOUNT_TRADE_MODE_REAL=2,ACCOUNT_TRADE_MODE_DEMO=0,
              login=lambda *a,**kw:self.fail("Unexpected login"))
        w=NS(verify_portable=lambda *a:None)
        with patch.dict("os.environ",{"STUDIO_NO_AUTO_LOGIN":"1"}):
            with self.assertRaises(SavedLoginRequired):
                connect_saved_demo(mt,{"login":123,"server":"Demo"},w)

    def test_real_cli_rejects_arm_flag(self):
        import subprocess
        result=subprocess.run([sys.executable,"-m","app.real_market_worker","--slot",IDS[0],
            "--config","unused","--profile-store",str(self.root),"--arm-demo"],
            cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("unrecognized arguments",result.stderr)
