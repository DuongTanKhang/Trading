"""Read-only MT5 request and response binding for the session exporter."""
import json
import os
from pathlib import Path
import uuid
from .models import digest

_seen_bindings = {}


def request_id(account, server, symbol, stream, epoch, generation):
    return digest([account, server, symbol, stream, epoch, generation])


def request_template(data_path, symbol, rid):
    if not data_path or not Path(data_path).is_absolute() or "\n" in symbol or "\r" in symbol:
        return False
    path = Path(data_path)/"MQL5"/"Files"/"trading-studio-session-v3.request"
    temp = path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = symbol+"\n"+rid+"\n"
        if path.exists() and path.read_text(encoding="utf-8-sig") == body:
            return True
        temp.write_text(body, encoding="utf-8")
        os.replace(temp, path)
        return True
    except OSError:
        return False
    finally:
        temp.unlink(missing_ok=True)


def read_template(data_path, login, server, build, symbol, rid, now):
    try:
        path = Path(data_path)/"MQL5"/"Files"/"trading-studio-session-v3.json"
        if not Path(data_path).is_absolute() or path.stat().st_size > 65536:
            return None
        r = json.loads(path.read_text(encoding="utf-8-sig"))
        if (r["schema"] != 3 or r["request_id"] != rid or r["symbol"] != symbol or
                str(r["login"]) != str(login) or r["server"] != server or
                Path(r["data_path"]).resolve() != Path(data_path).resolve() or
                int(r["build"]) != int(build) or not 0 <= now-int(r["sample_utc_ms"]) <= 90000 or
                abs(int(r["trade_server_ms"])-int(r["sample_utc_ms"])) > 14*3600000):
            return None
        return {k: r[k] for k in ("schema", "request_id", "symbol", "sample_utc_ms",
                                  "trade_server_ms", "trade", "quote")}
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None


def publish_template(slot, *, account, server, symbol, stream, epoch, generation,
                     fingerprint, data_path, login, build, time_proof, now):
    from .. import quad_market as market
    proof=time_proof or {}
    identity=(account,server,symbol,stream,epoch,generation,fingerprint,str(data_path),build,
              proof.get("binding"),proof.get("observed_server_offset_ms"))
    previous=_seen_bindings.get(slot)
    if not previous or previous[0]!=identity:
        _seen_bindings[slot]=(identity,now)
    rid = request_id(account, server, symbol, stream, epoch, generation)
    request_template(data_path, symbol, rid)
    row = read_template(data_path, login, server, build, symbol, rid, now)
    # A pre-existing export must not be rebound to changed metadata or clocks.
    if not row or not fingerprint or row["sample_utc_ms"]<_seen_bindings[slot][1]:
        return
    offset = row["trade_server_ms"]-row["sample_utc_ms"]
    proof = time_proof or {}
    observed = proof.get("observed_server_offset_ms")
    clock_ok = (proof.get("status") == "VERIFIED" and observed is not None and
                abs(offset-observed) <= 2000 and bool(proof.get("binding")))
    market.write(slot, "calendar-template", {**row, "kind": "WEEKLY_TEMPLATE_ONLY",
        "account_key": account, "server": server, "fingerprint": fingerprint,
        "stream_id": stream, "stream_epoch": epoch, "generation": generation,
        "clock_verified": clock_ok, "clock_binding": proof.get("binding") if clock_ok else None,
        "observed_server_offset_ms": observed if clock_ok else None})
