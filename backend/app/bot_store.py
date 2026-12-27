"""Versioned local research store. Immutable records and atomic configuration revisions."""
import json, sqlite3, time, uuid
from contextlib import contextmanager
from pathlib import Path
from . import demo_state as state

SCHEMA = 1
MODES = ("OBSERVE","SHADOW","DEMO_AUTO","PAUSED")
DEFAULT = {"mode":"OBSERVE","policy":"DYNAMIC_RISK_V1","context_timeframes":["H4","H1"],
           "setup_timeframe":"H1","entry_timeframes":["M1","M3","M5"],"risk_mode":"MONEY",
           "risk_value":None,"cost_model":None,"profile_binding":None,"target_r":2.0,"version":"mtf-entry-2.0",
           "virtual_equity":None,"demo_direct":False}

def encode(x):
    return json.dumps(x, allow_nan=False, sort_keys=True, separators=(",",":"))

class BotStore:
    def __init__(self, path=None):
        self.path=Path(path or state.ROOT/"bots.sqlite")

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        try:
            c.execute("PRAGMA busy_timeout=10000")
            # Concurrent Windows workers can race while switching a new database to WAL.
            deadline=time.monotonic()+10
            while True:
                try:
                    if c.execute("PRAGMA journal_mode").fetchone()[0].lower()!="wal":
                        c.execute("PRAGMA journal_mode=WAL")
                    version=c.execute("PRAGMA user_version").fetchone()[0]
                    if version > SCHEMA:raise RuntimeError("UNSUPPORTED_BOT_SCHEMA")
                    if version < SCHEMA:
                        c.execute("BEGIN IMMEDIATE")
                        # Recheck after acquiring the write lock.
                        if c.execute("PRAGMA user_version").fetchone()[0] < SCHEMA:
                            c.execute("""CREATE TABLE IF NOT EXISTS configs(scope TEXT,slot TEXT,symbol TEXT,
                              revision INTEGER,payload TEXT,PRIMARY KEY(scope,slot,symbol))""")
                            c.execute("""CREATE TABLE IF NOT EXISTS records(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                              id TEXT UNIQUE,scope TEXT,slot TEXT,symbol TEXT,kind TEXT,created INTEGER,payload TEXT)""")
                            c.execute("CREATE INDEX IF NOT EXISTS bot_scope ON records(scope,slot,symbol,kind,seq)")
                            c.execute("""CREATE TABLE IF NOT EXISTS controls(scope TEXT,slot TEXT,symbol TEXT,
                              seq INTEGER,nonce TEXT,action TEXT,revision INTEGER,created INTEGER,
                              PRIMARY KEY(scope,slot,symbol))""")
                            c.execute("CREATE TABLE IF NOT EXISTS holdouts(dataset TEXT PRIMARY KEY, evaluation TEXT)")
                            c.execute("PRAGMA user_version=1")
                        c.commit()
                    break
                except sqlite3.OperationalError as exc:
                    c.rollback()
                    if not any(s in str(exc).lower() for s in ("locked","busy")) or time.monotonic()>=deadline:
                        raise
                    time.sleep(.05)
            with c:yield c
        finally:c.close()

    def config(self,scope,slot,symbol):
        with self.db() as c:
            row=c.execute("SELECT revision,payload FROM configs WHERE scope=? AND slot=? AND symbol=?",
                          (scope,slot,symbol)).fetchone()
        return {**DEFAULT,**(json.loads(row["payload"]) if row else {}),"revision":row["revision"] if row else 0}

    def save_config(self,scope,slot,symbol,revision,payload):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT revision FROM configs WHERE scope=? AND slot=? AND symbol=?",(scope,slot,symbol)).fetchone()
            if (row[0] if row else 0)!=revision:raise ValueError("CONFIG_REVISION_CONFLICT")
            rev=revision+1
            c.execute("INSERT OR REPLACE INTO configs VALUES(?,?,?,?,?)",(scope,slot,symbol,rev,encode(payload)))
            c.execute("DELETE FROM controls WHERE scope=? AND slot=? AND symbol=?",(scope,slot,symbol))
            self._append(c,scope,slot,symbol,"config",f"config:{scope}:{slot}:{symbol}:{rev}",{"revision":rev,**payload})
            return rev

    @staticmethod
    def _append(c,scope,slot,symbol,kind,uid,payload):
        c.execute("INSERT OR IGNORE INTO records(id,scope,slot,symbol,kind,created,payload) VALUES(?,?,?,?,?,?,?)",
                  (uid,scope,slot,symbol,kind,int(time.time()*1000),encode(payload)))

    def append(self,scope,slot,symbol,kind,uid,payload):
        with self.db() as c:self._append(c,scope,slot,symbol,kind,uid,payload)

    def page(self,scope,slot,symbol,kind,limit=50,before=0):
        with self.db() as c:
            rows=c.execute("""SELECT seq,id,created,payload FROM records WHERE scope=? AND slot=?
               AND symbol=? AND kind=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?""",
               (scope,slot,symbol,kind,before,before,limit+1)).fetchall()
        return {"rows":[{**json.loads(r["payload"]),"id":r["id"],"created":r["created"]} for r in rows[:limit]],
                "next_cursor":rows[limit-1]["seq"] if len(rows)>limit else None}

    def get(self,scope,slot,symbol,kind,uid):
        with self.db() as c:
            r=c.execute("SELECT payload FROM records WHERE scope=? AND slot=? AND symbol=? AND kind=? AND id=?",
                        (scope,slot,symbol,kind,uid)).fetchone()
        return json.loads(r[0]) if r else None

    def control(self,scope,slot,symbol,nonce,action,revision):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            r=c.execute("SELECT revision FROM configs WHERE scope=? AND slot=? AND symbol=?",(scope,slot,symbol)).fetchone()
            if not r or r[0]!=revision:raise ValueError("CONFIG_REVISION_CONFLICT")
            old=c.execute("SELECT seq FROM controls WHERE scope=? AND slot=? AND symbol=?",(scope,slot,symbol)).fetchone()
            seq=(old[0] if old else 0)+1
            c.execute("INSERT OR REPLACE INTO controls VALUES(?,?,?,?,?,?,?,?)",
                      (scope,slot,symbol,seq,nonce,action,revision,int(time.time()*1000)))
            return seq

    def command(self,scope,slot,symbol):
        with self.db() as c:
            r=c.execute("SELECT * FROM controls WHERE scope=? AND slot=? AND symbol=?",(scope,slot,symbol)).fetchone()
        return dict(r) if r else None

def validate_config(body, *, real=False):
    from .position_sizing import D
    from .quad_market import TIMEFRAMES
    from .mtf_market import ENTRY_TFS
    allowed=set(DEFAULT)
    if set(body)-allowed:raise ValueError("UNKNOWN_CONFIG_FIELD")
    c={**DEFAULT,**body}
    if c["mode"] not in MODES or c["policy"] not in ("LEGACY_FIXED","DYNAMIC_RISK_V1"):
        raise ValueError("INVALID_MODE")
    if real and c["mode"]=="DEMO_AUTO":raise ValueError("REAL_READ_ONLY")
    if type(c["demo_direct"]) is not bool:raise ValueError("INVALID_DEMO_DIRECT")
    if c["demo_direct"] and (real or c["mode"]!="DEMO_AUTO" or c["policy"]!="DYNAMIC_RISK_V1" or
                             c["version"]!="mtf-entry-2.0"):
        raise ValueError("DIRECT_DEMO_REQUIRES_V2_DEMO_AUTO")
    if c["policy"]=="LEGACY_FIXED" and c["mode"] in ("SHADOW","DEMO_AUTO"):raise ValueError("DYNAMIC_POLICY_REQUIRED")
    frames=c["context_timeframes"]
    if not isinstance(frames,list) or not 1<=len(frames)<=3 or any(not isinstance(t,str) or not TIMEFRAMES.get(t) for t in frames):
        raise ValueError("INVALID_CONTEXT_TIMEFRAME")
    if (not isinstance(c["setup_timeframe"],str) or not TIMEFRAMES.get(c["setup_timeframe"]) or
        not isinstance(c["entry_timeframes"],(list,tuple)) or tuple(c["entry_timeframes"])!=ENTRY_TFS):
        raise ValueError("INVALID_SETUP_OR_ENTRY_TIMEFRAME")
    import re
    if c["profile_binding"] is not None and not (isinstance(c["profile_binding"],str) and
            re.fullmatch(r"[a-f0-9]{24}",c["profile_binding"])):
        raise ValueError("INVALID_PROFILE_BINDING")
    if c["risk_mode"] not in ("MONEY","EQUITY_PERCENT") or not (
            c["version"] in ("mtf-entry-1.0","mtf-entry-2.0") or isinstance(c["version"],str) and
            re.fullmatch(r"bot-[a-f0-9]{16}",c["version"])):
        raise ValueError("INVALID_RISK_OR_VERSION")
    if c["risk_value"] is not None and D(c["risk_value"])<=0:raise ValueError("INVALID_RISK_INPUT")
    if c["virtual_equity"] is not None and (not real or D(c["virtual_equity"])<=0):
        raise ValueError("INVALID_VIRTUAL_EQUITY")
    if c["policy"]=="DYNAMIC_RISK_V1" and c["mode"] in ("SHADOW","DEMO_AUTO") and c["risk_value"] is None:
        raise ValueError("RISK_BUDGET_REQUIRED")
    if not 0<D(c["target_r"])<=10:raise ValueError("INVALID_EXIT_POLICY")
    costs=c["cost_model"]
    if costs is not None:
        keys=("commission_per_lot","fee_per_lot","swap_reserve_per_lot","slippage_ticks")
        from .demo_cost_assumption import MODEL
        assumed=not real and costs==MODEL
        if not assumed and (not isinstance(costs,dict) or set(costs)!=set(keys)|{"verified"} or costs["verified"] is not True):
            raise ValueError("COST_MODEL_UNVERIFIED")
        if any(D(costs[k])<0 for k in keys):raise ValueError("INVALID_COST_MODEL")
    return c
