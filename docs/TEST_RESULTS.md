# v0.3 verification
- Backend: 30/30 unittest tests passed with isolated SQLite and simulated broker object. Original tests plus causal prefix/mirror impulse, delayed pivot, MT5 tick-volume/spread importer, bracket gap/SL+TP ordering/fees/short/risk/holdout, four-strategy compare, disjoint walk-forward, durable intent uniqueness, real-account rejection, daily loss, simulated demo response/reconciliation/no duplicate and denied/unarmed control.
- Frontend v0.3 typecheck and production build verified; historical comparison points to bracket API. See final smoke note below.
- No actual MT5 connection or broker request. Windows terminal package, four accounts, broker execution/reconciliation against actual history, long-running risk and strategy correctness on real OHLC/ticks remain unverified. Mock broker test is not a live demo test.
- Engine patterns are formalized candidate approximations, not all discretionary variants; tick volume is broker proxy. Bracket OHLC model conservative but cannot infer exact tick order, leverage/FX account conversion or true broker fill price. Max drawdown sampled by closed bars; gap can exceed configured risk.

- HTTP smoke through Next.js rewrite: engine v0.3, Command Center HTML, four bracket results and four correctly offline demo slots PASS. Browser click-through still not verified.

## Local Windows acceptance (2026-12-25)
- Backend: 30/30 unittest tests passed on Windows with Python 3.12.10, isolated SQLite and simulated broker. The test module now disposes its SQLAlchemy engine before temporary-file cleanup to avoid a Windows SQLite file-lock warning.
- Frontend: `npm ci`, `npm run typecheck` and `npm run build` passed with the v0.3 package.
- Docker Compose: API and frontend images built, PostgreSQL/API health checks passed, and `GET /health`, `GET /api/research/engine`, `/docs`, and the Next.js API rewrite returned HTTP 200. Engine version was 0.3.0.
- Existing PostgreSQL volume was reused. Dataset count remained 1 and legacy backtest count remained 5. The existing local SQLite file hash was unchanged. No actual MT5 config was present, and the v0.2 MT5 example was retained alongside a separately named v0.3 example.
- No live MT5 terminal, account, broker feed, or broker request was used. Existing-data smoke checks were read-only.
