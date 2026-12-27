"""Record an independently reviewed opening-equity statement for one broker day."""
import argparse
import json
import re
import sys
import time
import hashlib
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from app.advanced import IDS
from app.analysis_trace import stable_id
from app.bot_store import BotStore
from app.daily_target import Decimal
from app.session_calendar import load_calendar
from app.scalp_policy import SCALP_POLICIES
from app.trading_styles import TradingStyle

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("statement",type=Path)
parser.add_argument("--confirm",required=True,choices=["APPROVE OPENING EQUITY"])
parser.add_argument("--real-research",action="store_true")
parser.add_argument("--source-document",type=Path,help="Reviewed broker statement supporting DEMO opening equity")
args=parser.parse_args()
row=json.loads(args.statement.read_text(encoding="utf-8-sig"))
scope,slot,symbol,style,variant,mode,day=(row.get(k) for k in
    ("account_key","slot","symbol","style","variant","mode","trading_day"))
if (not isinstance(scope,str) or not re.fullmatch(r"[a-f0-9]{64}",scope) or slot not in IDS
    or not isinstance(symbol,str) or not symbol or style not in {s.value for s in TradingStyle}
    or variant not in ("",*SCALP_POLICIES) or (variant and style!="SCALPING")
    or mode not in ("DEMO","SHADOW") or (args.real_research and mode!="SHADOW")
    or row.get("verified") is not True or not str(row.get("source") or "").strip()):
    raise SystemExit("Invalid scope or unverified statement")
cal=load_calendar(scope,symbol,int(time.time()*1000))
starts=[s.start_msc for s in cal.sessions if s.trading_day==day] if cal else []
if not starts or row.get("as_of_msc")!=min(starts):raise SystemExit("Verified day boundary required")
equity=Decimal(str(row.get("equity")))
if not equity.is_finite() or equity<=0:raise SystemExit("Invalid equity")
key=(scope,slot,symbol)
source_hash=None
if mode=="DEMO":
    if not args.source_document:raise SystemExit("Reviewed source document required for DEMO")
    document=args.source_document.read_bytes()
    if not document:raise SystemExit("Empty source document")
    source_hash=hashlib.sha256(document).hexdigest()
uid=stable_id("daily-target-equity",(*key,style,variant,mode,day))
store=BotStore()
if args.real_research:
    from app.demo_state import ROOT
    store=BotStore(ROOT/"bots-real.sqlite")
prior=store.get(*key,"daily-target-equity",uid)
if prior and Decimal(prior["equity"])!=equity:raise SystemExit("An immutable baseline already exists")
if mode=="DEMO":
    currency=row.get("currency")
    if not isinstance(currency,str) or not currency.strip():raise SystemExit("Account currency required")
    account_key=(scope,"ACCOUNT",currency)
    risk_id=stable_id("broker-day-equity",*account_key,day)
    prior=store.get(*account_key,"broker-day-equity",risk_id)
    if prior and Decimal(prior["equity"])!=equity:
        raise SystemExit("An immutable broker-day risk baseline already exists")
store.append(*key,"daily-target-equity",uid,{"equity":str(equity),"observed_at_msc":row["as_of_msc"],
             "source":row["source"],"source_hash":source_hash,"verification":"REVIEWED_STATEMENT"})
if mode=="DEMO":
    store.append(*account_key,"broker-day-equity",risk_id,{"equity":str(equity),"currency":currency,"observed_at_msc":row["as_of_msc"],
                 "source":row["source"],"source_hash":source_hash,"verification":"REVIEWED_STATEMENT"})
print("Opening equity recorded for the selected scope.")
