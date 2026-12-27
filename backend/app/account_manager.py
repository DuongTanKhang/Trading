"""Local account profiles and switch requests. No passwords or executable paths from HTTP."""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from enum import Enum
from . import demo_state as state
from .advanced import IDS
from .process_lock import FileLock
from .quad_market import TIMEFRAMES

class AccountMode(str, Enum):
    DEMO = "DEMO"
    REAL_READ_ONLY = "REAL_READ_ONLY"

def account_mode(profile):
    return AccountMode(profile.get("account_mode", "DEMO"))

def profile_key(profile):
    key = identity(profile["server"], profile["login"])
    if account_mode(profile) == AccountMode.DEMO:return key
    return hashlib.sha256(f"REAL_READ_ONLY:{profile['id']}:{key}".encode()).hexdigest()

FINAL = {"APPLIED", "REJECTED", "LOGIN_REQUIRED"}
PHASES = ("REQUESTED", "VALIDATING_OLD_ACCOUNT", "PAUSING", "STOPPING_WORKER",
          "CONNECTING_NEW_DEMO", "VERIFYING", "RELOADING_MARKET", "APPLIED")
def phase_index(phase):
    return PHASES.index("CONNECTING_NEW_DEMO" if phase=="CONNECTING_NEW_PROFILE" else phase)

REASONS = {"LOGIN_REQUIRED": "MT5 login required or server unavailable",
           "REJECTED": "Switch rejected; inspect account, positions and reconciliation"}

def identity(server, login):
    return hashlib.sha256(f"{server.strip().casefold()}:{int(login)}".encode()).hexdigest()

def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(value, f, allow_nan=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        for n in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if n == 5: raise
                time.sleep(.02)
    finally:
        tmp.unlink(missing_ok=True)

def terminal_product(path):
    """Read Windows version resources without executing the selected file."""
    from ctypes import wintypes as w
    lib=ctypes.WinDLL("version",use_last_error=True)
    lib.GetFileVersionInfoSizeW.argtypes=[w.LPCWSTR,ctypes.POINTER(w.DWORD)]
    lib.GetFileVersionInfoSizeW.restype=w.DWORD
    lib.GetFileVersionInfoW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,ctypes.c_void_p]
    lib.GetFileVersionInfoW.restype=w.BOOL
    lib.VerQueryValueW.argtypes=[ctypes.c_void_p,w.LPCWSTR,ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(w.UINT)]
    lib.VerQueryValueW.restype=w.BOOL
    unused=w.DWORD()
    size=lib.GetFileVersionInfoSizeW(str(path),ctypes.byref(unused))
    if not size:return None
    buf=ctypes.create_string_buffer(size)
    if not lib.GetFileVersionInfoW(str(path),0,size,buf):return None
    ptr=ctypes.c_void_p();length=w.UINT()
    if not lib.VerQueryValueW(buf,chr(92)+"VarFileInfo"+chr(92)+"Translation",ctypes.byref(ptr),ctypes.byref(length)):return None
    words=ctypes.cast(ptr,ctypes.POINTER(ctypes.c_ushort))
    translations=[(words[i],words[i+1]) for i in range(0,length.value//2-1,2)]
    for lang,codepage in translations:
        query=chr(92)+f"StringFileInfo{chr(92)}{lang:04x}{codepage:04x}{chr(92)}ProductName"
        if lib.VerQueryValueW(buf,query,ctypes.byref(ptr),ctypes.byref(length)) and length.value:
            return ctypes.wstring_at(ptr,length.value).rstrip(chr(0))
    return None

def terminal_path(value):
    p = Path(value).resolve(strict=True)
    if p.name.casefold() != "terminal64.exe" or not p.is_file() or str(p).startswith("\\\\"):
        raise ValueError("Select a local terminal64.exe")
    if os.name == "nt":
        if ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) != 3:
            raise ValueError("Select a terminal on a local fixed drive")
        with p.open("rb") as f:
            if f.read(2) != b"MZ": raise ValueError("Invalid terminal executable")
        product=terminal_product(p)
        if not product or not product.casefold().startswith("metatrader 5"):
            raise ValueError("Select a MetaTrader 5 client terminal")
    return str(p)

def masked(login):
    s = str(login)
    return "••••" + s[-min(4, len(s)):]

def validate_profile(label, login, server, symbol, timeframe):
    if not isinstance(login, int) or isinstance(login, bool) or not 0 < login < 2**63:
        raise ValueError("Login must be a positive integer")
    for v, limit in ((label, 80), (server, 128), (symbol, 128)):
        if not isinstance(v, str) or not v.strip() or len(v) > limit or any(ord(c)<32 for c in v):
            raise ValueError("Invalid profile fields")
    if timeframe not in TIMEFRAMES: raise ValueError("Unsupported timeframe")

class AccountStore:
    def __init__(self, root=None):
        self.root = Path(root) if root else state.ROOT
        self.path = self.root / "accounts.json"

    @contextmanager
    def locked(self):
        lock = FileLock(self.root / "accounts.guard")
        for _ in range(100):
            if lock.acquire(): break
            time.sleep(.02)
        else: raise RuntimeError("Account manager busy")
        try: yield
        finally: lock.release()

    def read(self):
        try: d = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError: raise RuntimeError("Account manager not initialized") from None
        except (OSError, ValueError): raise RuntimeError("Account store unreadable") from None
        if d.get("version") != 1 or set(d.get("assignments", {})) != set(IDS):
            raise RuntimeError("Invalid account store")
        for p in d.get("profiles", {}).values():
            try:p["account_mode"] = account_mode(p).value
            except (ValueError,TypeError):raise RuntimeError("Unsupported account mode") from None
        return d

    def update(self, fn):
        with self.locked():
            d = self.read()
            result = fn(d)
            atomic(self.path, d)
            return result

    def migrate(self, config):
        from .demo_ledger import IntentLedger
        config = Path(config)
        with self.locked():
            if self.path.exists():
                d=self.read()
                # Persist the default without changing assignments or account data.
                raw=json.loads(self.path.read_text(encoding="utf-8"))
                if any("account_mode" not in p for p in raw["profiles"].values()):atomic(self.path,d)
                return d
            raw = config.read_bytes()
            cfg = json.loads(raw.decode("utf-8-sig"))
            backup = self.root / "account-backups" / ("demo.config." + hashlib.sha256(raw).hexdigest() + ".json")
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not backup.exists():
                with backup.open("xb") as f:
                    f.write(raw); f.flush(); os.fsync(f.fileno())
            d = {"version": 1, "profiles": {}, "terminals": {}, "assignments": {},
                 "generation": {s: 0 for s in IDS}, "switches": {}, "opens": {}}
            seen_keys, seen_paths = set(), set()
            migrations = []
            for slot in IDS:
                c = cfg[slot]
                p = terminal_path(c["terminal_path"])
                key = identity(c["server"], c["login"])
                folder = os.path.normcase(str(Path(p).parent)).casefold()
                if key in seen_keys or folder in seen_paths:
                    raise RuntimeError("Duplicate legacy account or terminal")
                seen_keys.add(key); seen_paths.add(folder)
                validate_profile(slot.title() + " Demo", int(c["login"]), c["server"], c["symbol"], c["timeframe"])
                tid, pid = "terminal-" + uuid.uuid4().hex, "profile-" + uuid.uuid4().hex
                d["terminals"][tid] = {"id": tid, "label": slot.title() + " terminal", "path": p}
                d["profiles"][pid] = {"id": pid, "label": slot.title() + " Demo", "login": int(c["login"]),
                    "server": c["server"], "terminal_id": tid, "symbol": c["symbol"], "timeframe": c["timeframe"], "account_mode":"DEMO"}
                d["assignments"][slot] = pid
                legacy = self.root / (slot + ".ledger.json")
                old = json.loads(legacy.read_text(encoding="utf-8")) if legacy.exists() else {}
                if old and old.get("identity") != f'{c["server"]}:{c["login"]}':
                    raise RuntimeError("Legacy ledger identity mismatch; migration stopped")
                migrations.append((slot, c["server"], int(c["login"]), old, c))
            ledger = IntentLedger(self.root / "intents.sqlite")
            for args in migrations: ledger.migrate_legacy(*args)
            for slot,server,login,old,c in migrations:
                key=identity(server,login)
                hp=self.root/(slot+".history.json")
                if hp.exists():
                    h=json.loads(hp.read_text(encoding="utf-8"))
                    legacy=hashlib.sha256(f"{server}:{login}".encode()).hexdigest()
                    if h.get("account_key") not in (key,legacy):
                        raise RuntimeError("Legacy history identity mismatch")
                    if isinstance(h.get("rows"),list):
                        ledger.import_history(key,h["rows"],h.get("updated_at",hp.stat().st_mtime))
                jp=self.root/(slot+".journal.json")
                if jp.exists():
                    rows=json.loads(jp.read_text(encoding="utf-8"))
                    if rows and (not old or not isinstance(rows,list)):
                        raise RuntimeError("Legacy journal identity cannot be verified")
                    for i,row in enumerate(rows or []):
                        eid=hashlib.sha256(f"legacy|{slot}|{key}|{i}".encode()).hexdigest()
                        ledger.event(slot,key,row.get("symbol"),row,eid)
            atomic(self.path, d)
            return d

    def register_terminal(self, path):
        p = terminal_path(path)
        def change(d):
            for t in d["terminals"].values():
                if os.path.normcase(str(Path(t["path"]).parent)) == os.path.normcase(str(Path(p).parent)):
                    return t["id"]
            tid = "terminal-" + uuid.uuid4().hex
            d["terminals"][tid] = {"id": tid, "label": Path(p).parent.name[:80] or "MT5", "path": p}
            return tid
        return self.update(change)

    def add(self, label, login, server, terminal_id, symbol, timeframe, account_mode="DEMO"):
        mode=AccountMode(account_mode).value
        validate_profile(label, login, server, symbol, timeframe)
        def change(d):
            if terminal_id not in d["terminals"]: raise ValueError("Register terminal in Windows Launcher first")
            key = identity(server, login)
            if any(identity(p["server"], p["login"]) == key for p in d["profiles"].values()):
                raise ValueError("Account already saved")
            pid = "profile-" + uuid.uuid4().hex
            d["profiles"][pid] = {"id": pid, "label": label.strip(), "login": login, "server": server.strip(),
                "terminal_id": terminal_id, "symbol": symbol.strip(), "timeframe": timeframe, "account_mode":mode}
            return pid
        return self.update(change)

    def mark_real_read_only(self, pid):
        """Explicitly correct an unassigned profile without changing its identity or ledger."""
        def change(d):
            if pid not in d["profiles"] or d["profiles"][pid].get("archived"):
                raise ValueError("Unknown or archived account")
            if pid in d["assignments"].values() or any(
                r["profile_id"]==pid and r["phase"] not in FINAL for r in d["switches"].values()
            ):
                raise RuntimeError("Account is in use")
            d["profiles"][pid]["account_mode"]=AccountMode.REAL_READ_ONLY.value
            return self.public(d,pid)
        return self.update(change)

    def edit(self, pid, label, login, server, terminal_id, symbol, timeframe):
        """Preserve account identities and their history when correcting login or server."""
        def change(d):
            p=d["profiles"].get(pid)
            if not p or p.get("archived"): raise ValueError("Unknown or archived account")
            if any(r["phase"] not in FINAL and pid in (r["profile_id"],r["old_profile_id"])
                   for r in d["switches"].values()): raise RuntimeError("Account switch pending")
            new_login=p["login"] if login is None else login
            validate_profile(label,new_login,server,symbol,timeframe)
            if terminal_id not in d["terminals"]: raise ValueError("Unknown terminal")
            key=identity(server,new_login)
            if key != identity(p["server"],p["login"]):
                if any(identity(q["server"],q["login"])==key for q in d["profiles"].values()):
                    raise ValueError("Account already saved")
                new_id="profile-"+uuid.uuid4().hex
                d["profiles"][new_id]={"id":new_id,"label":label.strip(),"login":new_login,
                    "server":server.strip(),"terminal_id":terminal_id,"symbol":symbol.strip(),
                    "timeframe":timeframe,"account_mode":account_mode(p).value}
                return new_id
            if terminal_id!=p["terminal_id"] and pid in d["assignments"].values():
                raise RuntimeError("Cannot change the terminal of an assigned account")
            p.update(label=label.strip(),server=server.strip(),terminal_id=terminal_id,
                     symbol=symbol.strip(),timeframe=timeframe)
            return pid
        return self.update(change)

    @staticmethod
    def public(d, pid):
        p = d["profiles"][pid]
        assigned = next((s for s, v in d["assignments"].items() if v == pid), None)
        terminal_slot = next((s for s,v in d["assignments"].items()
                              if d["profiles"][v]["terminal_id"]==p["terminal_id"]),None)
        return {k: p[k] for k in ("id", "label", "server", "terminal_id", "symbol", "timeframe", "account_mode")} | {
            "masked_login": masked(p["login"]), "assigned_slot": assigned,
            "terminal_label": d["terminals"][p["terminal_id"]]["label"], "terminal_in_use_slot":terminal_slot, "archived": bool(p.get("archived"))}

    def profile_for(self, slot, request_id=None):
        d=self.read()
        pid=d["assignments"][slot]
        if request_id:
            r=d["switches"].get(slot,{})
            if r.get("request_id")!=request_id or r.get("phase") not in PHASES[4:7]+("CONNECTING_NEW_PROFILE",):
                raise RuntimeError("Switch request expired")
            pid=r["profile_id"]
        return d["profiles"][pid],d

    def config(self, slot, base, request_id=None):
        d = self.read()
        pid = d["assignments"][slot]
        if request_id:
            r = d["switches"].get(slot, {})
            if r.get("request_id") != request_id or r.get("phase") not in PHASES[4:7]+("CONNECTING_NEW_PROFILE",):
                raise RuntimeError("Switch request expired")
            pid = r["profile_id"]
        p = d["profiles"][pid]
        cfg = dict(base)
        cfg.update(_account_mode=account_mode(p).value, _profile_id=pid,
                   login=p["login"], server=p["server"], terminal_path=d["terminals"][p["terminal_id"]]["path"],
                   symbol=p["symbol"], timeframe=p["timeframe"])
        # Risk profiles for a previous broker must never authorize a new broker's instruments.
        if pid != d["assignments"].get(slot) or identity(base["server"],base["login"]) != identity(p["server"],p["login"]):
            cfg.pop("risk_profiles", None)
            cfg.pop("time_basis_verified", None)
        return cfg, pid

    def request(self, slot, pid, generation):
        if slot not in IDS: raise ValueError("Unknown slot")
        def change(d):
            if d["generation"][slot] != generation: raise RuntimeError("Account generation changed")
            if any(r.get("phase") not in FINAL and (s == slot or r["profile_id"] == pid)
                   for s, r in d["switches"].items()):
                raise RuntimeError("Account switch already pending")
            if pid not in d["profiles"] or d["profiles"][pid].get("archived"): raise ValueError("Unknown or archived account")
            p = d["profiles"][pid]
            tid = p["terminal_id"]
            for s, other in d["assignments"].items():
                if s != slot and (other == pid or d["profiles"][other]["terminal_id"] == tid):
                    raise RuntimeError("Account or terminal in use")
            for s, r in d["switches"].items():
                if s != slot and r["phase"] not in FINAL and d["profiles"][r["profile_id"]]["terminal_id"] == tid:
                    raise RuntimeError("Terminal switch already pending")
            r = {"request_id": uuid.uuid4().hex, "profile_id": pid, "generation": generation,
                 "old_profile_id": d["assignments"][slot], "phase": "REQUESTED", "updated_at": time.time()}
            r["timeline"]=[{"phase":"REQUESTED","time":r["updated_at"]}]
            d["switches"][slot] = r
            state.command(slot, False)
            return dict(r)
        return self.update(change)

    def phase(self, slot, rid, phase, reason=None):
        if phase not in set(PHASES) | FINAL | {"RECOVERY_REQUIRED","CONNECTING_NEW_PROFILE"}: raise ValueError("Invalid phase")
        def change(d):
            r = d["switches"].get(slot, {})
            if r.get("request_id") != rid or r.get("phase") in FINAL: raise RuntimeError("Switch superseded")
            old = r["phase"]
            if phase not in ("REJECTED", "LOGIN_REQUIRED", "RECOVERY_REQUIRED") and phase_index(phase) != phase_index(old)+1:
                raise RuntimeError("Invalid switch transition")
            if phase == "APPLIED":
                if d["generation"][slot] != r["generation"] or d["assignments"][slot] != r["old_profile_id"]:
                    raise RuntimeError("Assignment changed")
                d["assignments"][slot] = r["profile_id"]
                d["generation"][slot] += 1
            now=time.time()
            r.update(phase=phase, updated_at=now)
            r["timeline"]=(r.get("timeline",[])+[{"phase":phase,"time":now}])[-32:]
            if reason:r["reason"]=reason
            return dict(r)
        return self.update(change)

    def record_failure(self, slot, rid, detail):
        """Persist sanitized evidence before a candidate is stopped or rolled back."""
        def change(d):
            r=d["switches"].get(slot,{})
            if r.get("request_id")!=rid or r.get("phase") in FINAL:
                raise RuntimeError("Switch superseded")
            r.update(detail)
        self.update(change)

    def pending(self, slot):
        r = self.read()["switches"].get(slot)
        return r if r and r["phase"] not in FINAL else None

    def open_request(self, pid):
        def change(d):
            if pid not in d["profiles"] or d["profiles"][pid].get("archived"): raise ValueError("Unknown or archived account")
            tid = d["profiles"][pid]["terminal_id"]
            if any(d["profiles"][p]["terminal_id"] == tid and p != pid for p in d["assignments"].values()):
                raise RuntimeError("Terminal in use by another account; register a separate portable terminal")
            rid = uuid.uuid4().hex
            d["opens"][rid] = {"profile_id": pid, "phase": "REQUESTED", "created": time.time()}
            return {"request_id": rid, "phase": "REQUESTED"}
        return self.update(change)

    def finish_open(self, rid, result):
        def change(d):
            if rid in d["opens"] and d["opens"][rid]["phase"] == "REQUESTED":
                d["opens"][rid]["phase"] = result
        self.update(change)


    def archive(self, pid):
        def change(d):
            if pid not in d["profiles"]: raise ValueError("Unknown account")
            if pid in d["assignments"].values() or any(r["profile_id"]==pid and r["phase"] not in FINAL for r in d["switches"].values()):
                raise RuntimeError("Account in use")
            d["profiles"][pid]["archived"] = True
            return self.public(d,pid)
        return self.update(change)

def managed_status(slot, include_private=False):
    v=state.status(slot,include_private=True)
    store=AccountStore()
    if store.path.exists():
        try:
            d=store.read()
            p=d["profiles"][d["assignments"][slot]]
            pending=d["switches"].get(slot)
            key=profile_key(p)
            switching=bool(pending and pending["phase"] not in FINAL)
            mismatch=(v.get("_configured_key") not in (None,key) or v.get("_account_key") not in (None,key)
                      or (v.get("connected") and v.get("_account_key")!=key))
            if switching or mismatch:
                state_name="SWITCH_PENDING" if switching else "PROFILE_MISMATCH"
                v={"slot":slot,"connected":False,"demo_verified":False,"storage_match":True,"state":state_name,
                   "connection_state":state_name,"market_state":"WAITING_FOR_TICK","strategy_state":"READ_ONLY",
                   "tick_fresh":False,"requested":False,"armed":False,"trade_ready":False,
                   "reason":"Account switch in progress" if switching else "Waiting for the assigned profile","generation":0}
            mode=account_mode(p).value
            v["account_mode"]=mode
            if mode=="REAL_READ_ONLY":
                # Portfolio telemetry is already fenced and freshness-checked by state.status().
                for k in ("drawdown_pct","history","history_data","strategy_history_data","risk","instrument"):
                    v.pop(k,None)
                v.update(armed=False,requested=False,trade_ready=False,entry_allowed=False,demo_verified=False,
                         execution_mode="READ_ONLY")
        except (RuntimeError,KeyError,ValueError):
            v={"slot":slot,"connected":False,"state":"BLOCKED","tick_fresh":False,"requested":False,
               "reason":"Account store unavailable","trade_ready":False}
    if not include_private:
        for k in ("_account_key","_login_key","_configured_key"):v.pop(k,None)
    return v
