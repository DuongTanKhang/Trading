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
from . import demo_state as state
from .advanced import IDS
from .process_lock import FileLock
from .quad_market import TIMEFRAMES

FINAL = {"APPLIED", "REJECTED", "LOGIN_REQUIRED"}
PHASES = ("REQUESTED", "VALIDATING_OLD_ACCOUNT", "PAUSING", "STOPPING_WORKER",
          "CONNECTING_NEW_DEMO", "VERIFYING", "RELOADING_MARKET", "APPLIED")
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
            if self.path.exists(): return self.read()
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
                    "server": c["server"], "terminal_id": tid, "symbol": c["symbol"], "timeframe": c["timeframe"]}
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

    def add(self, label, login, server, terminal_id, symbol, timeframe):
        validate_profile(label, login, server, symbol, timeframe)
        def change(d):
            if terminal_id not in d["terminals"]: raise ValueError("Register terminal in Windows Launcher first")
            key = identity(server, login)
            if any(identity(p["server"], p["login"]) == key for p in d["profiles"].values()):
                raise ValueError("Account already saved")
            pid = "profile-" + uuid.uuid4().hex
            d["profiles"][pid] = {"id": pid, "label": label.strip(), "login": login, "server": server.strip(),
                "terminal_id": terminal_id, "symbol": symbol.strip(), "timeframe": timeframe}
            return pid
        return self.update(change)

    @staticmethod
    def public(d, pid):
        p = d["profiles"][pid]
        assigned = next((s for s, v in d["assignments"].items() if v == pid), None)
        terminal_slot = next((s for s,v in d["assignments"].items()
                              if d["profiles"][v]["terminal_id"]==p["terminal_id"]),None)
        return {k: p[k] for k in ("id", "label", "server", "terminal_id", "symbol", "timeframe")} | {
            "masked_login": masked(p["login"]), "assigned_slot": assigned,
            "terminal_label": d["terminals"][p["terminal_id"]]["label"], "terminal_in_use_slot":terminal_slot, "archived": bool(p.get("archived"))}

    def config(self, slot, base, request_id=None):
        d = self.read()
        pid = d["assignments"][slot]
        if request_id:
            r = d["switches"].get(slot, {})
            if r.get("request_id") != request_id or r.get("phase") not in PHASES[4:7]:
                raise RuntimeError("Switch request expired")
            pid = r["profile_id"]
        p = d["profiles"][pid]
        cfg = dict(base)
        cfg.update(login=p["login"], server=p["server"], terminal_path=d["terminals"][p["terminal_id"]]["path"],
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
            d["switches"][slot] = r
            state.command(slot, False)
            return dict(r)
        return self.update(change)

    def phase(self, slot, rid, phase, reason=None):
        if phase not in set(PHASES) | FINAL | {"RECOVERY_REQUIRED"}: raise ValueError("Invalid phase")
        def change(d):
            r = d["switches"].get(slot, {})
            if r.get("request_id") != rid or r.get("phase") in FINAL: raise RuntimeError("Switch superseded")
            old = r["phase"]
            if phase not in ("REJECTED", "LOGIN_REQUIRED", "RECOVERY_REQUIRED") and PHASES.index(phase) != PHASES.index(old)+1:
                raise RuntimeError("Invalid switch transition")
            if phase == "APPLIED":
                if d["generation"][slot] != r["generation"] or d["assignments"][slot] != r["old_profile_id"]:
                    raise RuntimeError("Assignment changed")
                d["assignments"][slot] = r["profile_id"]
                d["generation"][slot] += 1
            r.update(phase=phase, updated_at=time.time())
            if reason:r["reason"]=reason
            return dict(r)
        return self.update(change)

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
            key=identity(p["server"],p["login"])
            if (pending and pending["phase"] not in FINAL) or (v.get("connected") and v.get("_account_key")!=key):
                v={"slot":slot,"connected":False,"demo_verified":False,"storage_match":True,"state":"SWITCH_PENDING",
                   "connection_state":"SWITCH_PENDING","market_state":"WAITING_FOR_TICK","strategy_state":"READ_ONLY",
                   "tick_fresh":False,"requested":False,"armed":False,"trade_ready":False,
                   "reason":"Account switch in progress","generation":0}
        except (RuntimeError,KeyError,ValueError):
            v={"slot":slot,"connected":False,"state":"BLOCKED","tick_fresh":False,"requested":False,
               "reason":"Account store unavailable","trade_ready":False}
    if not include_private:
        for k in ("_account_key","_login_key","_configured_key"):v.pop(k,None)
    return v
