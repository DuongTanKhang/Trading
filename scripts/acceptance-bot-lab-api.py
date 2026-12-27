"""Synthetic UI fixture only. No MT5 connection or execution."""
import runpy
import threading
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(root / "scripts/acceptance-reaction-api.py"))
main, market, views = fixture["main"], fixture["market"], fixture["views"]
from app.bot_store import BotStore, DEFAULT, validate_config
from app import demo_state as state
import uvicorn
import socket
import os
from datetime import datetime, timezone
from fastapi.responses import JSONResponse
from app.data import Candle
from app.advanced import analyze_with_insight
from app.strategies import validate_params
from app.signal_insights import build

store = BotStore()
binding = "a" * 24
charts=fixture["charts"]
signals={}
profiles=[]
selected={}
for slot,view in views.items():
    bars=[Candle(datetime.fromtimestamp(b["time"]/1000,timezone.utc).isoformat(),b["open"],b["high"],
                 b["low"],b["close"],b["tick_volume"]) for b in charts[slot]["closed_bars"]]
    params=validate_params(slot,{})
    insight,_=build(analyze_with_insight(bars,slot,params),bars,slot=slot,account_key="fixture",
        symbol=view["symbol"],timeframe=view["timeframe"],params=params,seconds=60)
    signals[slot]={**insight,**{k:view[k] for k in ("stream_id","stream_epoch","generation")}}
    pid="fixture-"+slot
    selected[slot]=pid
    profiles.append({"id":pid,"label":slot+" fixture","masked_login":"••••0001","server":"Fixture-Demo",
        "terminal_id":"terminal-"+slot,"terminal_label":slot+" terminal","symbol":view["symbol"],
        "timeframe":view["timeframe"],"account_mode":"DEMO","assigned_slot":slot,
        "terminal_in_use_slot":slot,"connection_state":"CONNECTED_DEMO","archived":False})
    profiles.append({**profiles[-1],"id":pid+"-alt","label":slot+" alternate","masked_login":"••••0002",
        "assigned_slot":None})
fixture["signal_api"].current=lambda slot,*a,**kw:signals.get(slot)

@main.app.middleware("http")
async def fixture_accounts(request,call_next):
    parts=request.url.path.strip("/").split("/")
    if parts==["api","demo","accounts"] and request.method=="GET":
        return JSONResponse({"profiles":profiles,"terminals":[]})
    if len(parts)==4 and parts[:2]==["api","demo"] and parts[2] in selected:
        slot=parts[2]
        if parts[3]=="account" and request.method=="GET":
            return JSONResponse({"current":next(p for p in profiles if p["id"]==selected[slot]),
                                 "generation":1,"switch":None})
        if parts[3]=="account-switch" and request.method=="POST":
            pid=(await request.json()).get("profile_id")
            if pid not in ("fixture-"+slot,"fixture-"+slot+"-alt"):return JSONResponse({},status_code=400)
            selected[slot]=pid
            return JSONResponse({"state":"APPLIED","fixture":True})
    return await call_next(request)

for slot, view in views.items():
    view.update(_account_key="fixture", account_mode="DEMO", demo_verified=True,
                balance=10000, equity=10000, currency="USD", positions_data=[], orders_data=[])
    config = validate_config({**DEFAULT, "policy":"DYNAMIC_RISK_V1", "mode":"SHADOW",
                              "risk_value":20, "profile_binding":binding,
                              "cost_model":{"verified":True, "commission_per_lot":0,
                              "fee_per_lot":0, "swap_reserve_per_lot":0, "slippage_ticks":1}})
    store.save_config("fixture", slot, view["symbol"], 0, config)
    store.append("fixture", slot, view["symbol"], "review", "fixture-review-"+slot,
                 {"mode":"SHADOW", "exit_reason":"STOP_LOSS", "net_pnl":"-12",
                  "realized_r":"-0.8", "data_quality":"COMPLETE", "entry_timeframe":"M1",
                  "findings":[{"code":"VALID_SETUP_LOSS", "explanation":"Kết quả quan sát trên dữ liệu giả lập."}],
                  "lessons":["Kiểm tra giả thuyết trên nhiều mẫu."]})


def refresh():
    while True:
        now = int(time.time()*1000)
        for slot, v in views.items():
            candidate = {"id":"candidate-"+slot, "setup_id":"setup-"+slot, "zone_id":"zone-"+slot,
                         "direction":"BUY", "entry_timeframe":"M1", "entry_bar_msc":now//60000*60000,
                         "known_at_msc":now,"source_evidence_ids":["fixture-structure"],
                         "reference_price":105, "structural_invalidation":102, "proposed_sl":102,
                         "conditions":[{"id":"structure","passed":True}]}
            scanner = [{"timeframe":"M1", "state":"SELECTED", "reason":"CANDIDATE", "candidate":candidate,
                        "conditions":[{"id":"structure","passed":True}]},
                       *[{"timeframe":tf, "state":"WAITING", "reason":"WAIT_STRUCTURE",
                          "candidate":None, "conditions":[]} for tf in ("M3","M5")]]
            snap = {"slot":slot, "symbol":v["symbol"], "account_key":"fixture",
                    **{k:v[k] for k in ("stream_id","stream_epoch","generation")},
                    "config_revision":1, "mode":"SHADOW", "policy":"DYNAMIC_RISK_V1",
                    "state":"ENTRY_CANDIDATE", "reason":"CANDIDATE", "armed":False, "running":False,
                    "session_nonce":"fixture-nonce", "real_read_only":False,
                    "setup_timeframe":"H1", "context_timeframes":["H4","H1"], "version":"mtf-entry-2.0",
                    "mtf_policy":"auto-mtf-2.0",
                    "context_matrix":{tf:{"state":"READY","direction":1,"evidence":["BOS"],"known_at_msc":now} for tf in ("H4","H1")},
                    "setup_matrix":{tf:{"state":"WATCHING","count":1,"known_at_msc":now,
                        "zones":[{"id":tf+slot,"kind":"FVG","direction":"BUY","status":"WATCHING",
                                  "known_at_msc":now,"evidence":["fixture-structure"]}]} for tf in ("H1","M30","M15")},
                    "instrument_binding":binding, "updated_at_msc":now,
                    "frames":{tf:"READY" for tf in ("H1","M1","M3","M5")},
                    "zone":{"id":"zone-"+slot, "kind":"DEMAND", "direction":"BUY",
                            "low":102, "high":104, "available_from_msc":now-600000},
                    "scanner":scanner, "plan":{"id":"plan-"+slot, "direction":"BUY",
                      "symbol":v["symbol"], "entry_timeframe":"M1", "expected_entry":105,
                      "stop_loss":102, "take_profit":108, "zone_id":"zone-"+slot,
                      "valid_until_msc":now+60000},
                    "risk":{"reason":"READY", "volume":"0.02", "estimated_loss":"12",
                            "estimated_margin":"24", "effective_budget":"20"}}
            market.write(slot, "bot", snap)
            market.write(slot,"research-profile",{"account_key":"fixture","symbol":v["symbol"],
                "stream_id":v["stream_id"],"stream_epoch":v["stream_epoch"],"updated_at_msc":now,
                "status":"BINDING_VERIFIED","fingerprint":"b"*24,"binding":binding,"policy_approved":True,
                "limits":{"max_loss_pct":"0.5","max_daily_entries":"5"},
                "metadata":{"account_currency":"USD","specifications":{"volume_min":"0.01"}},
                "cost":{"status":"VERIFIED","reason":"COST_EVIDENCE_AVAILABLE","model_source":"SYNTHETIC_FIXTURE"}})
            market.write(slot,"market",{"time_verification":{"status":"VERIFIED","reason":"SYNTHETIC_FIXTURE",
                "clock_status":"VERIFIED"}})
        time.sleep(2)


if __name__ == "__main__":
    threading.Thread(target=refresh, daemon=True).start()
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(os.environ.get("STUDIO_FIXTURE_PORT","8000"))))
    sock.listen(128)
    uvicorn.Server(uvicorn.Config(main.app, log_level="error", lifespan="off")).run(sockets=[sock])
