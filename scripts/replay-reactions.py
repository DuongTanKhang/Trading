"""Read-only research replay. Supply timestamped observed ticks as JSON Lines."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"backend"))
from app.advanced import analyze_with_insight
from app.data import parse_csv
from app.reaction_replay import replay
from app.reaction_store import ReactionStore
from app.strategy_zones import ReactionScope
from app.strategies import validate_params


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--bars", type=Path, required=True, help="Closed OHLC CSV, timestamps at bar open")
    p.add_argument("--ticks", type=Path, help="JSONL with tick_msc, bar_open_msc, price, price_basis")
    p.add_argument("--slot", choices=("wyckoff","smc","elliott","hybrid"), default="smc")
    p.add_argument("--timeframe", default="M15")
    p.add_argument("--symbol", default="REPLAY")
    p.add_argument("--point", type=float, required=True)
    p.add_argument("--output", type=Path, help="Optional JSON report")
    args=p.parse_args()
    if args.point <= 0:
        p.error("--point must be positive")
    bars=parse_csv(args.bars.read_text(encoding="utf-8-sig"), point=args.point)
    params=validate_params(args.slot,{})
    if not args.ticks:
        a=analyze_with_insight(bars,args.slot,params)
        result={"mode":"CLOSED_BAR_ONLY","bars":len(bars),
                "strategy_events":len(a.events),"strategy_target_changes":
                sum(x!=y for x,y in zip([0]+a.states,a.states)),
                "note":"OHLC cannot reconstruct the order of intrabar reactions."}
    else:
        with tempfile.TemporaryDirectory() as tmp, args.ticks.open(encoding="utf-8-sig") as f:
            scope=ReactionScope(args.slot,"replay",args.symbol,args.timeframe,"replay",1,1)
            result=replay(bars,(json.loads(line) for line in f if line.strip()),scope,params,args.point,
                          ReactionStore(Path(tmp)/"replay.sqlite"))
    text=json.dumps(result,ensure_ascii=False,indent=2)
    print(text)
    if args.output:
        args.output.write_text(text+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
