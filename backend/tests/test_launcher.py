import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import launcher_core as lc
from app.process_lock import FileLock, identity_state


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="Trading thử space ")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_instance_and_release(self):
        a = FileLock(self.root / "supervisor.lock")
        b = FileLock(self.root / "supervisor.lock")
        self.assertTrue(a.acquire())
        try:self.assertFalse(b.acquire())
        finally:a.release()
        self.assertTrue(b.acquire()); b.release()

    def test_pid_reuse_and_unknown(self):
        r = {"pid": 12, "created": 30, "image": "python.exe"}
        self.assertEqual(identity_state(r, lambda _: r), "alive")
        self.assertEqual(identity_state(r, lambda _: {**r, "created": 31}), "reused")
        self.assertEqual(identity_state(r, lambda _: None), "dead")
        def denied(_):raise OSError()
        self.assertEqual(identity_state(r, denied), "unknown")

    def test_atomic_metadata_unicode(self):
        p = self.root / "runtime.json"
        lc.atomic_json(p, {"phase": "READY", "label": "thử"})
        self.assertEqual(lc.read_json(p)["label"], "thử")
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_atomic_metadata_retries_windows_sharing_violation(self):
        p = self.root / "runtime.json"
        denied = PermissionError("temporarily locked")
        denied.winerror = 32
        replace = os.replace
        calls = []
        def flaky(src, dst):
            calls.append(dst)
            if len(calls) < 3:
                raise denied
            replace(src, dst)
        with patch.object(lc.os, "replace", side_effect=flaky), patch.object(lc.time, "sleep"):
            lc.atomic_json(p, {"phase": "READY"})
        self.assertEqual(len(calls), 3)
        self.assertEqual(lc.read_json(p)["phase"], "READY")

    def test_log_rotation_sharing_violation_keeps_logging(self):
        handler = lc.WindowsRotatingFileHandler(self.root / "test.log", maxBytes=10, backupCount=2)
        denied = PermissionError("temporarily locked")
        denied.winerror = 32
        try:
            with patch.object(lc.RotatingFileHandler, "doRollover", side_effect=denied):
                handler.doRollover()
            self.assertGreater(handler.retry_rotation_at, lc.time.monotonic())
            handler.stream.write("still writable")
        finally:
            handler.close()

    def test_database_url_validation(self):
        p = self.root / ".env.windows"
        p.write_text("DATABASE_URL=sqlite:///bad", encoding="utf-8")
        with self.assertRaises(RuntimeError):lc.database_url(self.root)
        p.write_text("DATABASE_URL=postgresql+psycopg://studio:test@127.0.0.1:55432/forex_studio", encoding="utf-8")
        self.assertIn("55432", lc.database_url(self.root))

    def test_redaction(self):
        text = lc.redact("password=abc postgresql://a:b@host/db token=secret", ["secret"])
        for value in ("abc", "a:b", "secret"):self.assertNotIn(value, text)

    def test_production_requires_native_rewrite(self):
        p = self.root / "frontend" / ".next"; p.mkdir(parents=True)
        (p / "BUILD_ID").write_text("build")
        (p / "routes-manifest.json").write_text(json.dumps({"destination": "http://api:8000/:path*"}))
        self.assertFalse(lc.production_ready(self.root))
        (p / "routes-manifest.json").write_text(json.dumps({"destination": "http://127.0.0.1:8000/:path*"}))
        self.assertTrue(lc.production_ready(self.root))

    def test_production_rejects_stale_frontend_sources(self):
        frontend = self.root / "frontend"
        build = frontend / ".next"; build.mkdir(parents=True)
        source = frontend / "app" / "page.tsx"; source.parent.mkdir()
        source.write_text("new source", encoding="utf-8")
        marker = build / "BUILD_ID"; marker.write_text("build", encoding="utf-8")
        (build / "routes-manifest.json").write_text(json.dumps({"destination": "http://127.0.0.1:8000/:path*"}))
        os.utime(marker, (1000, 1000)); os.utime(source, (1001, 1001))
        self.assertFalse(lc.production_ready(self.root))
        os.utime(marker, (1002, 1002)); os.utime(source.parent, (1000, 1000))
        self.assertTrue(lc.production_ready(self.root))

    def test_worker_argv_never_armed(self):
        s = lc.Supervisor(self.root); s.python = self.root / "python.exe"
        for slot in lc.SLOTS:
            argv, cwd = s.argv(slot)
            self.assertNotIn("--arm-demo", argv)
            self.assertEqual(cwd, self.root / "backend")
            self.assertIn(self.root / "mt5" / "demo.config.json", argv)

    def test_commands_never_use_shell_or_volume_removal(self):
        with patch.object(lc.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "ok"
            self.assertEqual(lc.run_checked(["docker", "compose", "up", "postgres"], self.root), "ok")
            self.assertFalse(run.call_args.kwargs.get("shell", False))
            self.assertNotIn("-v", run.call_args.args[0])

    def test_launcher_status_is_sanitized(self):
        from app import main
        from app import demo_state
        with patch.object(demo_state, "ROOT", self.root / "demo"):
            home = self.root / "launcher"; home.mkdir()
            lc.atomic_json(home / "runtime.json", {"version": 1, "storage_id": "wrong", "secret": "hidden"})
            result = main.launcher_status()
            self.assertEqual(result["mode"], "Manual")
            self.assertNotIn("hidden", str(result))

    def test_worker_legacy_lock_is_never_stolen(self):
        from app import demo_state, demo_worker, worker_common
        from app.process_lock import process_identity
        demo_state_root = self.root / "demo"; demo_state_root.mkdir()
        lock = demo_state_root / "wyckoff.lock"
        lock.write_text(str(__import__("os").getpid()), encoding="utf-8")
        with patch.object(demo_state, "ROOT", demo_state_root):
            with self.assertRaises(RuntimeError):
                with demo_worker.worker_lock("wyckoff"):pass
            self.assertTrue(lock.exists())

    def test_stale_worker_lock_recovered_under_guard(self):
        from app import demo_state, demo_worker, worker_common
        from app.process_lock import process_identity
        folder = self.root / "demo"; folder.mkdir()
        lock = folder / "smc.lock"; lock.write_text("123456789", encoding="utf-8")
        own = process_identity(__import__("os").getpid())
        with patch.object(demo_state, "ROOT", folder), patch.object(worker_common, "process_identity", side_effect=lambda pid: own if pid == own["pid"] else None):
            with demo_worker.worker_lock("smc"):
                self.assertTrue(lock.exists())
            self.assertFalse(lock.exists())

    def test_unknown_worker_lock_is_preserved(self):
        from app import demo_state, demo_worker, worker_common
        folder = self.root / "demo"; folder.mkdir()
        lock = folder / "hybrid.lock"; lock.write_text("123", encoding="utf-8")
        with patch.object(demo_state, "ROOT", folder), patch.object(worker_common, "process_identity", side_effect=OSError()):
            with self.assertRaises(RuntimeError):
                with demo_worker.worker_lock("hybrid"):pass
        self.assertEqual(lock.read_text(encoding="utf-8"), "123")

    def test_stop_request_requires_verified_supervisor(self):
        with self.assertRaises(RuntimeError):lc.request_stop(self.root)
        home = self.root / "backend" / "data" / "launcher"
        lc.atomic_json(home / "runtime.json", {"session_id": "a"*32, "supervisor": {"pid": 1}})
        with patch.object(lc, "same_process", return_value=False):
            with self.assertRaises(RuntimeError):lc.request_stop(self.root)
