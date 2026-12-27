"""Four independent worker processes, synthetic bars only. No MT5 SDK or orders."""
import argparse
import ctypes
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
SLOTS = ("wyckoff", "smc", "elliott", "hybrid")


def peak_memory():
    if os.name == "nt":
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("peak", "working", "peak_paged", "paged",
                "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise OSError(ctypes.get_last_error())
        return counters.peak
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024


def worker(slot, folder, iterations, barrier, output):
    os.environ["STUDIO_STATE_DIR"] = folder
    sys.path.insert(0, str(ROOT / "backend"))
    from app.autonomous_bot import BotRuntime
    from app.quad_market import TIMEFRAMES
    now = int(time.time() * 1000)
    def read(tf, start, count):
        sec = TIMEFRAMES[tf]
        opening = now // (sec * 1000) * sec
        rows = []
        for i in range(301, -1, -1):
            v = 100 + math.sin(i / 7) * 2
            rows.append(dict(time=opening-i*sec, open=v, high=v+.5, low=v-.5, close=v,
                             tick_volume=100, real_volume=0, spread=1))
        return rows[-count:] if start == 0 else rows[-count-1:-1]
    bot = BotRuntime()
    info = NS(point=.01, trade_tick_size=.01, chart_mode=0)
    def step():
        return bot.step(slot=slot, account_key="fixture", symbol="TEST-"+slot, stream="bench-"+slot,
                        epoch=1, display_generation=1, read=read, info=info,
                        tick=NS(bid=100, ask=100.01, last=100, time_msc=now),
                        account=None, ledger={}, base={}, live=True)
    try:
        barrier.wait(timeout=60)
        cpu = time.process_time()
        begin = time.perf_counter()
        step()
        bootstrap = (time.perf_counter()-begin)*1000
        durations, depth, dropped = [], 0, 0
        for i in range(iterations):
            now = int(time.time()*1000)
            begin = time.perf_counter()
            step()
            durations.append((time.perf_counter()-begin)*1000)
            # Exercise the persistence queue with a small, bounded synthetic burst.
            for j in range(8 if i % 10 == 0 else 1):
                if not bot.writer.offer("fixture", slot, "TEST-"+slot, f"bench:{slot}:{i}:{j}",
                                        {"time":now, "source":"benchmark"}):
                    dropped += 1
            depth = max(depth, bot.writer.queue.qsize())
            time.sleep(.005)
        flushed = bot.writer.flush(timeout=10)
        ordered = sorted(durations)
        output.put({"slot":slot, "pid":os.getpid(), "bootstrap_ms":round(bootstrap, 3),
                    "step_ms":{"p50":round(statistics.median(ordered), 3),
                               "p95":round(ordered[math.ceil(.95*len(ordered))-1], 3),
                               "max":round(max(ordered), 3)},
                    "cpu_seconds":round(time.process_time()-cpu, 3),
                    "peak_working_set_mib":round(peak_memory()/1024**2, 2),
                    "sampled_queue_max":depth, "queue_capacity":bot.writer.queue.maxsize,
                    "dropped":dropped, "queue_flushed":flushed})
    except Exception as exc:
        output.put({"slot":slot, "error":repr(exc)})
    finally:
        bot.close(slot)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=80)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("iterations must be positive")
    ctx = mp.get_context("spawn")
    with tempfile.TemporaryDirectory(prefix="bot-bench-") as folder:
        barrier, output = ctx.Barrier(4), ctx.Queue()
        processes = [ctx.Process(target=worker, args=(slot, folder, args.iterations, barrier, output))
                     for slot in SLOTS]
        for process in processes:
            process.start()
        try:
            results = [output.get(timeout=120) for _ in processes]
        finally:
            for process in processes:
                process.join(timeout=10)
                if process.is_alive():
                    process.terminate()
                    process.join()
        report = {"source":"synthetic OBSERVE; no MT5 or execution", "platform":sys.platform,
                  "iterations_per_worker":args.iterations, "workers":sorted(results, key=lambda r:r["slot"]),
                  "measurement":"step wall time; CPU process time; peak process working set; sampled queue depth"}
        text = json.dumps(report, indent=2)
        print(text)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text+"\n", encoding="utf-8")
        if any("error" in row for row in results):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
