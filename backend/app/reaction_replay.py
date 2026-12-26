"""Sequential replay of observed ticks. OHLC alone never supplies intrabar ordering."""
from bisect import bisect_left
from collections import Counter
from statistics import median
from time import perf_counter_ns, process_time

from .advanced import analyze_with_insight
from .price_reaction import Observation, ReactionEngine
from .strategy_zones import millis


def latency(values):
    if not values:
        return None
    a = sorted(values)
    return {"n": len(a), "p50_ms": round(median(a), 3),
            "p95_ms": round(a[min(len(a)-1, (95*len(a)+99)//100-1)], 3),
            "max_ms": round(a[-1], 3)}


def replay(bars, ticks, scope, params, point, store):
    times = [millis(b.time) for b in bars]
    engine = ReactionEngine(scope, params, point, store)
    opening = None
    analysis = None
    timings, count, cpu = [], 0, process_time()
    for sequence, t in enumerate(ticks, 1):
        tick, bar_open = int(t["tick_msc"]), int(t["bar_open_msc"])
        i = bisect_left(times, bar_open)
        if i < len(times) and times[i] != bar_open:
            raise ValueError("Tick bar does not match a supplied candle")
        if i < max(60, params["period"]+1):
            continue
        if opening is not None and bar_open < opening:
            continue
        start = perf_counter_ns()
        if bar_open != opening:
            closed = bars[:i]
            analysis = analyze_with_insight(closed, scope.slot, params)
            if opening is not None:
                if times[i-1] == opening:
                    engine.reconcile_closed_bar({"time":opening,"close":bars[i-1].close,"volume":bars[i-1].volume},
                                                int(t.get("received_at_msc", tick)), analysis)
                else:
                    engine.suspend(int(t.get("received_at_msc", tick)), "CLOSED_BAR_GAP")
            engine.refresh_zones(closed, analysis, int(t.get("received_at_msc", tick)))
            opening = bar_open
        elif engine.feed_state == "INTERRUPTED" and t.get("verified", True) and t.get("fresh", True):
            engine.refresh_zones(bars[:i], analysis, int(t.get("received_at_msc", tick)))
        engine.observe(Observation(scope, bar_open, tick, int(t.get("received_at_msc", tick)), sequence,
            float(t["price"]), t["price_basis"], bool(t.get("verified", True)),
            bool(t.get("fresh", True)), t.get("forming", {})))
        timings.append((perf_counter_ns()-start)/1e6)
        count += 1
    phases, reasons, linked = Counter(), Counter(), 0
    cursor = 0
    while True:
        page = store.page(scope.account_key, scope.slot, scope.symbol, scope.timeframe, 200, cursor)
        for event in page["rows"]:
            phases[event["phase"]] += 1
            reasons[event["reason_code"]] += 1
            linked += bool(event.get("closed_signal_id") and event["phase"]=="CONFIRMED")
        cursor = page["next_cursor"]
        if cursor is None:
            break
    return {"mode":"OBSERVED_TICK_REPLAY", "observations":count, "events_by_phase":dict(phases),
            "events_by_reason":dict(reasons), "strategy_confirmed":linked,
            "worker_processing":latency(timings), "cpu_seconds":round(process_time()-cpu, 3),
            "note":"Open reactions remain open at end of input. No intrabar path is inferred from OHLC."}
