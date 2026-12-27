"""Advance one slot at a time under the Windows supervisor. No MT5 SDK calls."""
import json
import os
import subprocess
import time
from pathlib import Path

from app.account_manager import AccountStore, FINAL, identity, terminal_path, account_mode, AccountMode, profile_key
from app.demo_ledger import IntentLedger
from app import demo_state as state
from app.process_lock import same_process, terminal_process_running
from app.quad_diagnostics import SESSION_CODES, safe_session_checks

CONNECTION_CODES = frozenset({
    "CONNECTED_DEMO","CONNECTED_MARKET_DATA","ACCOUNT_MISMATCH","AUTH_REQUIRED",
    "PORTABLE_MISMATCH","MARKET_DATA_BLOCKED","DISCONNECTED","RECONNECTING",
})
WORKER_CODES = SESSION_CODES | frozenset({
    "REAL_SESSION_PRESENT","DEMO_IDENTITY_MISMATCH","BROKER_UNAVAILABLE","WORKER_STOPPED",
})
MESSAGES = {
    "OLD_ACCOUNT_VALIDATION_TIMEOUT":"Old account validation timed out. Verify the assigned account in MT5.",
    "OLD_ACCOUNT_NOT_FLAT_OR_UNVERIFIED":"Old account is not flat or could not be verified.",
    "INVESTOR_READ_ONLY_REQUIRED":"Investor read-only login required.",
    "ACCOUNT_MISMATCH":"MT5 login or server does not match the target profile.",
    "TERMINAL_FOLDER_MISMATCH":"MT5 portable folder does not match the registered terminal.",
    "EXPECTED_REAL_ACCOUNT":"The target requires a REAL account.",
    "TERMINAL_FOLDER_MISMATCH":"MT5 portable folder does not match the registered terminal.",
    "CANDIDATE_EXITED":"The candidate worker exited before verification.",
    "CANDIDATE_CONNECT_TIMEOUT":"The candidate did not verify within the login window.",
    "REAL_VERIFICATION_TIMEOUT":"The candidate lost verification before commit.",
    "CATALOG_COMMIT_TIMEOUT":"Account verified but catalog or stream did not become ready.",
    "WORKER_STOP_TIMEOUT":"The old worker did not release its lock in time.",
    "SWITCH_CONTROLLER_ERROR":"The switch controller could not complete this phase.",
}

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
                self.fail(slot, r, job, "REJECTED", "SWITCH_CONTROLLER_ERROR")
        for slot in list(self.jobs):
            if self.store.read()["switches"].get(slot, {}).get("phase") in FINAL:
                self.jobs.pop(slot, None)

    def phase(self, slot, r, phase, job):
        self.store.phase(slot, r["request_id"], phase)
        log=getattr(self.sup,"log",None)
        if log:log.info("switch slot=%s request=%s generation=%s phase=%s",
                        slot,r["request_id"][:8],r["generation"],phase)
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
        v=state.read(slot,"status",{}) or {}
        phase=self.store.read()["switches"][slot]["phase"]
        worker=self.sup.processes.get(slot)
        exit_code=worker.poll() if worker else None
        reason_code=reason if reason in MESSAGES or reason in SESSION_CODES or reason in {
            "SWITCH_REJECTED","LOGIN_REQUIRED_OR_SERVER_UNAVAILABLE"} else "SWITCH_CONTROLLER_ERROR"
        raw=v.get("reason")
        worker_reason=raw if raw in WORKER_CODES else {
            "Real session present; log in to the intended demo account in MT5":"REAL_SESSION_PRESENT",
            "Account identity mismatch or non-demo account":"DEMO_IDENTITY_MISMATCH",
            "MT5 broker connection unavailable":"BROKER_UNAVAILABLE",
            "Worker stopped":"WORKER_STOPPED",
        }.get(raw)
        connection=v.get("connection_state")
        detail={"failed_phase":phase,"error_code":reason_code,"worker_reason":worker_reason,
                "failure_timestamp":time.time(),"message":MESSAGES.get(reason_code,reason_code.replace("_"," ").capitalize()),
                "worker_snapshot":{"connection_state":connection if connection in CONNECTION_CODES else None,
                    "request_matches":v.get("switch_request_id")==r["request_id"],
                    "storage_matches":v.get("storage_id")==state.storage_id(),
                    "market_data_verified":v.get("market_data_verified") is True,
                    "demo_verified":v.get("demo_verified") is True,
                    "catalog_state":v.get("catalog_state") if v.get("catalog_state") in
                        ("ready","loading","error","connection_required") else None,
                    "exit_code":exit_code if isinstance(exit_code,int) else None,
                    "checks":safe_session_checks((v.get("diagnostic") or {}).get("checks"))}}
        self.store.record_failure(slot,r["request_id"],detail)
        log=getattr(self.sup,"log",None)
        if log:log.info("switch failure slot=%s request=%s phase=%s code=%s worker_reason=%s",
                        slot,r["request_id"][:8],phase,reason_code,worker_reason)
        if job.get("stopping"):
            self.stop_slot(slot)
            job.update(mode="rollback", result=result, reason=reason, since=time.monotonic())
        else:
            self.store.phase(slot, r["request_id"], result, reason)
            self.jobs.pop(slot, None)

    def can_release_read_only_session(self, slot, r):
        """Allow leaving a mismatched read-only session without logging back into Real."""
        d = self.store.read()
        old = d["profiles"][r["old_profile_id"]]
        target = d["profiles"][r["profile_id"]]
        if (account_mode(old) != AccountMode.REAL_READ_ONLY or account_mode(target) != AccountMode.DEMO
            or old["terminal_id"] != target["terminal_id"]): return False
        proc = self.sup.processes.get(slot)
        if not proc or proc.poll() is not None or not same_process(self.sup.records.get(slot, {})): return False
        v = state.read(slot,"status",{}) or {}
        if not (v.get("storage_id") == state.storage_id() and 0 <= time.time()-v.get("heartbeat",0) < 60
                and v.get("account_mode") == "REAL_READ_ONLY" and v.get("armed") is False
                and v.get("connected") is False and v.get("state") == "BLOCKED"
                and v.get("configured_key") == profile_key(old)
                and v.get("connection_state") == "ACCOUNT_MISMATCH"): return False
        # A read-only worker cannot submit trades. Never release a slot with unresolved intents.
        ledger = IntentLedger(self.sup.state/"intents.sqlite")
        return not ledger.outstanding(slot, identity(old["server"],old["login"]))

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
            if account_mode(p)==AccountMode.DEMO and IntentLedger(self.sup.state/"intents.sqlite").outstanding(slot, identity(p["server"],p["login"])):
                self.fail(slot,r,job,"REJECTED"); return
            state.command(slot, False)
            self.phase(slot,r,"VALIDATING_OLD_ACCOUNT",job)
        elif phase == "VALIDATING_OLD_ACCOUNT":
            if self.can_release_read_only_session(slot,r):
                self.phase(slot,r,"PAUSING",job); return
            ack = self.sup.state/(slot+".switch-validation.json")
            try: a=json.loads(ack.read_text(encoding="utf-8"))
            except (OSError,ValueError): a={}
            if a.get("request_id")==rid and a.get("generation")==r["generation"] and time.time()-a.get("time",0)<10:
                if not a.get("ok"): self.fail(slot,r,job,"REJECTED","OLD_ACCOUNT_NOT_FLAT_OR_UNVERIFIED"); return
                self.phase(slot,r,"PAUSING",job)
            elif age>25: self.fail(slot,r,job,"REJECTED","OLD_ACCOUNT_VALIDATION_TIMEOUT")
        elif phase == "PAUSING":
            state.command(slot, False)
            self.stop_slot(slot); job["stopping"]=True
            self.phase(slot,r,"STOPPING_WORKER",job)
        elif phase == "STOPPING_WORKER":
            if self.released(slot):
                p=self.store.read()["profiles"][r["profile_id"]]
                phase="CONNECTING_NEW_DEMO" if account_mode(p)==AccountMode.DEMO else "CONNECTING_NEW_PROFILE"
                self.phase(slot,r,phase,job)
                self.sup.spawn(slot, candidate=rid)
            elif age>30: self.fail(slot,r,job,"REJECTED","WORKER_STOP_TIMEOUT")
        elif phase in ("CONNECTING_NEW_DEMO","CONNECTING_NEW_PROFILE"):
            v = state.read(slot,"status",{}) or {}
            proc=self.sup.processes.get(slot)
            if not proc or proc.poll() is not None:
                self.fail(slot,r,job,"REJECTED","CANDIDATE_EXITED"); return
            if v.get("switch_request_id")==rid:
                d=self.store.read()
                target=d["profiles"][r["profile_id"]]
                old=d["profiles"][r["old_profile_id"]]
                same_terminal=(account_mode(target)==AccountMode.REAL_READ_ONLY
                               and target["terminal_id"]==old["terminal_id"])
                # The old worker has already verified and released this terminal.
                # Allow the operator to log in to the target in MT5 during the handoff.
                if same_terminal and not v.get("connected") and age<=90 and (
                    v.get("connection_state") in ("ACCOUNT_MISMATCH","AUTH_REQUIRED","MARKET_DATA_BLOCKED")
                    or v.get("reason") in ("BROKER_DISCONNECTED","INITIALIZATION_FAILED")):
                    return
                if same_terminal and age>90 and not v.get("connected"):
                    reason=v.get("reason")
                    code=reason if reason in SESSION_CODES else "CANDIDATE_CONNECT_TIMEOUT"
                    result="LOGIN_REQUIRED" if code in ("LOGIN_REQUIRED","INVESTOR_READ_ONLY_REQUIRED") else "REJECTED"
                    self.fail(slot,r,job,result,code); return
                if v.get("connection_state")=="AUTH_REQUIRED":
                    self.fail(slot,r,job,"LOGIN_REQUIRED","LOGIN_REQUIRED_OR_SERVER_UNAVAILABLE"); return
                if v.get("connection_state")=="ACCOUNT_MISMATCH":
                    self.fail(slot,r,job,"REJECTED","ACCOUNT_MISMATCH"); return
                if v.get("connection_state")=="MARKET_DATA_BLOCKED" and v.get("reason")=="INVESTOR_READ_ONLY_REQUIRED":
                    self.fail(slot,r,job,"LOGIN_REQUIRED","INVESTOR_READ_ONLY_REQUIRED"); return
                if v.get("connection_state")=="MARKET_DATA_BLOCKED" and v.get("reason")=="EXPECTED_REAL_ACCOUNT":
                    self.fail(slot,r,job,"REJECTED","EXPECTED_REAL_ACCOUNT"); return
                if v.get("connection_state")=="PORTABLE_MISMATCH":
                    self.fail(slot,r,job,"REJECTED","TERMINAL_FOLDER_MISMATCH"); return
                p=self.store.read()["profiles"][r["profile_id"]]
                verified=v.get("demo_verified") if account_mode(p)==AccountMode.DEMO else v.get("market_data_verified")
                if v.get("connected") and verified:
                    self.phase(slot,r,"VERIFYING",job); return
            p = self.sup.processes.get(slot)
            if age>90: self.fail(slot,r,job,"REJECTED","CANDIDATE_CONNECT_TIMEOUT")
        elif phase == "VERIFYING":
            if self.verified(slot,r):
                self.phase(slot,r,"RELOADING_MARKET",job)
            elif age>15: self.fail(slot,r,job,"REJECTED","REAL_VERIFICATION_TIMEOUT")
        elif phase == "RELOADING_MARKET":
            from app import quad_market as market
            v = state.read(slot,"status",{}) or {}
            c = market.read(slot,"catalog",{}) or {}
            p=self.store.read()["profiles"][r["profile_id"]]
            data_ready=(v.get("market_data_verified") is True and v.get("market_connected") is True
                        if account_mode(p)==AccountMode.REAL_READ_ONLY else
                        isinstance(v.get("account_details"),dict) and v.get("positions_data") is not None
                        and v.get("orders_data") is not None)
            if (self.verified(slot,r) and v.get("catalog_state")=="ready"
                and data_ready and c.get("account_key")==v.get("account_key")
                and c.get("stream_id")==v.get("stream_id") and c.get("stream_epoch")==v.get("stream_epoch")):
                state.command(slot, False)
                self.phase(slot,r,"APPLIED",job)
                self.jobs.pop(slot,None)
            elif age>120: self.fail(slot,r,job,"REJECTED","CATALOG_COMMIT_TIMEOUT")

    def verified(self, slot, r):
        v=state.read(slot,"status",{}) or {}
        p=self.store.read()["profiles"][r["profile_id"]]
        proc=self.sup.processes.get(slot)
        demo=account_mode(p)==AccountMode.DEMO
        verified=(v.get("demo_verified") and v.get("connection_state")=="CONNECTED_DEMO" if demo else
                  v.get("market_data_verified") and v.get("market_connected") and
                  v.get("connection_state")=="CONNECTED_MARKET_DATA" and not v.get("armed"))
        return bool(proc and proc.poll() is None and v.get("switch_request_id")==r["request_id"]
            and v.get("storage_id")==state.storage_id() and 0<=time.time()-v.get("heartbeat",0)<10
            and v.get("connected") and verified and v.get("account_key")==profile_key(p))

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
