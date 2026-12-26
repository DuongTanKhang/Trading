"""Compare published insights with the engine on broker chart candles using GET only."""
import json
import sys
import time
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.advanced import analyze_with_insight
from app.data import Candle
from app.demo_worker import utc
from app.quad_market import TIMEFRAMES
from app.signal_insights import build

BASE = "http://127.0.0.1:8000/api/demo/"


def get(path):
    with urlopen(BASE + path, timeout=10) as response:
        return json.load(response)


def verify(slot):
    for attempt in range(4):
        signal = get(slot + "/signal")
        chart = get(slot + "/chart")
        closed = chart.get("closed_bars", [])
        if not signal or not closed or utc(closed[-1]["time"] / 1000) != signal["bar_time"]:
            time.sleep(1)
            continue
        assert signal["symbol"] == chart["symbol"]
        assert signal["timeframe"] == chart["timeframe"]
        assert signal["generation"] == chart["generation"]
        assert signal["stream_epoch"] == chart["stream_epoch"]
        assert signal["execution"]["mode"] == "READ_ONLY"
        bars = [Candle(utc(b["time"] / 1000), b["open"], b["high"], b["low"],
                       b["close"], b["tick_volume"]) for b in closed]
        params = signal["insight"]["params"]
        tf = signal["timeframe"]
        opening = chart.get("bar_open_time_msc")
        result = analyze_with_insight(bars, slot, params)
        expected, _ = build(result, bars, slot=slot, account_key="verification",
                            symbol=signal["symbol"], timeframe=tf, params=params,
                            seconds=TIMEFRAMES[tf], forming_time=utc(opening / 1000) if opening else None)
        for field in ("direction", "target", "confirmed_bar_time", "reference_price", "trigger"):
            assert expected["signal"][field] == signal["signal"][field], (slot, field)
        assert expected["insight"]["conditions"] == signal["insight"]["conditions"], slot
        assert expected["insight"]["evidence"] == signal["insight"]["evidence"], slot
        print(slot, len(bars), "closed bars", signal["freshness"], "READ_ONLY")
        return
    raise RuntimeError(slot + " has no matching closed-bar snapshot")


if __name__ == "__main__":
    for name in ("wyckoff", "smc", "elliott", "hybrid"):
        verify(name)
