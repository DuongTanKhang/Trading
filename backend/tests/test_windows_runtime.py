import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock

from app import demo_state as state
from app.advanced import IDS


class WindowsRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.last_bar = datetime.fromtimestamp(time.time()-7200, timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat().replace("+00:00", "Z")
        self.patch_root = patch.object(state, "ROOT", self.root)
        self.patch_root.start()

    def tearDown(self):
        self.patch_root.stop()
        self.tmp.cleanup()

    def snapshot(self, i=0, **changes):
        now = time.time()
        return {"storage_id": state.storage_id(), "runtime_mode": "WINDOWS_MT5_DEMO",
                "heartbeat": now, "tick_epoch": now, "tick_max_age_sec": 10,
                "connected": True, "demo_verified": True, "source": "mt5_demo",
                "connection_state":"CONNECTED_DEMO", "market_state":"LIVE", "stream_epoch":1, "stream_id":"test",
                "account_key": f"{i + 1:064x}", "login_key": f"{i + 1:064x}", "armed": True, "trade_ready": True,
                "state": "PAUSED", "symbol": "EURUSD.a", "timeframe": "H1",
                "last_bar": self.last_bar, "reconciliation_required": False,
                **changes}

    def test_storage_heartbeat_and_tick(self):
        self.assertEqual(state.status(IDS[0])["state"], "WAITING_FOR_WORKER")
        for change, expected in [({"storage_id": None}, "LEGACY"),
                                 ({"storage_id": "wrong"}, "STATE_MISMATCH"),
                                 ({"heartbeat": time.time()-11}, "OFFLINE"),
                                 ({"heartbeat": time.time()+20}, "OFFLINE")]:
            state.write(IDS[0], "status", self.snapshot(**change))
            v = state.status(IDS[0])
            self.assertFalse(v["connected"])
            self.assertEqual(v["state"], expected)
        state.write(IDS[0], "status", self.snapshot(tick_epoch=time.time()-11))
        v = state.status(IDS[0])
        self.assertTrue(v["connected"])
        self.assertFalse(v["tick_fresh"])
        self.assertEqual(v["state"], "STALE_FEED")

    def test_storage_id_changes_with_root_and_no_private_fields(self):
        original = state.storage_id()
        state.write(IDS[0], "status", self.snapshot(login=123, password="secret", terminal_path="private"))
        v = state.status(IDS[0])
        for k in ("login", "password", "terminal_path", "account_key", "_account_key", "storage_id"):
            self.assertNotIn(k, v)
        with patch.object(state, "ROOT", self.root / "other"):
            self.assertNotEqual(original, state.storage_id())

    def test_atomic_writes_and_preserved_ledger(self):
        state.write(IDS[0], "ledger", {"peak": 12345})
        state.write(IDS[0], "status", self.snapshot())
        before = state.path(IDS[0], "status").read_bytes()
        with self.assertRaises(ValueError):
            state.write(IDS[0], "status", {"invalid": float("nan")})
        self.assertEqual(before, state.path(IDS[0], "status").read_bytes())
        self.assertEqual(state.read_strict(IDS[0], "ledger"), {"peak": 12345})
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_runtime_gate_and_pause(self):
        from app import main
        from fastapi.testclient import TestClient
        headers = {"origin": "http://localhost:3100", "X-Studio-Control": "local-demo"}
        with patch.dict(os.environ, {"STUDIO_RUNTIME_MODE": "RESEARCH_ONLY"}):
            self.assertFalse(main.demo_control_enabled())
            with TestClient(main.app) as api:
                self.assertFalse(api.get("/api/demo/runtime").json()["demo_control_enabled"])
                self.assertEqual(api.post("/api/demo/wyckoff/control", json={"enabled": True}, headers=headers).status_code, 403)
                self.assertEqual(api.post("/api/demo/all/control", json={"enabled": False}, headers=headers).status_code, 200)
                for bad in ({}, {"origin": "https://example.com", "X-Studio-Control": "local-demo"},
                            {"origin": "http://localhost:3100"}):
                    self.assertEqual(api.post("/api/demo/all/control", json={"enabled": False}, headers=bad).status_code, 403)
        with patch.object(main.os, "name", "nt"), patch.dict(os.environ, {}, clear=True):
            self.assertFalse(main.demo_control_enabled())
        with patch.object(main.os, "name", "posix"), patch.dict(os.environ, {"STUDIO_RUNTIME_MODE": "WINDOWS_MT5_DEMO"}):
            self.assertFalse(main.demo_control_enabled())

    def test_start_all_requires_independent_fresh_aligned_demo_workers(self):
        from app import main
        from fastapi.testclient import TestClient
        headers = {"origin": "http://localhost:3100", "X-Studio-Control": "local-demo"}
        for i, slot in enumerate(IDS):
            state.write(slot, "status", self.snapshot(i))
        with patch.object(main, "demo_control_enabled", return_value=True), TestClient(main.app) as api:
            status = api.get("/api/demo/status").json()
            self.assertLess(abs(time.time()-status["server_time"]), 5)
            self.assertFalse(status["start_all_ready"])
            self.assertTrue(all(main.can_start(main.managed_status(s,include_private=True)) for s in IDS))
            self.assertNotIn("_account_key", status["panels"][0])
            for change in ({"account_key": f"{1:064x}"}, {"symbol": "OTHER"},
                           {"last_bar": "different"}, {"timeframe": "INVALID"},
                           {"last_bar": "2999-01-01T00:00:00Z"}, {"armed": False},
                           {"reconciliation_required": True}, {"trade_ready": False},
                           {"storage_id": "other"}, {"demo_verified": False},
                           {"tick_epoch": time.time()-20}, {"heartbeat": time.time()-20}):
                state.write(IDS[3], "status", self.snapshot(3, **change))
                views=[main.managed_status(s,include_private=True) for s in IDS]
                self.assertFalse(all(main.can_start(v) for v in views) and main.aligned(views) and main.independent(views), change)
                self.assertFalse(api.get("/api/demo/status").json()["start_all_ready"], change)
                self.assertEqual(api.post("/api/demo/all/control", json={"enabled": True}, headers=headers).status_code, 409, change)
            state.write(IDS[3], "status", self.snapshot(3))
            # The legacy bulk endpoint cannot start the default dynamic bot.
            self.assertEqual(api.post("/api/demo/all/control", json={"enabled": True}, headers=headers).status_code, 409)
            from app.bot_store import BotStore, DEFAULT
            for i,slot in enumerate(IDS):
                BotStore().save_config(f"{i+1:064x}",slot,"EURUSD.a",0,
                                       {**DEFAULT,"policy":"LEGACY_FIXED","version":"mtf-entry-1.0"})
            self.assertEqual(api.post("/api/demo/all/control", json={"enabled": True}, headers=headers).status_code, 409)
            self.assertTrue(all(not (state.read(slot, "control", {}) or {}).get("enabled") for slot in IDS))
            self.assertEqual(api.post("/api/demo/all/control", json={"enabled": False}, headers=headers).status_code, 200)
            self.assertTrue(all(not state.read(slot, "control")["enabled"] for slot in IDS))

    def test_corrupt_control_cannot_start(self):
        state.path(IDS[0], "control").write_text("{bad", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            state.command(IDS[0], True)
        state.command(IDS[0], False)
        self.assertFalse(state.read_strict(IDS[0], "control")["enabled"])

    def test_instrument_specifications(self):
        from app.demo_worker import instrument_settings
        info = NS(point=.00001, volume_step=.01, volume_min=.01, volume_max=1,
                  filling_mode=2, trade_exemode=2, trade_stops_level=20)
        cfg = {"fill_mode": "IOC", "volume": .01, "stop_points": 30, "take_points": 40}
        result = instrument_settings(NS(), cfg, info)
        self.assertTrue(all(result[k] for k in ("fill_supported", "volume_valid", "stops_valid")))
        cfg.update(fill_mode="RETURN", volume=.015, stop_points=10)
        result = instrument_settings(NS(), cfg, info)
        self.assertFalse(any(result[k] for k in ("fill_supported", "volume_valid", "stops_valid")))

    def test_portable_data_folder_is_required(self):
        from app.demo_worker import verify_portable
        cfg = {"terminal_path": str(self.root / "terminal64.exe")}
        verify_portable(NS(terminal_info=lambda: NS(data_path=str(self.root))), cfg)
        with self.assertRaises(RuntimeError):
            verify_portable(NS(terminal_info=lambda: NS(data_path=str(self.root / "other"))), cfg)

    def test_duplicate_worker_cannot_remove_lock(self):
        from app.demo_worker import worker_lock
        with worker_lock(IDS[0]):
            with self.assertRaises(RuntimeError):
                with worker_lock(IDS[0]):
                    self.fail("duplicate worker entered")
            self.assertTrue((self.root / (IDS[0] + ".lock")).exists())
        self.assertFalse((self.root / (IDS[0] + ".lock")).exists())

    def test_read_only_worker_never_sends_and_preserves_ledger(self):
        from app import demo_worker as worker
        from app.data import synthetic
        now = time.time()
        cfg = {"terminal_path": str(self.root / "terminal64.exe"), "login": 1, "server": "demo",
               "symbol": "EURUSD", "timeframe": "H1", "fill_mode": "IOC", "volume": .01,
               "stop_points": 30, "take_points": 40, "max_tick_age_sec": 10,
               "max_spread_points": 30, "max_drawdown_pct": 5, "min_free_margin": 100,
               "max_loss_pct": 1, "magic": 123}
        account = NS(trade_mode=0, login=1, server="demo", equity=10000., balance=10000.,
                     margin_free=1000., trade_allowed=True, trade_expert=True, currency="USD", profit=0.)
        tick = NS(bid=1., ask=1.0001, time=now, time_msc=now*1000)
        info = NS(point=.00001, volume_step=.01, volume_min=.01, volume_max=1.,
                  filling_mode=2, trade_exemode=2, trade_stops_level=1)
        send = Mock(side_effect=AssertionError("read-only worker sent an order"))
        mt = NS(ACCOUNT_TRADE_MODE_DEMO=0, TIMEFRAME_H1=1, initialize=lambda **kw: True,
                terminal_info=lambda: NS(data_path=str(self.root), connected=True), account_info=lambda: account,
                symbol_select=lambda *a: True, symbol_info=lambda *a: info,
                symbol_info_tick=lambda *a: tick, positions_get=lambda: [], shutdown=Mock(), order_send=send)
        bars = synthetic(80)
        def epoch(t):
            return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
        raw = [{"time":int(epoch(b.time)), "open":b.open, "high":b.high, "low":b.low,
                "close":b.close, "tick_volume":int(b.volume), "real_volume":0, "spread":1} for b in bars]
        forming = {**raw[-1], "time":raw[-1]["time"]+3600}
        symbol = NS(name="EURUSD", description="Euro", path="Forex", currency_base="EUR",
                    currency_profit="USD", digits=5, point=.00001, trade_mode=0, visible=True,
                    chart_mode=0, volume_min=.01, volume_max=1, volume_step=.01, trade_contract_size=100000)
        info.digits=5; info.chart_mode=0
        mt.symbols_get=lambda: [symbol]
        mt.copy_rates_from_pos=lambda sym,tf,start,count: [forming] if start==0 else raw
        mt.orders_get=lambda: []
        mt.history_deals_get=lambda *a: []
        state.write(IDS[0], "ledger", {"identity": "demo:1", "peak": 10000., "last_bar": "preserved"})
        state.command(IDS[0], True)
        snapshots = []
        original_write = state.write
        def capture(slot, kind, value):
            if kind == "status":
                snapshots.append(dict(value))
            return original_write(slot, kind, value)
        with patch.dict("sys.modules", {"MetaTrader5": mt}), \
             patch.object(worker, "bars_from_mt", return_value=bars), \
             patch.object(worker, "analyze", return_value=([0]*len(bars), [])), \
             patch.object(worker, "broker_history", return_value=None), \
             patch.object(state, "write", side_effect=capture), \
             patch.object(worker.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                worker.run(IDS[0], cfg, armed=False)
        send.assert_not_called()
        self.assertTrue(any(s.get("state") == "READ_ONLY" and s.get("storage_id") == state.storage_id() for s in snapshots))
        self.assertEqual(state.read_strict(IDS[0], "ledger")["last_bar"], "preserved")
        self.assertFalse(state.read_strict(IDS[0], "control")["enabled"])
        self.assertEqual(snapshots[-1]["state"], "OFFLINE")
