"""Windows desktop supervisor. No broker orders or shell commands are issued here."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SLOTS = ("wyckoff", "smc", "elliott", "hybrid")
ROLES = ("api", "web", *SLOTS)
BACKOFF = (2, 5, 10, 30)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")
        for attempt in range(7):
            try:
                os.replace(tmp, path)
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 6:
                    raise
                time.sleep(min(0.05 * 2 ** attempt, 0.5))
    finally:
        tmp.unlink(missing_ok=True)


class WindowsRotatingFileHandler(RotatingFileHandler):
    """Keep writing when another Windows process temporarily holds the log."""
    retry_rotation_at = 0.0

    def shouldRollover(self, record):
        return time.monotonic() >= self.retry_rotation_at and super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            if self.stream is None:
                self.stream = self._open()
            self.retry_rotation_at = time.monotonic() + 60


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


sys.path.insert(0, str(ROOT / "backend"))
from app.process_lock import FileLock, process_identity, same_process, identity_state


def redact(line, secrets=()):
    for value in sorted((str(x) for x in secrets if x), key=len, reverse=True):
        line = line.replace(value, "[redacted]")
    line = re.sub(r"(?i)(postgres(?:ql)?(?:\+psycopg)?://)[^\s]+", r"\1[redacted]", line)
    return re.sub(r"(?i)((?:password|token|login)\s*[=:]\s*)[^\s,;]+", r"\1[redacted]", line)


def run_checked(argv, cwd, timeout=30):
    result = subprocess.run([str(x) for x in argv], cwd=cwd, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode:
        raise RuntimeError("Command failed (" + str(result.returncode) + ")")
    return result.stdout


def http_json(url):
    with urlopen(url, timeout=3) as response:
        return json.load(response)


def port_used(port):
    with socket.socket() as s:
        s.settimeout(.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def worker_module(mode):
    if mode=="DEMO":return "app.demo_worker"
    if mode=="REAL_READ_ONLY":return "app.real_market_worker"
    raise ValueError("Unsupported account mode")

def validate_config(root):
    sys.path.insert(0, str(root / "backend"))
    from app.demo_worker import verify_config
    cfg = read_json(root / "mt5" / "demo.config.json")
    if not isinstance(cfg, dict):
        raise RuntimeError("Missing or invalid MT5 configuration")
    try:
        from app.account_manager import AccountStore, terminal_path, identity, account_mode
        store=AccountStore(root/"backend"/"data"/"demo")
        rows = [verify_config(store.config(s,cfg[s])[0] if store.path.exists() else cfg[s]) for s in SLOTS]
        if store.path.exists():
            for slot in SLOTS:worker_module(account_mode(store.profile_for(slot)[0]).value)
        paths = [Path(c["terminal_path"]).resolve() for c in rows]
        if any(p.name.lower() != "terminal64.exe" or not p.is_file() for p in paths):
            raise ValueError()
        if len({str(p.parent).casefold() for p in paths}) != 4 or len({identity(c["server"],c["login"]) for c in rows}) != 4:
            raise ValueError()
    except (ValueError, KeyError, TypeError, OSError):
        raise RuntimeError("Four valid, distinct demo accounts and portable terminals are required") from None
    return rows


def database_url(root):
    try:
        lines = (root / ".env.windows").read_text(encoding="utf-8-sig").splitlines()
        url = next(x.split("=", 1)[1].strip() for x in lines if x.startswith("DATABASE_URL="))
        parsed = urlsplit(url.replace("postgresql+psycopg:", "postgresql:", 1))
        if ("REPLACE_WITH" in url or parsed.scheme != "postgresql" or parsed.hostname != "127.0.0.1"
                or parsed.port != 55432 or parsed.path != "/forex_studio" or not parsed.username or not parsed.password):
            raise ValueError()
        return url
    except (OSError, ValueError, StopIteration):
        raise RuntimeError("Configure .env.windows with the existing localhost PostgreSQL URL") from None


def production_ready(root):
    frontend = root / "frontend"
    build_id = frontend / ".next" / "BUILD_ID"
    manifest = read_json(frontend / ".next" / "routes-manifest.json", {})
    if not build_id.is_file() or "http://127.0.0.1:8000/:path*" not in json.dumps(manifest):
        return False
    try:
        built_at = build_id.stat().st_mtime_ns
        sources = [frontend / name for name in ("next.config.ts", "next.config.js", "next.config.mjs",
                   "package.json", "package-lock.json", "tsconfig.json", ".env", ".env.local",
                   ".env.production", ".env.production.local")]
        for name in ("app", "pages", "src", "public", "components", "lib"):
            folder = frontend / name
            if folder.is_dir():
                sources.append(folder)
                sources.extend(folder.rglob("*"))
        return all(not path.exists() or path.stat().st_mtime_ns <= built_at for path in sources)
    except OSError:
        return False


class Supervisor:
    def __init__(self, root=ROOT, notify=lambda *_: None):
        self.root = Path(root).resolve()
        self.home = self.root / "backend" / "data" / "launcher"
        self.state = self.root / "backend" / "data" / "demo"
        self.notify = notify
        self.session = uuid.uuid4().hex
        self.lock = FileLock(self.home / "supervisor.lock")
        self.processes = {}
        self.records = {}
        self.stop_event = threading.Event()
        self.restarts = {r: [] for r in ROLES}
        self.secrets = []
        self.phase = "STOPPED"
        self.log = None
        self.env = None
        self.web_mode = "development"
        self.slot_stops = {}
        self.switches = None

    def emit(self, state, detail=""):
        self.phase = state
        self.notify(state, detail)
        if self.log:
            self.log.info("%s %s", state, redact(detail, self.secrets))

    def logger(self, role):
        folder = self.home / "logs"; folder.mkdir(parents=True, exist_ok=True)
        log = logging.getLogger("trading." + self.session + "." + role)
        log.setLevel(logging.INFO); log.propagate = False
        if not log.handlers:
            handler = WindowsRotatingFileHandler(folder / (role + ".log"), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s")); log.addHandler(handler)
        return log

    def metadata(self):
        return {"version": 1, "session_id": self.session, "heartbeat": time.time(), "phase": self.phase,
                "storage_id": self.metadata_storage_id(), "supervisor": process_identity(os.getpid()), "roles": self.records}

    def publish(self):
        atomic_json(self.home / "runtime.json", self.metadata())

    def preflight(self, allow_switch=False):
        if os.name != "nt":
            raise RuntimeError("Windows native runtime required")
        python = self.root / ".venv" / "Scripts" / "python.exe"
        node = self.root / "frontend" / "node_modules" / "next" / "dist" / "bin" / "next"
        import shutil
        self.node = shutil.which("node"); self.docker = shutil.which("docker")
        if not python.is_file() or not self.node or not self.docker or not node.is_file():
            raise RuntimeError("Setup required: install Python venv, Node dependencies and Docker Desktop")
        self.url = database_url(self.root)
        rows = validate_config(self.root)
        self.secrets = [self.url, *[str(c[k]) for c in rows for k in ("login", "server", "terminal_path")]]
        try:
            run_checked([python, "-c", "import MetaTrader5,psycopg,sqlalchemy,uvicorn,fastapi"], self.root, 15)
            run_checked([self.docker, "info", "--format", "{{.ServerVersion}}"], self.root, 15)
            run_checked([self.node, "--version"], self.root, 10)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            raise RuntimeError("Setup required: check Python dependencies and Docker Desktop engine") from None
        compose = [self.docker, "compose", "-f", "compose.yaml", "-f", "compose.windows.yaml"]
        self.compose = compose
        raw = run_checked(compose + ["ps", "--format", "json"], self.root)
        try:
            items = json.loads(raw) if raw.strip().startswith("[") else [json.loads(x) for x in raw.splitlines() if x.strip()]
        except ValueError:
            raise RuntimeError("Cannot verify Compose ownership") from None
        research = {x.get("Service") for x in items if x.get("State") == "running"} & {"api", "web"}
        if research and not allow_switch:
            raise RuntimeError("RESEARCH_CONFLICT")
        if research:
            run_checked(compose + ["stop", *sorted(research)], self.root, 60)
        for port in (8000, 3100):
            if port_used(port):
                raise RuntimeError(f"Port {port} is occupied; stop the existing owner manually")
        if port_used(55432) and not any(x.get("Service") == "postgres" and x.get("State") == "running" for x in items):
            raise RuntimeError("Port 55432 is occupied by an unverified process")
        for slot in SLOTS:
            lock = self.state / (slot + ".lock")
            if lock.exists():
                try:
                    record = json.loads(lock.read_text(encoding="utf-8"))
                    pid = record if isinstance(record, int) else record["pid"]
                    current = process_identity(pid)
                    if current and (isinstance(record, int) or current.get("created") == record.get("created")):
                        raise RuntimeError("A manual worker is running; stop it manually before starting")
                except (ValueError, KeyError, TypeError, OSError):
                    raise RuntimeError("Worker lock ownership cannot be verified") from None
        self.python = python; self.next = node
        self.web_mode = "production" if production_ready(self.root) else "development"

    def start_database(self):
        self.emit("STARTING_DATABASE")
        def counts():
            from sqlalchemy import create_engine, text
            engine = create_engine(self.url, connect_args={"connect_timeout": 3}, hide_parameters=True)
            try:
                with engine.connect() as c:
                    return tuple(c.execute(text("SELECT (SELECT count(*) FROM datasets), (SELECT count(*) FROM backtests)")).one())
            finally:
                engine.dispose()
        try:
            before = counts()
        except Exception:
            before = None
        run_checked(self.compose + ["up", "-d", "postgres"], self.root, 90)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not self.stop_event.is_set():
            try:
                run_checked(self.compose + ["exec", "-T", "postgres", "pg_isready", "-U", "studio", "-d", "forex_studio"], self.root, 8)
                after = counts()
            except Exception:
                self.stop_event.wait(2)
                continue
            self.log.info("Database counts before=%s after=%s", before, after)
            if before is not None and before != after:
                raise RuntimeError("Database counts changed during startup; inspect before continuing")
            return
        raise RuntimeError("PostgreSQL unavailable; no SQLite fallback")

    def child_env(self):
        env = os.environ.copy()
        env.update(DATABASE_URL=self.url, STUDIO_RUNTIME_MODE="WINDOWS_MT5_DEMO",
                   STUDIO_STATE_DIR=str(self.state), BACKEND_URL="http://127.0.0.1:8000")
        return env

    def argv(self, role, candidate=None):
        if role == "api":
            return [self.python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--timeout-keep-alive", "30"], self.root / "backend"
        if role == "web":
            return [self.node, self.next, "start" if self.web_mode == "production" else "dev",
                    "--hostname", "127.0.0.1", "--port", "3100"], self.root / "frontend"
        from app.account_manager import AccountStore, account_mode
        store=AccountStore(self.state)
        mode=account_mode(store.profile_for(role,candidate)[0]).value if store.path.exists() else "DEMO"
        argv=[self.python, "-m", worker_module(mode), "--slot", role, "--config", self.root / "mt5" / "demo.config.json",
              "--profile-store", self.state]
        if candidate:argv += ["--candidate-request",candidate]
        return argv, self.root / "backend"

    def spawn(self, role, candidate=None):
        argv, cwd = self.argv(role, candidate)
        env = self.child_env()
        env["STUDIO_WORKER_STOP_FILE"] = str(self.home / "requests" / (self.session + ".stop"))
        if role in SLOTS:
            previous=self.slot_stops.get(role)
            if previous:previous.unlink(missing_ok=True)
            stop=self.home/"requests"/(self.session+"."+role+"."+uuid.uuid4().hex+".stop")
            stop.parent.mkdir(parents=True,exist_ok=True)
            self.slot_stops[role]=stop
            env["STUDIO_SLOT_STOP_FILE"]=str(stop)
        log = self.logger(role)
        p = subprocess.Popen([str(x) for x in argv], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        self.processes[role] = p
        ident = process_identity(p.pid)
        if not ident:
            raise RuntimeError("Child exited before ownership verification")
        self.records[role] = {**ident, "role": role, "session_id": self.session, "started_at": time.time(),
                              "restart_count": len(self.restarts[role]), "state": "starting"}
        def consume():
            try:
                for chunk in iter(lambda: p.stdout.readline(8192), b""):
                    log.info("%s", redact(chunk.decode("utf-8", "replace").rstrip(), self.secrets))
            finally:
                p.stdout.close()
        threading.Thread(target=consume, daemon=True).start()
        self.publish()

    def wait_api(self):
        from app import demo_state
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.processes["api"].poll() is not None:
                break
            try:
                h = http_json("http://127.0.0.1:8000/health")
                r = http_json("http://127.0.0.1:8000/api/demo/runtime")
                expected = __import__("hashlib").sha256(os.path.normcase(str(self.state.resolve())).encode()).hexdigest()[:16]
                if h.get("status") == "ok" and h.get("database") == "postgresql" and h.get("mode") == "WINDOWS_MT5_DEMO" and not h.get("live_execution") and r.get("storage_id") == expected and r.get("demo_control_enabled") and not r.get("real_account_enabled"):
                    return
            except Exception:
                pass
            self.stop_event.wait(1)
        raise RuntimeError("API health or storage verification failed")

    def wait_web(self):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.processes["web"].poll() is not None:
                break
            try:
                r = http_json("http://127.0.0.1:3100/backend/api/demo/runtime")
                if r.get("runtime_mode") == "WINDOWS_MT5_DEMO" and r.get("storage_id") == self.metadata_storage_id():
                    return
            except Exception:
                pass
            self.stop_event.wait(1)
        raise RuntimeError("Frontend startup or backend rewrite failed")

    def metadata_storage_id(self):
        import hashlib
        return hashlib.sha256(os.path.normcase(str(self.state.resolve())).encode()).hexdigest()[:16]

    def pause(self):
        os.environ["STUDIO_STATE_DIR"] = str(self.state)
        sys.path.insert(0, str(self.root / "backend"))
        from app import demo_state
        if demo_state.ROOT != self.state.resolve():
            raise RuntimeError("Supervisor state directory mismatch")
        for s in SLOTS:
            demo_state.command(s, False)

    def start(self, allow_switch=False, open_dashboard=True):
        if not self.lock.acquire():
            raise RuntimeError("Launcher already running")
        self.log = self.logger("supervisor")
        try:
            old = read_json(self.home / "runtime.json", {})
            if old and any(identity_state(v) in ("alive", "unknown") for v in old.get("roles", {}).values()):
                raise RuntimeError("Orphan session detected; use Stop Studio recovery before starting")
            self.emit("PREFLIGHT"); self.preflight(allow_switch)
            self.pause()
            from app.account_manager import AccountStore
            from account_switch import SwitchController
            profiles=AccountStore(self.state).migrate(self.root/"mt5"/"demo.config.json")
            self.secrets += [str(p[k]) for p in profiles["profiles"].values() for k in ("login","server")]
            self.secrets += [t["path"] for t in profiles["terminals"].values()]
            self.switches=SwitchController(self)
            self.switches.recover()
            self.start_database()
            self.emit("STARTING_API"); self.spawn("api"); self.wait_api()
            self.emit("STARTING_WEB"); self.spawn("web"); self.wait_web()
            self.emit("STARTING_WORKERS")
            for slot in SLOTS:
                self.spawn(slot)
            self.emit("READY", "Workers run read-only")
            self.publish()
            import webbrowser
            if open_dashboard:webbrowser.open("http://localhost:3100")
            last = time.time()
            while not self.stop_event.wait(2):
                now = time.time()
                if (self.home / "requests" / (self.session + ".stop")).exists():
                    break
                if now - last > 20 or now < last:
                    self.pause()
                last = now
                try:
                    self.switches.tick()
                    self.monitor()
                    health = http_json("http://127.0.0.1:8000/health")
                    if health.get("status") != "ok" or health.get("database") != "postgresql":
                        raise RuntimeError("Database health unavailable")
                    if self.phase == "DEGRADED" and all(p.poll() is None for p in self.processes.values()):
                        self.emit("READY", "Infrastructure recovered; workers remain read-only")
                except Exception:
                    self.pause()
                    self.emit("DEGRADED", "Health check failed; controls paused")
                self.publish()
        finally:
            try:
                self.shutdown()
            finally:
                self.lock.release()

    def monitor(self):
        for role, p in list(self.processes.items()):
            if self.switches and role in self.switches.jobs:continue
            if p.poll() is None:
                continue
            self.pause()
            now = time.time()
            history = [t for t in self.restarts[role] if now - t < 300]
            if len(history) >= len(BACKOFF):
                self.emit("DEGRADED", role + " restart limit reached")
                continue
            delay = BACKOFF[len(history)]
            self.emit("DEGRADED", role + " stopped; retry pending")
            if self.stop_event.wait(delay) or (self.home / "requests" / (self.session + ".stop")).exists():
                return
            if role in SLOTS:
                if (self.state / (role + ".lock")).exists():
                    self.emit("DEGRADED", role + " lock requires inspection")
                    continue
            elif role == "api":
                if port_used(8000):
                    continue
                self.start_database()
            elif port_used(3100):
                continue
            self.restarts[role] = history + [now]
            self.spawn(role)
            if role == "api":
                self.wait_api()
            if role == "web":
                self.wait_web()
            self.emit("READY", role + " restarted read-only")

    def shutdown(self):
        self.stop_event.set()
        self.emit("STOPPING")
        if not self.processes:
            return
        try:
            self.pause()
        except Exception:
            self.emit("DEGRADED", "Could not pause controls; inspect local state")
        stop = self.home / "requests" / (self.session + ".stop")
        stop.parent.mkdir(parents=True, exist_ok=True); stop.touch()
        for role in (*SLOTS, "web", "api"):
            p = self.processes.get(role)
            if not p:
                continue
            try:
                p.wait(timeout=20 if role in SLOTS else 3)
            except subprocess.TimeoutExpired:
                record = self.records.get(role, {})
                if role in SLOTS:
                    self.emit("DEGRADED", role + " has not stopped; inspect the managed worker")
                elif same_process(record):
                    if role == "web":
                        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
                    else:
                        p.terminate()
                    try: p.wait(timeout=5)
                    except subprocess.TimeoutExpired: pass
        remaining = {r: v for r, v in self.records.items() if identity_state(v) in ("alive", "unknown")}
        if remaining:
            self.records = remaining; self.phase = "DEGRADED"; self.publish()
        else:
            current = read_json(self.home / "runtime.json", {})
            if current.get("session_id") == self.session:
                (self.home / "runtime.json").unlink(missing_ok=True)
            stop.unlink(missing_ok=True)
            for path in self.slot_stops.values():path.unlink(missing_ok=True)
            self.emit("STOPPED", "PostgreSQL and MT5 terminals left running")


def request_stop(root=ROOT):
    home = Path(root) / "backend" / "data" / "launcher"
    data = read_json(home / "runtime.json", {})
    session = data.get("session_id", "")
    if not re.fullmatch(r"[0-9a-f]{32}", session) or not same_process(data.get("supervisor", {})):
        raise RuntimeError("No verified running supervisor; inspect orphan status in launcher")
    request = home / "requests" / (session + ".stop")
    request.parent.mkdir(parents=True, exist_ok=True); request.touch()


def recover_orphan(root=ROOT):
    """Explicit operator recovery only. Never terminate MT5 or an unverified PID."""
    sup = Supervisor(root)
    if not sup.lock.acquire():
        raise RuntimeError("Supervisor is active; use Stop Studio")
    try:
        data = read_json(sup.home / "runtime.json", {})
        session = data.get("session_id", "")
        if not re.fullmatch(r"[0-9a-f]{32}", session):
            raise RuntimeError("No recoverable session")
        if identity_state(data.get("supervisor", {})) not in ("dead", "reused"):
            raise RuntimeError("Supervisor ownership is active or unknown")
        records = data.get("roles", {})
        if any(r not in ROLES or v.get("session_id") != session or identity_state(v) == "unknown"
               for r, v in records.items()):
            raise RuntimeError("Unverified process ownership; inspect manually")
        sup.pause()
        stop = sup.home / "requests" / (session + ".stop")
        stop.parent.mkdir(parents=True, exist_ok=True); stop.touch()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and any(identity_state(records[r]) == "alive" for r in SLOTS if r in records):
            time.sleep(.5)
        for role in ("web", "api"):
            rec = records.get(role)
            if rec and identity_state(rec) == "alive":
                # Hold a process handle while checking and terminating to prevent PID reuse.
                terminate_verified(rec, tree=role == "web")
        if any(identity_state(v) in ("alive", "unknown") for v in records.values()):
            raise RuntimeError("Some managed processes remain; inspect them before restarting")
        (sup.home / "runtime.json").unlink(missing_ok=True)
        stop.unlink(missing_ok=True)
    finally:
        sup.lock.release()


def terminate_verified(record, tree=False):
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]; k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    h = k.OpenProcess(0x1000 | 0x100000 | 0x0001, False, record["pid"])
    if not h:
        raise RuntimeError("Cannot verify process handle")
    try:
        if not same_process(record):
            raise RuntimeError("Process ownership changed")
        if tree:
            run_checked(["taskkill", "/PID", str(record["pid"]), "/T", "/F"], ROOT, 10)
        elif not k.TerminateProcess(h, 1):
            raise RuntimeError("Could not stop managed process")
    finally:
        k.CloseHandle(h)
