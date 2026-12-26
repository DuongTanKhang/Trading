# Windows Trading Studio launcher

Double-click **Start Trading Studio.cmd** in the repository root. The Tkinter window starts PostgreSQL in Docker, the native API, frontend and four read-only MT5 workers. It opens http://localhost:3100 once. Closing the browser or minimizing the launcher leaves the services running.

## One-time setup

1. Install Python 3.12 x64, Node.js and Docker Desktop. Create `.venv` and install `backend/requirements-windows.txt`. Run `npm ci` in `frontend`.
2. Install four separate portable MT5 terminals. Log into four distinct demo accounts in MT5 and save the login in the terminal. Never use real accounts.
3. Configure `mt5/demo.config.json` and `.env.windows` locally using the examples and the existing PostgreSQL credentials. Keep them out of Git.
4. Start Docker Desktop, then double-click the launcher. No installation or build runs on every start.

The launcher uses a prepared production build only when its rewrite points at the native API. Otherwise it uses Next development mode. To build once, set `BACKEND_URL=http://127.0.0.1:8000` in PowerShell and run `npm run build` from frontend.

## Operation

The service rows distinguish connected demo workers from stale quotes. A stale feed can occur outside market hours. The dashboard shows runtime health and still enforces the existing Start safeguards. The launcher never arms a strategy or sends orders.

Use **Stop Studio** to pause controls and stop only the managed processes. PostgreSQL and MT5 terminals remain running. Open positions and broker SL/TP remain in MT5; review them there. Closing the launcher offers minimize or stop. A second launcher opens status without starting another supervisor.

When Docker Research is running, the launcher asks before stopping only this Compose project's API and web. A manual worker, unknown listener or unverifiable process blocks startup. Stop manually started workers before launching. If the supervisor crashed, open the launcher and choose Stop Studio to request verified orphan recovery. If ownership cannot be verified, inspect processes manually. Never remove a live worker lock or delete ledger/intent files.

Logs rotate under `backend/data/launcher/logs`. Runtime metadata and stop requests are local and ignored by Git. The API exposes only sanitized launcher status. No firewall or Windows startup settings are changed.

## Troubleshooting and manual fallback

- **Setup required** — check the virtual environment, Node dependencies, Docker engine and both local configuration files.
- **Port occupied** — identify the owner of 8000, 3100 or 55432. The launcher does not kill unknown processes.
- **Blocked MT5** — check the demo login, server, portable data folder and symbol directly in MT5.
- **Stale feed** — check market hours and the latest tick. A connected terminal can have stale quotes.
- **Recovery required** — inspect the launcher logs. Preserve the SQLite intent database and broker history.

For manual operation, use the existing `scripts/run-windows.ps1 -Role` commands for api, web, wyckoff, smc, elliott and hybrid after starting PostgreSQL with the Windows Compose override. See README for commands.
