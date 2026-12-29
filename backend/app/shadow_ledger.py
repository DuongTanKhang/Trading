"""Transactional admission and persistent controls for isolated simulation books."""
import json
import time
import uuid
from .analysis_trace import stable_id
from .bot_store import encode

RUNNING = "SHADOW_RUNNING"
PAUSED = "SHADOW_PAUSED"
KILLED = "SHADOW_KILLED"


def cohort_key(key,style,variant,lane):
    return stable_id("shadow-cohort-v2", key, lane, style or "LEGACY", variant or "BASELINE", "DEFAULT")


def resolve_ledger(store, key, *, style, variant, lane, initial, costs, profile, legacy=None):
    """Keep the default cohort across saves, mode changes and worker restarts.

    An existing V3.6 ledger can be adopted without rewriting any historical row.
    Changed costs or instrument binding require an explicit new cohort.
    """
    uid = cohort_key(key,style,variant,lane)
    store.backup_before_shadow_v361()
    payload = {"ledger": legacy or stable_id("shadow-ledger-v2", uid), "cohort": "DEFAULT",
               "initial_equity": str(initial), "cost_hash": stable_id("shadow-cost", costs),
               "profile": profile, "style": style or "LEGACY", "variant": variant or "BASELINE",
               "lane": lane}
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        store._append(db, *key, "shadow-cohort", uid, payload)
        pointer=db.execute("SELECT payload FROM records WHERE id=?",(stable_id("shadow-cohort-current",uid),)).fetchone()
        if pointer:uid=json.loads(pointer[0])["cohort_record"]
        row = db.execute("SELECT payload FROM records WHERE id=?", (uid,)).fetchone()
    saved = json.loads(row[0])
    compatible = saved["cost_hash"] == payload["cost_hash"] and saved.get("profile") == profile
    return saved, compatible


def new_cohort(store,key,*,style,variant,lane,initial,costs,profile,revision,expected_ledger):
    """Explicit new research capital. Preserve all old books and configuration history."""
    from .position_sizing import D
    amount=D(initial)
    if amount<=0 or not profile or not costs:raise ValueError("INVALID_SHADOW_COHORT")
    store.backup_before_shadow_v361()
    base=cohort_key(key,style,variant,lane)
    pointer_id=stable_id("shadow-cohort-current",base)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        cfg=db.execute("SELECT revision,payload FROM configs WHERE scope=? AND slot=? AND symbol=?",key).fetchone()
        if not cfg or cfg["revision"]!=revision:raise ValueError("CONFIG_REVISION_CONFLICT")
        config=json.loads(cfg["payload"])
        if config.get("mode")!="SHADOW":raise ValueError("SHADOW_MODE_REQUIRED")
        ptr=db.execute("SELECT payload FROM records WHERE id=?",(pointer_id,)).fetchone()
        current=json.loads(ptr[0])["cohort_record"] if ptr else base
        old=db.execute("SELECT payload FROM records WHERE id=?",(current,)).fetchone()
        if not old or json.loads(old[0])["ledger"]!=expected_ledger:raise ValueError("SHADOW_COHORT_CHANGED")
        ident=uuid.uuid4().hex
        record=stable_id("shadow-cohort-explicit",base,ident)
        ledger=stable_id("shadow-ledger-v2",record)
        payload={"ledger":ledger,"cohort":ident,"initial_equity":str(amount),"cost_hash":stable_id("shadow-cost",costs),
                 "profile":profile,"style":style or "LEGACY","variant":variant or "BASELINE","lane":lane}
        store._append(db,*key,"shadow-cohort",record,payload)
        if ptr:db.execute("UPDATE records SET payload=? WHERE id=?",(encode({"cohort_record":record}),pointer_id))
        else:store._append(db,*key,"shadow-cohort-current",pointer_id,{"cohort_record":record})
        db.execute("UPDATE configs SET revision=? WHERE scope=? AND slot=? AND symbol=?",(revision+1,*key))
        store._append(db,*key,"shadow-cohort-event",stable_id("shadow-cohort-event",record),{"previous_ledger":expected_ledger,"ledger":ledger,
            "initial_equity":str(amount),"revision":revision+1,"reason":"USER_CREATED"})
    return {"ledger":ledger,"revision":revision+1}


def control_id(ledger):
    return stable_id("shadow-control", ledger)

def slot_control_id(key):
    return "slot:" + stable_id("shadow-slot", key)

def control_state(store, key, ledger):
    row = store.get(*key, "shadow-control", control_id(ledger))
    return (row or {}).get("state", RUNNING)


def set_control(store, key, ledger, action, revision=None):
    states = {"PAUSE": PAUSED, "KILL": KILLED, "RESUME": RUNNING}
    if action not in states or not ledger:
        raise ValueError("INVALID_SHADOW_CONTROL")
    uid = control_id(ledger)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if revision is not None:
            cfg=db.execute("SELECT revision FROM configs WHERE scope=? AND slot=? AND symbol=?",key).fetchone()
            if not cfg or cfg[0]!=revision:raise ValueError("CONFIG_REVISION_CONFLICT")
        row = db.execute("SELECT payload FROM records WHERE id=? AND scope=? AND slot=? AND symbol=?",
                         (uid, *key)).fetchone()
        old = json.loads(row[0]) if row else {"state": RUNNING, "sequence": 0}
        seq = old["sequence"] + 1
        value = {"ledger": ledger, "state": states[action], "sequence": seq}
        if row:
            db.execute("UPDATE records SET payload=? WHERE id=?", (encode(value), uid))
        else:
            store._append(db, *key, "shadow-control", uid, value)
        store._append(db, *key, "shadow-control-event", stable_id(uid, seq),
                      {**value, "action": action, "previous": old["state"]})
        if action=="KILL":
            rows=db.execute("""SELECT id,payload FROM records WHERE scope=? AND slot=? AND symbol=?
                AND kind='shadow-checkpoint'""",key).fetchall()
            for r in rows:
                checkpoint_value=json.loads(r["payload"])
                if checkpoint_value.get("position_state")=="OPEN":
                    checkpoint_value["position_reason"]="CONTROL_KILL_CHECKPOINT"
                    db.execute("UPDATE records SET payload=? WHERE id=?",(encode(checkpoint_value),r["id"]))
    return value


def checkpoint_id(journey):
    return stable_id("shadow-checkpoint", journey)


def open_ledgers(store, key, compare_style=None):
    """Find scoped simulated fills without a corresponding close."""
    with store.db() as db:
        rows=db.execute("""SELECT kind,id,payload FROM records WHERE scope=? AND slot=? AND symbol=?
            AND kind IN ('journey','closed')""",key).fetchall()
    closed=set()
    journeys=[]
    for row in rows:
        p=json.loads(row["payload"])
        if row["kind"]=="closed":
            if p.get("data_quality")=="COMPLETE":closed.add(p.get("journey_id"))
        elif p.get("mode")=="SHADOW" and p.get("virtual_ledger"):
            namespace=p.get("namespace") or ""
            belongs=(namespace.startswith("compare:"+compare_style) if compare_style else
                     not namespace.startswith("compare:"))
            if belongs:journeys.append((row["id"],p["virtual_ledger"]))
    return {ledger for uid,ledger in journeys if uid not in closed}


def checkpoint(store, key, trade, state, reason, *, db=None):
    """Update a recoverable checkpoint without changing the original journey."""
    value = {**trade, "position_state": state, "position_reason": reason}
    uid = checkpoint_id(trade["id"])
    def write(c):
        row = c.execute("SELECT id FROM records WHERE id=?", (uid,)).fetchone()
        if row:
            c.execute("UPDATE records SET payload=? WHERE id=?", (encode(value), uid))
            from .shadow_metrics import increment
            increment("db_writes")
        else:
            store._append(c, *key, "shadow-checkpoint", uid, value)
    if db is not None:
        write(db)
    else:
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            write(c)


def admit(store, key, ledger, trade, max_daily_entries, day_start, day_end):
    """Serialize control, dedup, open-position and daily-fill checks with insertion."""
    tid = trade["id"]
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for control in (ledger,slot_control_id(key)):
            row = db.execute("SELECT payload FROM records WHERE id=?", (control_id(control),)).fetchone()
            if row and json.loads(row[0])["state"] != RUNNING:
                return "SHADOW_CONTROL_PAUSED"
        if trade.get("config_revision") is not None:
            cfg=db.execute("SELECT revision FROM configs WHERE scope=? AND slot=? AND symbol=?",key).fetchone()
            if not cfg or cfg[0]!=trade["config_revision"]:return "SHADOW_CONFIG_CHANGED"
        if db.execute("SELECT 1 FROM records WHERE id=?", (tid,)).fetchone():
            return "DUPLICATE_SETUP"
        rows = db.execute("""SELECT id,kind,payload FROM records WHERE scope=? AND slot=? AND symbol=?
            AND kind IN ('journey','closed','skipped') AND json_extract(payload,'$.virtual_ledger')=?""",
                          (*key, ledger)).fetchall()
        journeys, closed = [], set()
        for r in rows:
            p = json.loads(r["payload"])
            if p.get("mode") != "SHADOW":
                continue
            # V3.6 committed journeys predate fill_type. They are still fills when
            # the original scoped journey has an opening time and plan.
            filled=(r["kind"]=="journey" and p.get("opened") is not None and p.get("plan_id")
                    and p.get("fill_type","SIMULATED_FILL")=="SIMULATED_FILL")
            if filled and p.get("setup_id")==trade["setup_id"]:
                return "DUPLICATE_SETUP"
            # A skipped setup must not be entered later after a position closes.
            if p.get("skipped_journey_id") == tid:
                return p.get("reason", "DUPLICATE_SETUP")
            if r["kind"]=="closed" and p.get("journey_id") and p.get("data_quality")=="COMPLETE":
                closed.add(p["journey_id"])
            elif filled:
                journeys.append(r["id"] if "id" not in p else p["id"])
        # Read opened timestamps from the original fill only.
        opened = [json.loads(r["payload"]) for r in rows if r["id"] in journeys]
        pending=any((lambda r: r and json.loads(r[0]).get("position_state") in
                    ("SUSPENDED_NO_FEED","UNRESOLVED_PATH"))(
                    db.execute("SELECT payload FROM records WHERE id=?",(checkpoint_id(j),)).fetchone())
                    for j in journeys if j not in closed)
        if pending:
            reason="SHADOW_RECOVERY_PENDING"
        elif max_daily_entries is not None and sum(day_start <= int(p["opened"]) < day_end for p in opened) >= max_daily_entries:
            reason = "DAILY_ENTRY_CAP"
        elif any(j not in closed for j in journeys):
            reason = "SHADOW_POSITION_OPEN"
        else:
            store._append(db, *key, "journey", tid, trade)
            checkpoint(store, key, trade, "OPEN", "SIMULATED_FILL_CREATED", db=db)
            return None
        store._append(db, *key, "skipped", stable_id("shadow-skip", tid),
                      {"mode": "SHADOW", "virtual_ledger": ledger, "skipped_journey_id": tid,
                       "setup_id": trade["setup_id"], "candidate_id": trade["candidate_id"],
                       "version": trade["version"], "cohort": trade.get("cohort"), "reason": reason})
        return reason
