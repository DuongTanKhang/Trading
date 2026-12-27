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

store = BotStore()
binding = "a" * 24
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
                    "setup_timeframe":"H1", "context_timeframes":["H1"], "version":"mtf-entry-1.0",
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
        time.sleep(2)


if __name__ == "__main__":
    threading.Thread(target=refresh, daemon=True).start()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 8000))
    sock.listen(128)
    uvicorn.Server(uvicorn.Config(main.app, log_level="error", lifespan="off")).run(sockets=[sock])
