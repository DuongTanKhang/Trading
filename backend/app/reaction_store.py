"""Append-only reaction journal and transition checkpoints. No tick writes."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class ReactionStore:
    def __init__(self, path: Path):
        self.path = path
        self.ready = False

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            deadline = time.monotonic()+10
            while not self.ready:
                try:
                    if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                        db.execute("PRAGMA journal_mode=WAL")
                    db.executescript("""
          CREATE TABLE IF NOT EXISTS reaction_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
            account_key TEXT NOT NULL, slot TEXT NOT NULL, symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL, detected INTEGER NOT NULL, payload TEXT NOT NULL
          );
          CREATE INDEX IF NOT EXISTS reaction_scope ON reaction_events
            (account_key,slot,symbol,timeframe,seq);
          CREATE TABLE IF NOT EXISTS reaction_checkpoints (
            account_key TEXT NOT NULL, slot TEXT NOT NULL, zone_id TEXT NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(account_key,slot,zone_id)
          );
                    """)
                    self.ready = True
                except sqlite3.OperationalError as exc:
                    if not any(s in str(exc).lower() for s in ("locked", "busy")) or time.monotonic() >= deadline:
                        raise
                    time.sleep(.05)
            with db:
                yield db
        finally:
            db.close()

    def append(self, scope, event, checkpoint, ended=False):
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO reaction_events
              (id,account_key,slot,symbol,timeframe,detected,payload) VALUES(?,?,?,?,?,?,?)""",
              (event["id"], scope.account_key, scope.slot, scope.symbol, scope.timeframe,
               event["detected_at_msc"], json.dumps(event, allow_nan=False)))
            if ended:
                db.execute("DELETE FROM reaction_checkpoints WHERE account_key=? AND slot=? AND zone_id=?",
                           (scope.account_key, scope.slot, event["zone_id"]))
            else:
                db.execute("INSERT OR REPLACE INTO reaction_checkpoints VALUES(?,?,?,?)",
                           (scope.account_key, scope.slot, event["zone_id"],
                            json.dumps(checkpoint, allow_nan=False)))

    def checkpoints(self, account, slot):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM reaction_checkpoints WHERE account_key=? AND slot=?", (account, slot))]

    def page(self, account, slot, symbol, timeframe, limit=50, cursor=0):
        with self.connect() as db:
            rows = db.execute("""SELECT seq,payload FROM reaction_events
              WHERE account_key=? AND slot=? AND symbol=? AND timeframe=? AND (?=0 OR seq<?)
              ORDER BY seq DESC LIMIT ?""", (account, slot, symbol, timeframe, cursor, cursor, limit+1)).fetchall()
        return {"rows": [json.loads(row[1]) for row in rows[:limit]],
                "next_cursor": rows[limit-1][0] if len(rows)>limit else None}

    def prune(self, before_msc):
        # Checkpoints remain available for interruption after a restart.
        with self.connect() as db:
            db.execute("DELETE FROM reaction_events WHERE detected<?", (before_msc,))
