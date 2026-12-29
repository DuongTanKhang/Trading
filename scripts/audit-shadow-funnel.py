"""Read-only scoped audit. Does not open account configuration or print account keys."""
import argparse
import collections
import datetime as dt
import json
import pathlib
import sqlite3
import hashlib

def read_db(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    return db

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",type=pathlib.Path,default=pathlib.Path(__file__).resolve().parents[1]/"backend/data/demo")
    parser.add_argument("--real",action="store_true")
    args=parser.parse_args()
    tz=dt.timezone(dt.timedelta(hours=7))
    now=dt.datetime.now(tz)
    midnight=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()*1000)
    suffix="-real" if args.real else ""
    with read_db(args.data/("bots"+suffix+".sqlite")) as bots, read_db(args.data/("bots-reactions"+suffix+".sqlite")) as reactions:
        for slot in ("wyckoff","smc","elliott","hybrid"):
            path=args.data/(slot+".bot.json")
            if not path.exists():continue
            snap=json.loads(path.read_text(encoding="utf-8-sig"))
            status_path=args.data/(slot+(".real" if args.real else "")+".status.json")
            status=json.loads(status_path.read_text(encoding="utf-8-sig")) if status_path.exists() else {}
            key=(snap.get("account_key"),slot,snap.get("symbol"))
            if not all(key):continue
            config=bots.execute("SELECT payload FROM configs WHERE scope=? AND slot=? AND symbol=?",key).fetchone()
            cfg=json.loads(config[0]) if config else {}
            starts=bots.execute("SELECT created FROM records WHERE scope=? AND slot=? AND symbol=? AND kind='shadow-start' AND created>=? ORDER BY created",(*key,midnight)).fetchall()
            start=starts[0][0] if starts else midnight
            records=bots.execute("SELECT kind,payload FROM records WHERE scope=? AND slot=? AND symbol=? AND created>=?",(*key,start)).fetchall()
            kinds=collections.Counter(r["kind"] for r in records)
            reasons=collections.Counter()
            for row in records:
                if row["kind"] in ("decision","skipped"):
                    data=json.loads(row["payload"])
                    reasons[data.get("reason") or data.get("state") or "UNKNOWN"]+=1
            events=reactions.execute("SELECT payload FROM reaction_events WHERE account_key=? AND slot=? AND symbol=? AND detected>=?",(*key,start)).fetchall()
            phases=collections.Counter(json.loads(r[0]).get("phase","UNKNOWN") for r in events)
            print(json.dumps({"slot":slot,"symbol":key[2],"from":dt.datetime.fromtimestamp(start/1000,tz).isoformat(),
                "start_basis":"FIRST_SHADOW_START_RECORD" if starts else "LOCAL_MIDNIGHT",
                "mode":snap.get("mode"),"style":snap.get("trading_style"),"version":snap.get("version"),
                "scope_ref":hashlib.sha256(str(key[0]).encode()).hexdigest()[:12],
                "scalp_variant":cfg.get("scalp_variant"),"confirmation":cfg.get("scalp_confirmation"),
                "research_variant":cfg.get("research_entry_variant"),"session_policy":cfg.get("session_policy"),
                "risk_mode":cfg.get("risk_mode"),"risk_value":cfg.get("risk_value"),
                "profile_bound":bool(cfg.get("profile_binding")),"native_present":bool(snap.get("native_session")),
                "feed":status.get("connection_state"),"market_state":status.get("market_state"),
                "time_verification":(status.get("time_verification") or {}).get("status"),
                "calendar":snap.get("calendar_verification"),
                "spread":(snap.get("spread_snapshot") or {}).get("decision_code"),
                "kpi_mode":cfg.get("daily_target_mode"),"records":dict(kinds),
                "reasons":reasons.most_common(10),"reaction_phases":dict(phases),
                "limit":"Reaction history is account/slot/symbol scoped; older events lack config revision. Decision counts are transitions, not ticks."},
                ensure_ascii=False))

if __name__=="__main__":main()
