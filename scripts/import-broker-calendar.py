"""Install a reviewed, dated broker calendar without replacing other account scopes."""
import argparse
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.session_calendar import parse_calendar, calendar_digest
from app.research_evidence import EvidenceStore
import hashlib
from app.demo_state import ROOT
from app.process_lock import FileLock

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("file",type=Path)
parser.add_argument("--source-document",type=Path,required=True,
                    help="Locally reviewed broker document corresponding to the source URL")
parser.add_argument("--confirm",required=True,choices=["APPROVE DATED CALENDAR"])
args=parser.parse_args()
rows=json.loads(args.file.read_text(encoding="utf-8-sig"))
now=int(time.time()*1000)
document=args.source_document.read_bytes()
if not document:raise SystemExit("Empty source document")
source_hash=hashlib.sha256(document).hexdigest()
if not isinstance(rows,list) or not rows:raise SystemExit("Expected a nonempty calendar array")
for row in rows:
    if not parse_calendar(row,row.get("account_key"),row.get("symbol"),now):
        raise SystemExit("Invalid or unverified calendar")
    if not row.get("account_key") or not row.get("symbol"):raise SystemExit("Account and symbol required")
    from urllib.parse import urlparse
    source=urlparse(row["source"])
    if source.scheme!="https" or not source.hostname:raise SystemExit("A broker HTTPS source is required")
    row.update(source_hash=source_hash,verified_at_msc=now,known_at_msc=max(row["known_at_msc"],now),kind="DATED")
path=ROOT/"broker-calendars.json"
lock=FileLock(ROOT/"broker-calendars.lock")
if not lock.acquire():raise SystemExit("Calendar import already running")
try:
    prior=json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
    scopes={(r["account_key"],r["symbol"]) for r in rows}
    if len(scopes)!=len(rows):raise SystemExit("Duplicate account and symbol")
    merged=[r for r in prior if (r["account_key"],r["symbol"]) not in scopes]+rows
    if path.exists():
        backup=path.with_name(path.name+"."+uuid.uuid4().hex+".bak")
        shutil.copy2(path,backup)
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    try:
        tmp.write_text(json.dumps(merged,allow_nan=False,indent=2),encoding="utf-8")
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)
finally:lock.release()
store=EvidenceStore()
for row in rows:
    store.put("calendar_approval",calendar_digest(row),source_hash,
              {"source":"OPERATOR_REVIEWED_DOCUMENT","source_hash":source_hash,"verified_at_msc":now})
print("Dated calendar recorded. Refresh the instrument in Trading Studio.")
