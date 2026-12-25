"""Local IPC files. Only demo workers write telemetry; dashboard writes desired state."""
import json, os, tempfile, time
from pathlib import Path
from .advanced import IDS

ROOT=Path(os.getenv("STUDIO_STATE_DIR", str(Path(__file__).resolve().parents[1]/"data"/"demo")))
ROOT.mkdir(parents=True,exist_ok=True)

def path(slot,kind):
    if slot not in IDS or kind not in ("control","status","journal","ledger"):raise ValueError("Invalid slot")
    return ROOT/f"{slot}.{kind}.json"

def read(slot,kind,default=None):
    try:return json.loads(path(slot,kind).read_text(encoding="utf-8"))
    except (OSError,ValueError):return default

def read_strict(slot,kind,default=None):
    f=path(slot,kind)
    try:return json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:return default
    except (OSError,ValueError):raise RuntimeError("Local state unreadable; inspect before resuming") from None

def write(slot,kind,data):
    f=path(slot,kind)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=f.parent,delete=False) as out:
        json.dump(data,out,allow_nan=False)
        out.flush();os.fsync(out.fileno());temp=out.name
    try:
        for i in range(5):
            try: os.replace(temp,f); break
            except PermissionError:
                if i==4:raise
                time.sleep(.02)
    finally:
        Path(temp).unlink(missing_ok=True)

def command(slot,enabled):
    write(slot,"control",{"enabled":bool(enabled),"changed_at":time.time()})
    return {"slot":slot,"enabled":bool(enabled)}

def status(slot):
    v=read(slot,"status",{}) or {}
    age=time.time()-v.get("heartbeat",0)
    fresh=0<=age<=10
    return {"slot":slot,**v,"connected":bool(v.get("connected") and fresh),
            "heartbeat_age_sec":round(age,2) if v else None,
            "state":v.get("state","OFFLINE") if fresh else "OFFLINE",
            "requested":bool((read(slot,"control",{}) or {}).get("enabled",False))}
