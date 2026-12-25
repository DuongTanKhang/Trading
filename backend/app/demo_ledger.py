"""Local durable demo intent journal. SQLite WAL, unique account/slot/bar.
No broker write methods here. SENDING/UNKNOWN cannot be retried automatically.
"""
from __future__ import annotations
import hashlib,json,sqlite3,time
from contextlib import contextmanager
from . import demo_state as state

TERMINAL={"FILLED","CHECK_REJECTED","CANCELLED","RECONCILED"}
class IntentLedger:
    def __init__(self,db_path=None):
        self.path=db_path or state.ROOT/"intents.sqlite"
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("""CREATE TABLE IF NOT EXISTS intents(
              id TEXT PRIMARY KEY,slot TEXT NOT NULL,account_key TEXT NOT NULL,
              bar TEXT NOT NULL,symbol TEXT NOT NULL,direction INTEGER NOT NULL,
              status TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,
              request TEXT NOT NULL,result TEXT,
              UNIQUE(slot,account_key,symbol,bar))""")
    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=5);c.row_factory=sqlite3.Row
        c.execute("PRAGMA busy_timeout=5000")
        try:
            with c:yield c
        finally:c.close()
    @staticmethod
    def account_key(server,login):return hashlib.sha256(f"{server}:{login}".encode()).hexdigest()
    def reserve(self,slot,key,bar,symbol,direction,request):
        uid=hashlib.sha256(f"{slot}|{key}|{symbol}|{bar}".encode()).hexdigest()[:24]
        now=time.time();request={**request,"comment":"D"+uid[:22]}
        with self.db() as c:
            prior=c.execute("SELECT id FROM intents WHERE slot=? AND account_key=? AND status IN ('SENDING','UNKNOWN','RESERVED')",(slot,key)).fetchone()
            if prior:raise RuntimeError("Unreconciled intent")
            try:c.execute("INSERT INTO intents VALUES(?,?,?,?,?,?,?,?,?,?,?)",(uid,slot,key,bar,symbol,direction,"RESERVED",now,now,json.dumps(request,allow_nan=False),None))
            except sqlite3.IntegrityError:return None
        return uid
    def transition(self,uid,old,new,result=None):
        if (old,new) not in {("RESERVED","CANCELLED"),("RESERVED","CHECK_REJECTED"),("RESERVED","SENDING"),("SENDING","FILLED"),("SENDING","UNKNOWN"),("SENDING","RECONCILED"),("UNKNOWN","RECONCILED")}:
            raise ValueError("Invalid intent transition")
        with self.db() as c:
            n=c.execute("UPDATE intents SET status=?,updated=?,result=? WHERE id=? AND status=?",(new,time.time(),json.dumps(result,allow_nan=False) if result is not None else None,uid,old)).rowcount
            if n!=1:raise RuntimeError("Intent state mismatch")
    def outstanding(self,slot,key):
        with self.db() as c:return [dict(x) for x in c.execute("SELECT * FROM intents WHERE slot=? AND account_key=? AND status IN ('SENDING','UNKNOWN','RESERVED') ORDER BY created",(slot,key))]
    def rows(self,slot,limit=100):
        with self.db() as c:
            a=[dict(x) for x in c.execute("SELECT id,bar,symbol,direction,status,created,updated,request,result FROM intents WHERE slot=? ORDER BY created DESC LIMIT ?",(slot,limit))]
        for r in a:
            r["request"]=json.loads(r["request"]);r["result"]=json.loads(r["result"]) if r["result"] else None
        return a
    def count_today(self,slot,key,start):
        # Count all possible sends including uncertain; conservative cap.
        with self.db() as c:return c.execute("SELECT COUNT(*) FROM intents WHERE slot=? AND account_key=? AND created>=? AND status IN ('SENDING','UNKNOWN','FILLED','RECONCILED')",(slot,key,start)).fetchone()[0]
