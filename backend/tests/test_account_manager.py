import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from app import demo_state as state
from app import demo_worker as worker
from app.account_manager import AccountStore, identity, managed_status
from app.demo_ledger import IntentLedger
from app.quad_worker import connect_saved_demo, SavedLoginRequired
from app.quad_diagnostics import StageError
from app.advanced import IDS

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
import account_switch

class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.patch=patch.object(state,"ROOT",self.root);self.patch.start()
        self.store=AccountStore()
        self.cfg={}
        for i,s in enumerate(IDS):
            folder=self.root/str(i);folder.mkdir()
            exe=folder/"terminal64.exe";exe.write_bytes(b"MZ")
            self.cfg[s]={"login":100+i,"server":"Broker-"+str(i),"terminal_path":str(exe),
                "symbol":"EURUSD","timeframe":"M15","max_drawdown_pct":5,"max_daily_entries":3}
            (self.root/(s+".ledger.json")).write_text(json.dumps({
                "identity":f"Broker-{i}:{100+i}","peak":1100,"day":"2026-01-01",
                "day_start_equity":1000}),encoding="utf-8")
        self.config=self.root/"legacy.json";self.config.write_text(json.dumps(self.cfg),encoding="utf-8")
        self.original=self.config.read_bytes()
    def tearDown(self):
        self.patch.stop();self.tmp.cleanup()
    def migrate(self):
        with patch("app.account_manager.terminal_path",side_effect=lambda p:str(Path(p).resolve())):
            return self.store.migrate(self.config)
    def new_profile(self,d):
        folder=self.root/"new";folder.mkdir(exist_ok=True)
        exe=folder/"terminal64.exe";exe.write_bytes(b"MZ")
        with patch("app.account_manager.terminal_path",side_effect=lambda p:str(Path(p).resolve())):
            tid=self.store.register_terminal(exe)
        return self.store.add("Other Demo",999,"Other-Server",tid,"BTCUSD","H1")
    def test_migration_preserves_config_ledgers_and_backup(self):
        d=self.migrate()
        self.assertEqual(len(d["assignments"]),4)
        self.assertEqual(self.config.read_bytes(),self.original)
        self.assertEqual(next((self.root/"account-backups").glob("*.json")).read_bytes(),self.original)
        ledger=IntentLedger()
        for s,c in self.cfg.items():
            key=identity(c["server"],c["login"])
            self.assertEqual(ledger.risk(s,key,c)["peak"],1100)
            self.assertTrue((self.root/(s+".ledger.json")).exists())
        self.assertEqual(self.migrate()["assignments"],d["assignments"])
    def test_mismatch_fails_closed(self):
        p=self.root/(IDS[0]+".ledger.json")
        p.write_text('{"identity":"wrong","peak":1}',encoding="utf-8")
        with self.assertRaises(RuntimeError):self.migrate()
        self.assertFalse(self.store.path.exists())
        self.assertIn("wrong",p.read_text())
    def test_profiles_uniqueness_generation_and_sanitization(self):
        d=self.migrate();pid=self.new_profile(d)
        current=d["assignments"][IDS[1]]
        with self.assertRaises(RuntimeError):self.store.request(IDS[0],current,0)
        with self.assertRaises(RuntimeError):self.store.request(IDS[0],pid,1)
        r=self.store.request(IDS[0],pid,0)
        with self.assertRaises(RuntimeError):self.store.request(IDS[0],pid,0)
        with self.assertRaises(RuntimeError):self.store.request(IDS[1],pid,0)
        self.assertFalse(managed_status(IDS[0])["connected"])
        for phase in ("VALIDATING_OLD_ACCOUNT","PAUSING","STOPPING_WORKER","CONNECTING_NEW_DEMO","VERIFYING","RELOADING_MARKET","APPLIED"):
            self.store.phase(IDS[0],r["request_id"],phase)
        d=self.store.read()
        self.assertEqual(d["assignments"][IDS[0]],pid)
        self.assertEqual(d["generation"][IDS[0]],1)
        self.assertEqual(d["assignments"][IDS[1]],current)
        public=AccountStore.public(d,pid)
        self.assertNotIn("login",public);self.assertNotIn("path",public)
        self.assertNotIn("Other-Server:999",json.dumps(public))
        with self.assertRaises(RuntimeError):self.store.archive(pid)
    def test_duplicate_terminal_and_archive(self):
        d=self.migrate()
        tid=d["profiles"][d["assignments"][IDS[1]]]["terminal_id"]
        pid=self.store.add("Another",999,"Other",tid,"EURUSD","M15")
        with self.assertRaises(RuntimeError):self.store.request(IDS[0],pid,0)
        with self.assertRaises(RuntimeError):self.store.open_request(pid)
        self.store.archive(pid)
        with self.assertRaises(ValueError):self.store.request(IDS[0],pid,0)
        with self.assertRaises(ValueError):self.store.add("Duplicate",100," broker-0 ",
            d["profiles"][d["assignments"][IDS[0]]]["terminal_id"],"EURUSD","M15")

    def test_edit_preserves_identity_history_and_assignments(self):
        d=self.migrate();slot=IDS[0];pid=d["assignments"][slot];p=d["profiles"][pid]
        args={k:p[k] for k in ("label","server","terminal_id","symbol","timeframe")}
        self.assertEqual(self.store.edit(pid,**{**args,"label":"Renamed"},login=None),pid)
        replacement=self.store.edit(pid,**{**args,"server":"Corrected-Broker"},login=None)
        saved=self.store.read()
        self.assertNotEqual(replacement,pid)
        self.assertEqual(saved["assignments"][slot],pid)
        self.assertEqual(saved["profiles"][pid]["server"],p["server"])
        self.assertEqual(saved["profiles"][replacement]["login"],p["login"])
        with self.assertRaises(ValueError):self.store.edit(pid,**{**args,"server":"Corrected-Broker"},login=None)
        self.store.request(slot,replacement,0)
        with self.assertRaises(RuntimeError):self.store.edit(pid,**args,login=None)
        with self.assertRaises(RuntimeError):self.store.edit(replacement,**{**args,"server":"Corrected-Broker"},login=None)

    def test_edit_account_endpoint_returns_only_public_profile(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app import account_routes
        d=self.migrate();pid=d["assignments"][IDS[0]];p=d["profiles"][pid]
        app=FastAPI();app.include_router(account_routes.router)
        body={k:p[k] for k in ("label","server","terminal_id","symbol","timeframe")}
        with patch.object(account_routes,"native"):
            response=TestClient(app).post(f"/api/demo/accounts/{pid}/edit",json={**body,"server":"Corrected-Broker"})
        self.assertEqual(response.status_code,200)
        public=response.json()
        self.assertNotEqual(public["id"],pid)
        self.assertNotIn("login",public)
        self.assertEqual(self.store.read()["assignments"][IDS[0]],pid)
    def test_risk_and_intents_follow_account_between_slots(self):
        self.migrate();l=IntentLedger();key=identity(" broker-0 ",100)
        risk=l.risk(IDS[1],key,{"max_drawdown_pct":9,"max_daily_entries":9})
        self.assertEqual(risk["peak"],1100)
        self.assertEqual(risk["limits"]["max_drawdown_pct"],5)
        self.assertEqual(risk["limits"]["max_daily_entries"],3)
        uid=l.reserve(IDS[0],key,"bar","EURUSD",1,{})
        l.transition(uid,"RESERVED","SENDING");l.transition(uid,"SENDING","UNKNOWN")
        self.assertTrue(l.outstanding(IDS[1],key))
        with self.assertRaises(RuntimeError):l.reserve(IDS[1],key,"bar2","EURUSD",1,{})
        self.assertEqual(l.count_today(IDS[1],key,0),1)
        l.save_risk(IDS[1],key,{"peak":900,"blocked":True})
        self.assertEqual(l.risk(IDS[0],key,{})["peak"],1100)
        self.assertTrue(l.risk(IDS[0],key,{})["blocked"])
    def test_api_rejects_extra_fields_and_never_echoes_password(self):
        from fastapi.testclient import TestClient
        from app import main
        self.migrate()
        with patch.object(main,"demo_control_enabled",return_value=True),TestClient(main.app) as api:
            h={"origin":"http://localhost:3100","X-Studio-Control":"local-demo"}
            body={"label":"test","login":123,"server":"Server","terminal_id":"bad",
                  "symbol":"EURUSD","timeframe":"M15","password":"secret-test"}
            res=api.post("/api/demo/accounts",json=body,headers=h)
            self.assertEqual(res.status_code,422);self.assertNotIn("secret-test",res.text)
            self.assertEqual(api.post("/api/demo/accounts",json={},headers={}).status_code,422)
            body.pop("password");body["terminal_id"]=next(iter(self.store.read()["terminals"]))
            self.assertEqual(api.post("/api/demo/accounts",json=body,headers={}).status_code,403)
            res=api.post("/api/demo/accounts",json=body,headers=h)
            self.assertEqual(res.status_code,201);self.assertNotIn('"login"',res.text)
            self.assertNotIn("terminal64.exe",api.get("/api/demo/accounts").text)
    def test_login_requires_portable_and_exact_demo(self):
        base={"login":42,"server":"Demo","terminal_path":str(self.root/"terminal64.exe")}
        acct=NS(login=42,server="Demo",trade_mode=0)
        calls=[]
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,account_info=lambda:acct,
              terminal_info=lambda:NS(data_path=str(self.root),connected=True),
              login=lambda *a,**kw:calls.append((a,kw)) or True)
        self.assertIs(connect_saved_demo(mt,base,worker),acct)
        acct.trade_mode=2
        with self.assertRaises(StageError):connect_saved_demo(mt,base,worker)
        self.assertFalse(calls)
        acct.login=43
        with self.assertRaises(StageError):connect_saved_demo(mt,base,worker)
        self.assertFalse(calls)
        acct.trade_mode=0
        mt.login=lambda *a,**kw:False
        with self.assertRaises(SavedLoginRequired):connect_saved_demo(mt,base,worker)
        mt.terminal_info=lambda:NS(data_path=str(self.root/"wrong"),connected=True)
        with self.assertRaises(StageError):connect_saved_demo(mt,base,worker)
    def test_switch_controller_only_restarts_target_and_fences_candidate(self):
        d=self.migrate();pid=self.new_profile(d);slot=IDS[0]
        r=self.store.request(slot,pid,0)
        class Proc:
            def __init__(self):self.dead=False
            def poll(self):return 0 if self.dead else None
        class Sup:
            def __init__(self,root):
                self.state=root;self.processes={s:Proc() for s in IDS};self.records={s:{} for s in IDS}
                self.slot_stops={s:root/(s+".stop") for s in IDS};self.spawns=[]
            def spawn(self,s,candidate=None):
                self.spawns.append((s,candidate));self.processes[s]=Proc()
        sup=Sup(self.root);others=[sup.processes[s] for s in IDS[1:]]
        ctrl=account_switch.SwitchController(sup)
        with patch.object(account_switch,"same_process",return_value=True):
            ctrl.tick()
            self.assertEqual(self.store.pending(slot)["phase"],"VALIDATING_OLD_ACCOUNT")
            from app.account_manager import atomic
            atomic(self.root/(slot+".switch-validation.json"),{"request_id":r["request_id"],"generation":0,"ok":True,"time":time.time()})
            ctrl.tick();ctrl.tick()
            self.assertTrue(sup.slot_stops[slot].exists())
            sup.processes[slot].dead=True;ctrl.tick()
            self.assertEqual(sup.spawns,[(slot,r["request_id"])])
            self.assertEqual(self.store.read()["assignments"][slot],d["assignments"][slot])
            p=self.store.read()["profiles"][pid]
            state.write(slot,"status",{"heartbeat":time.time(),"storage_id":state.storage_id(),"connected":True,
                "demo_verified":True,"connection_state":"CONNECTED_DEMO","switch_request_id":r["request_id"],
                "account_key":identity(p["server"],p["login"]),"stream_id":"new","stream_epoch":2,
                "catalog_state":"ready","account_details":{},"positions_data":[],"orders_data":[]})
            from app import quad_market
            quad_market.write(slot,"catalog",{"account_key":identity(p["server"],p["login"]),"stream_id":"new","stream_epoch":2})
            ctrl.tick();ctrl.tick();ctrl.tick()
        self.assertEqual(self.store.read()["assignments"][slot],pid)
        self.assertEqual([sup.processes[s] for s in IDS[1:]],others)
        self.assertFalse(state.read(slot,"control")["enabled"])
    def test_switch_rejects_nonflat_and_rolls_back_failed_login(self):
        d=self.migrate();pid=self.new_profile(d);slot=IDS[0]
        class Proc:
            dead=False
            def poll(self):return 0 if self.dead else None
        class Sup:
            state=self.root
            def __init__(self):
                self.processes={slot:Proc()};self.records={slot:{}};self.slot_stops={slot:self.state/"stop"};self.spawns=[]
            def spawn(self,s,candidate=None):self.spawns.append(candidate);self.processes[s]=Proc()
        sup=Sup();ctrl=account_switch.SwitchController(sup)
        with patch.object(account_switch,"same_process",return_value=True):
            r=self.store.request(slot,pid,0);ctrl.tick()
            from app.account_manager import atomic
            ack=self.root/(slot+".switch-validation.json")
            atomic(ack,{"request_id":r["request_id"],"generation":0,"ok":False,"time":time.time()})
            ctrl.tick();self.assertEqual(self.store.read()["switches"][slot]["phase"],"REJECTED")
            r=self.store.request(slot,pid,0);ctrl.tick()
            atomic(ack,{"request_id":r["request_id"],"generation":0,"ok":True,"time":time.time()})
            ctrl.tick();ctrl.tick();sup.processes[slot].dead=True;ctrl.tick()
            state.write(slot,"status",{"switch_request_id":r["request_id"],"connection_state":"AUTH_REQUIRED"})
            ctrl.tick();sup.processes[slot].dead=True;ctrl.tick()
            self.assertEqual(self.store.read()["switches"][slot]["phase"],"LOGIN_REQUIRED")
            self.assertEqual(self.store.read()["assignments"][slot],d["assignments"][slot])
            self.assertEqual(sup.spawns,[r["request_id"],None])


    def test_history_is_retained_and_strategy_events_are_account_scoped(self):
        self.migrate()
        l=IntentLedger();key=identity("Broker-0",100)
        l.snapshot(key,[{"ticket":1,"time_msc":1}])
        l.snapshot(key,[{"ticket":2,"time_msc":2}])
        l.event(IDS[0],key,"EURUSD",{"event":"first"},"event-1")
        l.event(IDS[1],key,"EURUSD",{"event":"second"},"event-2")
        self.assertEqual([r["ticket"] for r in l.history(key)["rows"]],[1,2])
        self.assertEqual(l.events(key,IDS[0]),[{"event":"first"}])
        self.assertEqual(len(l.events(key)),2)
        self.assertEqual(l.events(identity("Other",100)),[])
    def test_migration_imports_legacy_history_and_journal(self):
        import hashlib
        key=hashlib.sha256(b"Broker-0:100").hexdigest()
        (self.root/(IDS[0]+".history.json")).write_text(json.dumps({
            "account_key":key,"rows":[{"ticket":1,"time_msc":1}]}),encoding="utf-8")
        (self.root/(IDS[0]+".journal.json")).write_text(json.dumps([{"event":"old"}]),encoding="utf-8")
        self.migrate();l=IntentLedger();key=identity("Broker-0",100)
        self.assertEqual(l.history(key)["rows"][0]["ticket"],1)
        self.assertEqual(l.events(key,IDS[0]),[{"event":"old"}])
    def test_migration_rejects_unverified_history(self):
        (self.root/(IDS[0]+".history.json")).write_text(json.dumps({
            "account_key":"wrong","rows":[]}),encoding="utf-8")
        with self.assertRaises(RuntimeError):self.migrate()
        self.assertFalse(self.store.path.exists())

    def test_switch_validation_rejects_positions_orders_and_unknown_intents(self):
        from app.quad_worker import validate_switch_account
        acct=NS(login=42,server="Demo",trade_mode=0)
        mt=NS(ACCOUNT_TRADE_MODE_DEMO=0,account_info=lambda:acct,
              terminal_info=lambda:NS(data_path=str(self.root),connected=True),
              positions_get=lambda:[],orders_get=lambda:[])
        cfg={"login":42,"server":"Demo","terminal_path":str(self.root/"terminal64.exe")}
        intents=NS(outstanding=lambda *a:[])
        check=lambda:validate_switch_account(mt,cfg,worker,intents,IDS[0],"key",{})
        self.assertTrue(check())
        mt.positions_get=lambda:[object()];self.assertFalse(check())
        mt.positions_get=lambda:None;self.assertFalse(check())
        mt.positions_get=lambda:[];mt.orders_get=lambda:[object()];self.assertFalse(check())
        mt.orders_get=lambda:[];intents.outstanding=lambda *a:[{"status":"UNKNOWN"}];self.assertFalse(check())
        intents.outstanding=lambda *a:[];acct.trade_mode=2;self.assertFalse(check())
    def test_scoped_selection_does_not_reuse_previous_account(self):
        from app import main,quad_market
        d=self.migrate();slot=IDS[0]
        quad_market.write(slot,"selection",{"generation":7,"request_id":"old","account_key":"old","symbol":"OLD"})
        quad_market.write(slot,"active",{"generation":7,"account_key":"old"})
        self.assertEqual(main.scoped_selection(slot)["state"],"default")
        self.assertTrue(main.selection_stable(slot,0))
        self.assertEqual(main.scoped_selection(slot)["generation"],7)
