# Backend v0.3 — release scope

## API contract (localhost)
OpenAPI: http://127.0.0.1:8000/docs (start backend first). No credentials or MT5 writes from API.
- GET /health, /api/strategies, /api/research/engine: health, version, registry and models.
- GET/POST /api/datasets, GET /api/datasets/{id}?limit=...: validated CSV/TSV, optional point (to convert MT5 spread points), price_basis=bid|mid|unknown, volume_kind=tick|real|unknown, offset_minutes. Explicit offset, no fabricated bars. Stored summary has provenance. Existing datasets still work.
- GET /api/research/annotations/{dataset_id}: causal chart events. event.time is known-at closed bar; occurred_at is original pivot time if applicable. Direction, zone_low, zone_high optional. Labels represent candidate definitions, not true institutional orders.
- POST /api/research/bracket: single simulated strategy. Run parameters below. POST /api/research/bracket/compare: 4 fixed default strategy parameter sets, same dataset/cost/risk/holdout, separate starting balances. Results persist in existing run history.
- POST /api/research/walk-forward: BracketConfig plus train_bars, test_bars, max_folds; chronological non-overlapping test folds, fixed parameters and reset capital per fold. No optimization or tuning on holdout. Returns per-fold metrics; not a continuous equity series.
- POST /api/backtests, /api/research/compare: legacy target-state simulator remains backwards compatible; do not confuse with bracket_v1.
- GET /api/demo/status: four account snapshots, tick age, broker history, state and aligned bar flag. OFFLINE means heartbeat absent/stale; snapshot is not a fresh broker query.
- POST /api/demo/{slot|all}/control: {"enabled":true|false}; local dashboard Origin + X-Studio-Control: local-demo required. Start rejects non-armed, non-paused, stale, offline, reconciliation-needed, and (all) mismatched candle timestamps. Pause never closes positions.
- GET /api/demo/{slot}/journal, /intents?limit=100, /history: local audit, durable sanitized intent history, and last 30-day broker snapshot (when available), respectively. Broker history deal count is not complete round-trip trade count; no invented metrics.
- No order-placement endpoint, real account support, public access, or user credential submission via API.

Example request body to /api/research/bracket/compare (illustrative simulation only, not a financial recommendation):
```json
{
  "dataset_id": "synthetic-eurusd-1",
  "segment": "holdout",
  "split_pct": 70,
  "initial_balance": 10000,
  "units": 1000,
  "spread_bps": 1.2,
  "slippage_bps": 0.2,
  "commission_per_side": 0.15,
  "overnight_charge": 0,
  "point": 0.00001,
  "price_basis": "mid",
  "stop_points": 200,
  "take_points": 400,
  "max_loss_pct": 0.25,
  "max_drawdown_pct": 3,
  "max_daily_loss_pct": 2,
  "max_daily_entries": 5,
  "max_spread_points": 25
}
```
For broker-export candles verify bid/mid basis and exact instrument point, contract size and account currency. CSV itself does not reliably expose these. Synthetic dataset simply illustrates mechanics. All cash normalized to quote currency; sized in base units, no simulated leverage. Real DEMO volume is lots specified by user and broker; don't treat identical numeric units as lots. Walk-forward parameters are fixed a priori; no performance claims.

## Engine v0.3
- Wyckoff: relative tick volume/climax, range/Phase A–E candidates, Spring/UT, SOS/SOW confirmation, secondary tests, low-activity pullback, expiration. It is rule-based approximation, not an authoritative full discretionary phase assignment.
- SMC: delayed confirmed pivots, equal-extrema, break of structure / change of character, sweep, displacement, 3-candle FVG/last opposing OB candidate, mitigation/invalidation/expiry. No claim of actual institutional liquidity/intent. No full session/HTF variants yet.
- Elliott: six alternating pivots and strict classic impulse tests, delayed confirmation, wave labeling at confirmed_at, simple zigzag/flat candidate, origin invalidation/expiry. Diagonals, triangles, complex combinations and truncated fifth not implemented; alternative counts are possible. No historical fills at earlier pivot timestamp.
- Hybrid two-of-three active states/no contradictory state; shared configurable period/confirm/hold. Individual default parameters intentionally differ. Four truly separate simulated portfolios and demo accounts.
- Strategies are deterministic and prefix-tested, not a proven source of profit. Stop/target parameters are illustrative, not investment recommendations.

## Demo worker state
Separate Windows portable terminal per account. Read-only default, local --arm-demo plus freshly enabled Start required, account_info mode + login/server checks immediately before possible order. Dedicated terminals must never switch to real accounts. Process slot lock prevents duplicate workers. Poll 2s; compare last closed bar timestamp, not guarantee zero latency. Start cannot replay a just-closed bar from before arm time. Validate OHLC, spread, point, tick time, volume step, stop distance, estimated stop loss, margin, daily loss, max daily entries and drawdown. Existing position/order prevents new entry.

Durable SQLite backend/data/demo/intents.sqlite:
- RESERVED: inserted unique slot/account digest/symbol/bar, before broker check.
- CHECK_REJECTED/CANCELLED: no send. RESERVED on restart with exclusive worker lock is safe to cancel.
- SENDING: committed immediately before demo request. Crash or response loss remains uncertain; no resend.
- FILLED: broker reports DONE and a deal ID. Partial/unverified/exception → UNKNOWN. Worker pauses.
- Reconnect automatic read-only match of unique full-volume entry deal with deterministic comment, magic and symbol. RECONCILED only on positive evidence. Zero/ambiguous/multiple partial fills remain locked; MT5 operator manually investigates. Preserve prior v0.2 ledger if legacy blocked.
- Actual terminal/account mode checked but no SDK atomic identity+send transaction exists; dedicated terminals, no account switching, no public access. Never use on real accounts.
- Append JSONL audit and SQLite intent history. Risk peak/day baseline persists; do not delete database or ledger to bypass caps. Daily baseline is first observed equity UTC day, not exact midnight if worker was offline; deposits or external changes can distort metrics. Bracket broker SL/TP persists after Pause; risk gates do not automatically flatten.

## Verification and remaining work
Cloud can test deterministic model, API, mock adapter and frontend compile. Windows package/terminal/broker integration requires a real operator-controlled demo account, no passwords sent in chat. No broker order in cloud tests. Verify read-only feeds and test fixtures, then user can decide to arm demo. Broker leverage/cross-currency, actual slippage/fees, data gap handling, history match comment behavior, partial fills/recovery, real-time UI load, full discretionary strategy variants, Postgres integration and long-running stability are not verified. See CODEX_BACKEND_V03.md.
