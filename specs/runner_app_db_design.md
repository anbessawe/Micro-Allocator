# Runner ↔ App Database Unification Design

## Problem

The daily engine loop (`runner.py`, cron at 09:35 in the `scheduler`
container) wrote to SQLite (`data/paper_ledger.db` / `data/live_ledger.db`)
while the web app reads/writes PostgreSQL. Result: cron trades never appeared
in the UI, UI deposits never appeared in the scorecard's ledger, and the new
`trading_mode` (paper/live/off) had no effect on the schedule.

## Decisions

- **(a) Unify on Postgres** — the runner gains `--use-app-db`, operating on
  the API's SQLAlchemy session (the same ledger the UI shows).
- **(b) Mode-aware** — the runner reads `kv_state.trading_mode` and honors it:
  `off` = engine idle (no orders), `live` = force a live Alpaca client,
  `paper` = Alpaca paper or the offline simulator with deterministic prices.
- The cron entry becomes `python runner.py --use-app-db` in
  `docker-compose.prod.yml`; the scheduler now also depends on `postgres`.
- The SQLite path (`python runner.py`, no flag) is unchanged for engine tests
  and manual cycles.

## Changes

### Backend

1. `core/db.py` — `SQLAlchemyVaultDB`: a VaultDB-compatible adapter over the
   API's ORM session exposing the full public surface the deterministic
   engines use (`get_state`, `set_state`, `has_ref`, `register_ref`,
   `get_engine_cash`, `get_position(s)`, `get_held_tickers`,
   `get_wash_locks`, `get_recent_ledger`, `transaction`, `commit`, `close`).
   A `_SQLAlchemyCursor` adapts sqlite3-style `?` placeholders to named
   `:p{n}` binds so `core/ledger.py` and `ops/scorecard.py` run unchanged on
   PostgreSQL. Money stays `Decimal`; the ORM column types serialize.
2. `runner.py`
   - `--use-app-db` flag; `_open_db()` picks SQLAlchemyVaultDB (with
     `init_db()` so a fresh DB is seeded) or VaultDB.
   - `_resolve_mode()` reads `trading_mode` from the ledger (default `paper`),
     stamps it into the broker cfg; `off` returns early with an idle message.
   - `_apply_simulated_prices()` mirrors the API's deterministic price map
     (VOO/QQQ/SPY/SGOV) for paper/off without Alpaca keys — the same fallback
     the dashboard uses, so positions are never valued at a flat 100.00.
   - Gate callback extracted to `_make_gate_fn` (unchanged VETO fail-safe).
3. `docker-compose.prod.yml` — scheduler cron runs
   `python runner.py --use-app-db`, `depends_on` postgres healthy, and gets
   `DATABASE_URL`.
4. `README.md` — documents the unified ledger and the mode-aware runner.

### Air-gap note

`core/db.py` imports only `sqlalchemy` + lazily-imported API ORM models;
`core/` still never imports `ai`, `ollama`, `httpx`, `requests`, or `edgar`.

### Tests

5. `tests/test_runner.py` — the runner's app-db path end-to-end against an
   in-memory/SQLite SQLAlchemy database: seeded `trading_mode=paper`,
   `--simulate-deposit` splits cash across engines, `off` idles, live mode
   without credentials fails cleanly, and the recorded ledger is visible
   through the adapter (same tables the API reads).

## Verification

- `pytest` (temp venv) — all suites green.
- `python runner.py --use-app-db` against a local SQLite-backed app DB.
- `cd frontend && npm run build` (no frontend changes expected).