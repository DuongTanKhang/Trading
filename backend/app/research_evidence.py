"""Account-scoped research evidence. Separate from broker credentials and legacy state."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import demo_state as state


class EvidenceStore:
    def __init__(self, path=None):
        self.path = Path(path or state.ROOT / "research-evidence-v2.sqlite")

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c=sqlite3.connect(self.path, timeout=10)
        try:
            with c:
                c.execute("""CREATE TABLE IF NOT EXISTS evidence (
                    kind TEXT, scope TEXT, revision TEXT, updated INTEGER, payload TEXT,
                    PRIMARY KEY(kind,scope,revision))""")
                c.execute("CREATE INDEX IF NOT EXISTS evidence_latest ON evidence(kind,scope,updated)")
                yield c
        finally:c.close()

    def put(self, kind, scope, revision, payload, at=None):
        stamp = int(time.time()*1000) if at is None else int(at)
        with self.db() as c:
            c.execute("INSERT OR REPLACE INTO evidence VALUES(?,?,?,?,?)",
                      (kind, scope, revision, stamp, json.dumps(payload, allow_nan=False, sort_keys=True)))

    def latest(self, kind, scope):
        with self.db() as c:
            row = c.execute("SELECT payload FROM evidence WHERE kind=? AND scope=? ORDER BY updated DESC, rowid DESC LIMIT 1",
                            (kind, scope)).fetchone()
        return json.loads(row[0]) if row else None

    def rows(self, kind, scope, limit=100):
        with self.db() as c:
            rows = c.execute("SELECT payload FROM evidence WHERE kind=? AND scope=? ORDER BY updated DESC LIMIT ?",
                             (kind, scope, limit)).fetchall()
        return [json.loads(row[0]) for row in rows]
