"""Import an operator-reviewed broker schedule for a discovered account/specification."""
import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.research_evidence import EvidenceStore
from app.position_sizing import D
from app.analysis_trace import stable_id
import time

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("file",type=Path)
parser.add_argument("--confirm",required=True,choices=["APPROVE BROKER SCHEDULE"])
args=parser.parse_args()
data=json.loads(args.file.read_text(encoding="utf-8-sig"))
keys=("commission_per_lot","fee_per_lot","swap_reserve_per_lot","slippage_ticks")
if set(data)!={"cost_scope","fingerprint","currency","source_ref","valid_until_msc",*keys}:
    raise SystemExit("Unexpected or missing schedule fields")
url=urlparse(data["source_ref"])
if url.scheme!="https" or not url.hostname or int(data["valid_until_msc"])<=int(time.time()*1000):
    raise SystemExit("A current HTTPS broker source is required")
if any(D(data[k])<0 for k in keys):raise SystemExit("Costs must be nonnegative")
store=EvidenceStore()
observed=store.latest("spec_observed",data["cost_scope"])
if not observed or observed.get("fingerprint")!=data["fingerprint"] or observed.get("currency")!=data["currency"]:
    raise SystemExit("Discover the matching instrument first")
payload={**data,"approved":True}
store.put("broker_schedule",data["cost_scope"],stable_id("schedule",payload),payload)
print("Reviewed schedule recorded. Request a new instrument check in Trading Studio.")
