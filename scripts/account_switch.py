"""Advance one slot at a time under the Windows supervisor. No MT5 SDK calls."""
import json
import os
import subprocess
import time
from pathlib import Path

from app.account_manager import AccountStore, FINAL, identity, terminal_path
from app.demo_ledger import IntentLedger
from app import demo_state as state
from app.process_lock import same_process, terminal_process_running

class SwitchController:
    def __init__(self, supervisor):
        self.sup = supervisor
        self.store = AccountStore(supervisor.state)
        self.jobs = {}

    def recover(self):
        # A previous supervisor cannot safely resume a partially connected candidate.
        for slot, r in self.store.read()["switches"].items():
            if r["phase"] not in FINAL:
                self.store.phase(slot, r["request_id"], "REJECTED")
        for rid, r in self.store.read()["opens"].items():
            if r["phase"] == "REQUESTED": self.store.finish_open(rid, "EXPIRED")

    def tick(self):
        self.open_terminals()
        d = self.store.read()
        for slot, r in d["switches"].items():
            if r["phase"] in FINAL: continue
            job = self.jobs.setdefault(slot, {"id":r["request_id"], "since":time.monotonic(), "mode":"normal"})
            if job["id"] != r["request_id"]: continue
            try: self.advance(slot, r, job)
            except Exception:
                self.fail(slot, r, job, "REJECTED")
        for slot in list(self.jobs):
            if self.store.read()["switches"].get(slot, {}).get("phase") in FINAL:
                self.jobs.pop(slot, None)

    def phase(self, slot, r, phase, job):
        self.store.phase(slot, r["request_id"], phase)
        job["since"] = time.monotonic()

    def stop_slot(self, slot):
        p = self.sup.processes.get(slot)
        if p and p.poll() is None:
            if not same_process(self.sup.records.get(slot, {})): raise RuntimeError("Unverified worker")
            self.sup.slot_stops[slot].touch()

    def released(self, slot):
        p = self.sup.processes.get(slot)
        if p and p.poll() is None: return False
        if (self.sup.state / (slot+".lock")).exists():
            from app.demo_worker import worker_lock
            try:
                with worker_lock(slot): pass
            except (OSError, RuntimeError): return False
        return True

    def fail(self, slot, r, job, result, reason="SWITCH_REJECTED"):
        if job["mode"] == "rollback": return
        if job.get("stopping"):
            self.stop_slot(slot)
            job.update(mode="rollback", result=result, reason=reason, since=time.monotonic())
        else:
            self.store.phase(slot, r["request_id"], result, reason)
            self.jobs.pop(slot, None)

    def advance(self, slot, r, job):
        rid = r["request_id"]
        age = time.monotonic()-job["since"]
        if job["mode"] == "rollback":
            if self.released(slot):
                self.sup.spawn(slot)
                self.store.phase(slot, rid, job["result"], job["reason"])
                self.jobs.pop(slot, None)
            elif age>30 and r["phase"]!="RECOVERY_REQUIRED":
                self.store.phase(slot,rid,"RECOVERY_REQUIRED","WORKER_STOP_TIMEOUT")
            # Never start a second worker while a previous lock is held.
            return
        phase = r["phase"]
        if phase == "REQUESTED":
            p = self.sup.processes.get(slot)
            if not p or p.poll() is not None or not same_process(self.sup.records.get(slot, {})):
                self.fail(slot,r,job,"REJECTED"); return
            d = self.store.read()
            p = d["profiles"][r["profile_id"]]
            ledger = IntentLedger(self.sup.state/"intents.sqlite")
            if ledger.outstanding(slot, identity(p["server"],p["login"])):
                self.fail(slot,r,job,"REJECTED"); return
            state.command(slot, False)
            self.phase(slot,r,"VALIDATING_OLD_ACCOUNT",job)
        elif phase == "VALIDATING_OLD_ACCOUNT":
            ack = self.sup.state/(slot+".switch-validation.json")
            try: a=json.loads(ack.read_text(encoding="utf-8"))
            except (OSError,ValueError): a={}
            if a.get("request_id")==rid and a.get("generation")==r["generation"] and time.time()-a.get("time",0)<10:
                if not a.get("ok"): self.fail(slot,r,job,"REJECTED","OLD_ACCOUNT_NOT_FLAT_OR_UNVERIFIED"); return
                self.phase(slot,r,"PAUSING",job)
            elif age>25: self.fail(slot,r,job,"REJECTED")
        elif phase == "PAUSING":
            state.command(slot, False)
            self.stop_slot(slot); job["stopping"]=True
            self.phase(slot,r,"STOPPING_WORKER",job)
        elif phase == "STOPPING_WORKER":
            if self.released(slot):
                self.phase(slot,r,"CONNECTING_NEW_DEMO",job)
                self.sup.spawn(slot, candidate=rid)
            elif age>30: self.fail(slot,r,job,"REJECTED")
        elif phase == "CONNECTING_NEW_DEMO":
            v = state.read(slot,"status",{}) or {}
            if v.get("switch_request_id")==rid:
                if v.get("connection_state")=="AUTH_REQUIRED":
                    self.fail(slot,r,job,"LOGIN_REQUIRED","LOGIN_REQUIRED_OR_SERVER_UNAVAILABLE"); return
                if v.get("connection_state")=="ACCOUNT_MISMATCH":
                    self.fail(slot,r,job,"REJECTED","TARGET_NOT_CONFIGURED_DEMO"); return
                if v.get("connection_state")=="PORTABLE_MISMATCH":
                    self.fail(slot,r,job,"REJECTED","TERMINAL_FOLDER_MISMATCH"); return
                if v.get("connected") and v.get("demo_verified"):
                    self.phase(slot,r,"VERIFYING",job); return
            p = self.sup.processes.get(slot)
            if not p or p.poll() is not None or age>90: self.fail(slot,r,job,"REJECTED","SERVER_UNAVAILABLE_OR_WORKER_TIMEOUT")
        elif phase == "VERIFYING":
            if self.verified(slot,r):
                self.phase(slot,r,"RELOADING_MARKET",job)
            elif age>15: self.fail(slot,r,job,"REJECTED")
        elif phase == "RELOADING_MARKET":
            from app import quad_market as market
            v = state.read(slot,"status",{}) or {}
            c = market.read(slot,"catalog",{}) or {}
            if (self.verified(slot,r) and v.get("catalog_state")=="ready"
                and isinstance(v.get("account_details"),dict) and v.get("positions_data") is not None
                and v.get("orders_data") is not None and c.get("account_key")==v.get("account_key")
                and c.get("stream_id")==v.get("stream_id") and c.get("stream_epoch")==v.get("stream_epoch")):
                state.command(slot, False)
                self.phase(slot,r,"APPLIED",job)
                self.jobs.pop(slot,None)
            elif age>120: self.fail(slot,r,job,"REJECTED")

    def verified(self, slot, r):
        v=state.read(slot,"status",{}) or {}
        p=self.store.read()["profiles"][r["profile_id"]]
        proc=self.sup.processes.get(slot)
        return bool(proc and proc.poll() is None and v.get("switch_request_id")==r["request_id"]
            and v.get("storage_id")==state.storage_id() and 0<=time.time()-v.get("heartbeat",0)<10
            and v.get("connected") and v.get("demo_verified") and v.get("connection_state")=="CONNECTED_DEMO"
            and v.get("account_key")==identity(p["server"],p["login"]))

    def open_terminals(self):
        d=self.store.read()
        for rid, r in d["opens"].items():
            if r["phase"]!="REQUESTED": continue
            try:
                p=d["profiles"][r["profile_id"]]; tid=p["terminal_id"]
                if time.time()-r["created"]>60: result="EXPIRED"
                elif any(d["profiles"][pid]["terminal_id"]==tid and pid!=p["id"] for pid in d["assignments"].values()):
                    result="IN_USE"
                else:
                    exe=terminal_path(d["terminals"][tid]["path"])
                    running=terminal_process_running(exe)
                    if running is None: result="UNVERIFIED"
                    elif running: result="ALREADY_RUNNING"
                    else:
                        subprocess.Popen([exe,"/portable"],cwd=str(Path(exe).parent),shell=False)
                        result="OPENED"
            except (OSError,ValueError,KeyError): result="FAILED"
            self.store.finish_open(rid,result)
