"""Durable account risk and strategy intents. No broker write methods."""
from __future__ import annotations
import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from contextlib import contextmanager, closing
from . import demo_state as state
from .process_lock import FileLock

TERMINAL = {"FILLED","CHECK_REJECTED","CANCELLED","RECONCILED"}
UNRESOLVED = "('SENDING','UNKNOWN','RESERVED')"
LIMITS = ("max_drawdown_pct", "max_daily_loss_pct", "max_daily_entries", "min_free_margin")

def account_key(server, login):
    return hashlib.sha256(f"{server.strip().casefold()}:{int(login)}".encode()).hexdigest()

class IntentLedger:
    def __init__(self, db_path=None):
        self.path = Path(db_path or state.ROOT / "intents.sqlite")
        lock=FileLock(self.path.with_name(self.path.name+".schema.lock"))
        deadline=time.monotonic()+15
        while not lock.acquire():
            if time.monotonic()>=deadline:raise RuntimeError("INTENT_MIGRATION_BUSY")
            time.sleep(.05)
        try:
            self.backup_before_links()
            self.backup_before_scalp()
            self.initialize()
        finally:lock.release()

    def backup_before_links(self):
        """Create a consistent SQLite backup before extending an existing ledger."""
        if not self.path.exists() or not self.path.stat().st_size:return
        with closing(sqlite3.connect(self.path,timeout=10)) as source:
            tables={r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "intents" not in tables or "intent_links" in tables:return
            dest=self.path.with_name(self.path.name+".pre-bot-v1.bak")
            if dest.exists():
                dest=self.path.with_name(self.path.name+".pre-bot-v1."+uuid.uuid4().hex+".bak")
            temp=dest.with_name(dest.name+"."+uuid.uuid4().hex+".tmp")
            try:
                with closing(sqlite3.connect(temp)) as backup:
                    source.backup(backup)
                    if backup.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                        raise RuntimeError("INTENT_BACKUP_INVALID")
                os.replace(temp,dest)
            finally:temp.unlink(missing_ok=True)

    def initialize(self):
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""CREATE TABLE IF NOT EXISTS intents(
              id TEXT PRIMARY KEY,slot TEXT NOT NULL,account_key TEXT NOT NULL,
              bar TEXT NOT NULL,symbol TEXT NOT NULL,direction INTEGER NOT NULL,
              status TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
              request TEXT NOT NULL,result TEXT,UNIQUE(slot,account_key,symbol,bar))""")
            c.execute("CREATE TABLE IF NOT EXISTS account_risk (account_key TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS strategy_state (slot TEXT, account_key TEXT, last_bar TEXT, PRIMARY KEY(slot,account_key))")
            c.execute("CREATE TABLE IF NOT EXISTS migration (slot TEXT PRIMARY KEY, account_key TEXT NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS account_history (account_key TEXT PRIMARY KEY, updated REAL, payload TEXT)")
            c.execute("""CREATE TABLE IF NOT EXISTS strategy_events (
                id TEXT PRIMARY KEY, slot TEXT NOT NULL, account_key TEXT NOT NULL,
                symbol TEXT, created REAL NOT NULL, payload TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS intent_links (
                intent_id TEXT PRIMARY KEY, account_key TEXT NOT NULL, slot TEXT NOT NULL,
                symbol TEXT NOT NULL, setup_id TEXT NOT NULL, payload TEXT NOT NULL,
                UNIQUE(account_key,slot,symbol,setup_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS intent_preflights (
                intent_id TEXT NOT NULL, attempt INTEGER NOT NULL, plan TEXT NOT NULL,
                request TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
                PRIMARY KEY(intent_id,attempt))""")

    def backup_before_scalp(self):
        if not self.path.exists() or not self.path.stat().st_size:return
        with closing(sqlite3.connect(self.path,timeout=10)) as source:
            tables={r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            # A legacy ledger was already backed up by backup_before_links().
            if "intent_links" not in tables or "intent_preflights" in tables:return
            dest=self.path.with_name(self.path.name+".pre-scalp-v31.bak")
            if dest.exists():dest=self.path.with_name(self.path.name+".pre-scalp-v31."+uuid.uuid4().hex+".bak")
            temp=dest.with_name(dest.name+"."+uuid.uuid4().hex+".tmp")
            try:
                with closing(sqlite3.connect(temp)) as backup:
                    source.backup(backup)
                    if backup.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                        raise RuntimeError("INTENT_BACKUP_INVALID")
                os.replace(temp,dest)
            finally:temp.unlink(missing_ok=True)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=5); c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=5000")
        try:
            with c: yield c
        finally: c.close()

    account_key = staticmethod(account_key)

    def migrate_legacy(self, slot, server, login, old, cfg=None):
        key = account_key(server, login)
        legacy = hashlib.sha256(f"{server}:{login}".encode()).hexdigest()
        if old and old.get("identity") != f"{server}:{login}":
            raise RuntimeError("Ledger account mismatch")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            marker = c.execute("SELECT account_key FROM migration WHERE slot=?", (slot,)).fetchone()
            if marker:
                if marker[0] != key: raise RuntimeError("Migration identity mismatch")
                return
            if legacy != key:
                # Uniqueness violations stop migration without discarding intents.
                c.execute("UPDATE intents SET account_key=? WHERE account_key=?", (key, legacy))
            data = {k:v for k,v in old.items() if k not in ("identity","last_bar")}
            if cfg: data["limits"] = {k:cfg[k] for k in LIMITS if k in cfg}
            existing = c.execute("SELECT payload FROM account_risk WHERE account_key=?", (key,)).fetchone()
            if existing:
                prior = json.loads(existing[0])
                data["peak"] = max(float(prior.get("peak",0)),float(data.get("peak",0)))
                if prior.get("blocked"): data["blocked"] = True
                if prior.get("day", "") > data.get("day", ""):
                    for k in ("day","day_start_equity"):
                        if k in prior: data[k] = prior[k]
                elif prior.get("day") == data.get("day"):
                    data["day_start_equity"] = max(float(prior.get("day_start_equity",0)),float(data.get("day_start_equity",0)))
                data["limits"] = self.tight_limits(prior.get("limits",{}),data.get("limits",{}))
            c.execute("INSERT OR REPLACE INTO account_risk VALUES (?,?)",(key,json.dumps(data,allow_nan=False)))
            if old.get("last_bar"):
                c.execute("INSERT OR REPLACE INTO strategy_state VALUES (?,?,?)",(slot,key,old["last_bar"]))
            c.execute("INSERT INTO migration VALUES (?,?)",(slot,key))

    @staticmethod
    def tight_limits(a,b):
        out = dict(a)
        for k,v in b.items():
            out[k] = (max if k=="min_free_margin" else min)(out[k],v) if k in out else v
        return out

    def risk(self, slot, key, cfg):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT payload FROM account_risk WHERE account_key=?",(key,)).fetchone()
            data = json.loads(row[0]) if row else {}
            limits = self.tight_limits(data.get("limits",{}),{k:cfg[k] for k in LIMITS if k in cfg})
            data["limits"] = limits
            c.execute("INSERT OR REPLACE INTO account_risk VALUES (?,?)",(key,json.dumps(data,allow_nan=False)))
            bar = c.execute("SELECT last_bar FROM strategy_state WHERE slot=? AND account_key=?",(slot,key)).fetchone()
            return {**data, **({"last_bar":bar[0]} if bar else {})}

    def save_risk(self, slot, key, data):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            prior = c.execute("SELECT payload FROM account_risk WHERE account_key=?",(key,)).fetchone()
            old = json.loads(prior[0]) if prior else {}
            payload = {k:v for k,v in data.items() if k not in ("identity","last_bar")}
            payload["peak"] = max(float(old.get("peak",0)),float(payload.get("peak",0)))
            payload["blocked"] = bool(old.get("blocked") or payload.get("blocked"))
            payload["limits"] = self.tight_limits(old.get("limits",{}),payload.get("limits",{}))
            c.execute("INSERT OR REPLACE INTO account_risk VALUES (?,?)",(key,json.dumps(payload,allow_nan=False)))
            if data.get("last_bar"):
                c.execute("INSERT OR REPLACE INTO strategy_state VALUES (?,?,?)",(slot,key,data["last_bar"]))

    def import_history(self, key, rows, updated):
        with self.db() as c:
            c.execute("INSERT OR IGNORE INTO account_history VALUES (?,?,?)",
                      (key,updated,json.dumps(rows,allow_nan=False)))

    def event(self, slot, key, symbol, payload, event_id):
        with self.db() as c:
            c.execute("INSERT OR IGNORE INTO strategy_events VALUES (?,?,?,?,?,?)",
                      (event_id,slot,key,symbol,time.time(),json.dumps(payload,allow_nan=False)))

    def events(self, key, slot=None, limit=500):
        with self.db() as c:
            query="SELECT payload FROM strategy_events WHERE account_key=?"
            args=[key]
            if slot is not None:query+=" AND slot=?";args.append(slot)
            query+=" ORDER BY created DESC LIMIT ?";args.append(limit)
            return [json.loads(r[0]) for r in c.execute(query,args)]

    def snapshot(self, key, rows):
        # MT5 returns a rolling window. Keep previously observed deals when it moves.
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            prior=c.execute("SELECT payload FROM account_history WHERE account_key=?",(key,)).fetchone()
            old=json.loads(prior[0]) if prior else []
            merged={str(r["ticket"]):r for r in old if r.get("ticket") is not None}
            for row in rows:
                if row.get("ticket") is not None:merged[str(row["ticket"])]=row
            data=sorted(merged.values(),key=lambda r:(r.get("time_msc") or 0,r.get("ticket") or 0))
            c.execute("INSERT OR REPLACE INTO account_history VALUES (?,?,?)",(key,time.time(),json.dumps(data,allow_nan=False)))

    def history(self, key):
        with self.db() as c:
            r=c.execute("SELECT updated,payload FROM account_history WHERE account_key=?",(key,)).fetchone()
            return {"updated_at":r[0],"rows":json.loads(r[1])} if r else None

    def reserve(self,slot,key,bar,symbol,direction,request,link=None):
        uid=hashlib.sha256(f"{slot}|{key}|{symbol}|{bar}".encode()).hexdigest()[:24]
        now=time.time(); request={**request,"comment":"D"+uid[:22]}
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute(f"SELECT id FROM intents WHERE account_key=? AND status IN {UNRESOLVED}",(key,)).fetchone():
                raise RuntimeError("Unreconciled intent")
            if link and link.get("scalp_variant"):
                prior=c.execute("""SELECT i.id,i.status,i.result,l.payload FROM intent_links l
                    JOIN intents i ON i.id=l.intent_id WHERE l.account_key=? AND l.slot=?
                    AND l.symbol=? AND l.setup_id=?""",(key,slot,symbol,link["setup_id"])).fetchone()
                if prior:
                    result=json.loads(prior["result"]) if prior["result"] else {}
                    old=json.loads(prior["payload"])
                    attempts=c.execute("SELECT attempt,status FROM intent_preflights WHERE intent_id=? ORDER BY attempt",
                                       (prior["id"],)).fetchall()
                    if (prior["status"]!="CANCELLED" or result.get("reason")!="QUOTE_CHANGED_BEFORE_SEND"
                        or old.get("candidate_id")!=link.get("candidate_id") or not attempts or len(attempts)>=3
                        or any(a["status"]!="CANCELLED" for a in attempts)):
                        return None
                    uid=prior["id"];request={**request,"comment":"D"+uid[:22]}
                    c.execute("UPDATE intents SET status='RESERVED',updated=?,request=?,result=NULL WHERE id=?",
                              (now,json.dumps(request,allow_nan=False),uid))
                    c.execute("UPDATE intent_links SET payload=? WHERE intent_id=?",(json.dumps(link,allow_nan=False),uid))
                    c.execute("INSERT INTO intent_preflights VALUES (?,?,?,?,?,NULL)",
                              (uid,len(attempts)+1,json.dumps(link,allow_nan=False),json.dumps(request,allow_nan=False),"RESERVED"))
                    return uid
            if c.execute("SELECT id FROM intents WHERE account_key=? AND symbol=? AND bar=?",(key,symbol,bar)).fetchone():
                return None
            if link and c.execute("SELECT intent_id FROM intent_links WHERE account_key=? AND slot=? AND symbol=? AND setup_id=?",
                                  (key,slot,symbol,link["setup_id"])).fetchone():
                return None
            try:
                c.execute("INSERT INTO intents VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (uid,slot,key,bar,symbol,direction,"RESERVED",now,now,json.dumps(request,allow_nan=False),None))
            except sqlite3.IntegrityError: return None
            if link:
                c.execute("INSERT INTO intent_links VALUES (?,?,?,?,?,?)",
                          (uid,key,slot,symbol,link["setup_id"],json.dumps(link,allow_nan=False)))
                if link.get("scalp_variant"):
                    c.execute("INSERT INTO intent_preflights VALUES (?,?,?,?,?,NULL)",
                              (uid,1,json.dumps(link,allow_nan=False),json.dumps(request,allow_nan=False),"RESERVED"))
        return uid

    def transition(self,uid,old,new,result=None):
        if (old,new) not in {("RESERVED","CANCELLED"),("RESERVED","CHECK_REJECTED"),("RESERVED","SENDING"),
            ("SENDING","FILLED"),("SENDING","UNKNOWN"),("SENDING","RECONCILED"),("UNKNOWN","RECONCILED")}:
            raise ValueError("Invalid intent transition")
        with self.db() as c:
            n=c.execute("UPDATE intents SET status=?,updated=?,result=? WHERE id=? AND status=?",
                (new,time.time(),json.dumps(result,allow_nan=False) if result is not None else None,uid,old)).rowcount
            if n!=1: raise RuntimeError("Intent state mismatch")
            c.execute("""UPDATE intent_preflights SET status=?,result=? WHERE intent_id=?
                AND attempt=(SELECT MAX(attempt) FROM intent_preflights WHERE intent_id=?)""",
                (new,json.dumps(result,allow_nan=False) if result is not None else None,uid,uid))

    def outstanding(self,slot,key):
        with self.db() as c:
            return [dict(x) for x in c.execute(f"SELECT * FROM intents WHERE account_key=? AND status IN {UNRESOLVED} ORDER BY created",(key,))]

    def rows(self,slot,limit=100,key=None):
        with self.db() as c:
            query="SELECT id,bar,symbol,direction,status,created,updated,request,result FROM intents WHERE slot=?"
            args=[slot]
            if key is not None:query+=" AND account_key=?";args.append(key)
            query+=" ORDER BY created DESC LIMIT ?";args.append(limit)
            a=[dict(x) for x in c.execute(query,args)]
        for r in a:
            r["request"]=json.loads(r["request"]); r["result"]=json.loads(r["result"]) if r["result"] else None
        return a

    def count_today(self,slot,key,start):
        with self.db() as c:
            return c.execute("SELECT COUNT(*) FROM intents WHERE account_key=? AND created>=? AND status IN ('SENDING','UNKNOWN','FILLED','RECONCILED')",(key,start)).fetchone()[0]
