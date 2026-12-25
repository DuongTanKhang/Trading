from __future__ import annotations
import csv
import io
import math
import random
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from statistics import median

MAX_ROWS = 50_000

@dataclass(frozen=True)
class Candle:
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0
    spread_bps: float | None = None

def parse_time(text: str, offset_minutes: int) -> datetime:
    text = text.strip()
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        stamp = None
        for fmt in ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y.%m.%d"):
            try:
                stamp = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if stamp is None:
            raise ValueError("Timestamp không hợp lệ. Dùng ISO 8601 hoặc DATE + TIME của MT5.")
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone(timedelta(minutes=offset_minutes)))
    return stamp.astimezone(timezone.utc)

def parse_csv(text: str, offset_minutes: int = 0, point: float | None = None) -> list[Candle]:
    if point is not None and (not math.isfinite(point) or point<=0):raise ValueError("Invalid point.")
    if not -840 <= offset_minutes <= 840:
        raise ValueError("UTC offset không hợp lệ.")
    if len(text.encode("utf-8")) > 10 * 1024 * 1024:
        raise ValueError("File tối đa 10 MB.")
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError("CSV rỗng.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ValueError("CSV cần header.")
    names = [(s.strip().lower().strip("<>").replace(" ", "_")) for s in reader.fieldnames]
    if len(set(names)) != len(names):
        raise ValueError("Header trùng.")
    reader.fieldnames = names
    required = {"open","high","low","close"}
    if not required.issubset(names) or not any(x in names for x in ("timestamp","datetime","time")):
        raise ValueError("CSV cần timestamp,open,high,low,close hoặc DATE,TIME,OPEN,HIGH,LOW,CLOSE.")
    result: list[Candle] = []
    seen = set()
    previous: datetime | None = None
    for line_no, row in enumerate(reader, start=2):
        if line_no > MAX_ROWS + 1:
            raise ValueError(f"Tối đa {MAX_ROWS:,} nến.")
        try:
            raw = row.get("timestamp") or row.get("datetime") or (f"{row['date']} {row.get('time','')}" if row.get("date") else row.get("time",""))
            dt = parse_time(raw or "", offset_minutes)
            if dt in seen:
                raise ValueError("Timestamp trùng.")
            if previous and dt <= previous:
                raise ValueError("Nến phải sắp xếp tăng dần theo thời gian.")
            vals = [float(row[k]) for k in ("open","high","low","close")]
            o,h,l,c = vals
            if not all(math.isfinite(x) and 0 < x <= 1e9 for x in vals) or h < max(o,c,l) or l > min(o,c,h):
                raise ValueError("OHLC không hợp lệ.")
            vol = float(row.get("volume") or row.get("tickvol") or row.get("tick_volume") or 0)
            if not math.isfinite(vol) or vol < 0:
                raise ValueError("Volume không hợp lệ.")
            spread = float(row["spread_bps"]) if row.get("spread_bps") else None
            if spread is None and point is not None and row.get("spread") not in (None,""):
                spread=float(row["spread"])*point/c*10000
            if spread is not None and (not math.isfinite(spread) or not 0 <= spread <= 1000):
                raise ValueError("spread_bps phải trong khoảng 0–1000.")
            result.append(Candle(dt.isoformat().replace("+00:00","Z"),o,h,l,c,vol,spread))
            seen.add(dt)
            previous = dt
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"Dòng {line_no}: {exc}") from None
    if len(result) < 60:
        raise ValueError("Cần ít nhất 60 nến để kiểm thử.")
    return result

def synthetic(count: int = 1500, seed: int = 42) -> list[Candle]:
    """Deterministic synthetic prices, deliberately not historical prices."""
    rng = random.Random(seed)
    time = datetime(2024, 1, 2, tzinfo=timezone.utc)
    price = 1.086
    out = []
    for i in range(count):
        while time.weekday() >= 5:
            time += timedelta(hours=1)
        regime = 0.000095 * math.sin(i / 85)
        move = regime + rng.gauss(0, 0.0005)
        o = price
        c = max(0.2, o + move)
        high = max(o,c) + abs(rng.gauss(0,0.00022))
        low = min(o,c) - abs(rng.gauss(0,0.00022))
        out.append(Candle(time.isoformat().replace("+00:00","Z"),*(round(x,6) for x in (o,high,low,c)),round(rng.uniform(120,1200)),None))
        price = c
        time += timedelta(hours=1)
    return out

def summarize(candles: list[Candle]) -> dict:
    times = [datetime.fromisoformat(c.time.replace("Z","+00:00")) for c in candles]
    gaps = [(b-a).total_seconds() for a,b in zip(times,times[1:])]
    typical = median(gaps) if gaps else 0
    return {"count":len(candles),"start":candles[0].time,"end":candles[-1].time,
            "interval_minutes":round(typical/60,2),"large_gaps":sum(g>typical*3 for g in gaps) if typical else 0,
            "spread_coverage":round(sum(c.spread_bps is not None for c in candles)/len(candles)*100,1),
            "min_price":min(c.low for c in candles),"max_price":max(c.high for c in candles)}
