# Trading Mode (Paper / Live / Off) Design

## Goal

The investments engine should be driven by a persistent trading mode with
three states:

- **Paper** (default) — Alpaca paper credentials if configured, otherwise the
  deterministic `SimulationBroker`. Buys are capped by `virtual_cap`.
- **Live** — real Alpaca trading; requires `ALPACA_API_KEY`/`ALPACA_SECRET_KEY`
  and switching to it requires the app **password** (server-verified).
- **Off** — everything to zero: clears ledger, positions, wash locks, ref
  registry, and `virtual_cap`. Income/payment transactions, section settings,
  and recurring schedules are kept. Browser confirm only, no password.

The mode is stored in `kv_state` (`trading_mode`) so it survives restarts and
can be changed from the UI — today it was env-only (`ALPACA_PAPER`), which is
why nothing populated: no credentials + simulation broker + no sync step.

## Why nothing was populating (diagnosis)

1. `get_broker` falls back to `SimulationBroker` with **no prices** (defaults
   to a fake 100.00) — but nothing ever *calls* the broker's buy/sell path.
2. The daily loop that syncs Alpaca activities and submits allocation/radar
   orders lives in `runner.py` (CLI, separate SQLite `VaultDB`), not in the
   API. The web app only records manual deposits/payouts, so positions stay
   empty and the scorecard has no data.

## Changes

### Backend

1. `api/seed.py` — seed `trading_mode: "paper"`.
2. `api/services/ledger.py`
   - `get_trading_mode` / `set_trading_mode` helpers (validate paper|live|off).
   - `reset_ledger(db)` — delete all `LedgerEntry`, `Position`, `WashLock`,
     `RefRegistry` rows and reset `virtual_cap` to 0.00.
   - `get_dashboard_data` — mode now comes from `trading_mode` state
     ("paper" | "live" | "off"); `mode` literals widened.
   - `_resolve_prices` — in paper/off mode without Alpaca keys, use
     SimulationBroker prices **plus** a seed price map so VOO/holdings get
     sensible values (no more "Market data unavailable" with fake 100s).
3. `core/broker.py` — `get_broker` accepts an explicit mode; live without
   keys raises; off/paper without keys returns SimulationBroker with default
   prices.
4. `api/schemas.py` — `ModeRequest {mode, password?}`; `DashboardResponse.mode`
   and health mode become `paper|live|off`.
5. `api/routers/dashboard.py` — `PUT /api/trading-mode`: verify password for
   live (via `ops.security.verify_password`), apply reset when switching to
   off; `POST /api/trading-mode/sync` — runs the daily engine loop
   (sync activities + allocation + radar) through `runner`-equivalent logic
   against the API DB, returning counts. Dashboard endpoints return the new
   mode.
6. `api/main.py` — `/api/health` mode reflects `trading_mode` state.

### Frontend

7. `frontend/src/types.ts` — `mode: "paper" | "live" | "off"` everywhere;
   `InvestmentsSettings`-adjacent `TradingModeResponse`.
8. `frontend/src/pages/InvestmentsPage.tsx` — new **"Trading mode"** card in
   Settings: shows current mode, Paper/Live/Off selector; Live prompts for the
   password (inline dialog form), Off prompts `window.confirm` ("sets
   everything to zero"). Both POST `/api/trading-mode` then reload the
   dashboard loader.
9. `frontend/src/components/layout/AppShell.tsx` + `OverallPage.tsx` — mode
   badges handle "off" (gray "Off" badge instead of Paper).

### Tests

10. `tests/test_api_sections.py` — assert seeded mode is paper; PUT
    trading-mode to off resets ledger (deposit → zeros); live without
    credentials → 400; wrong password → 401.

## Verification

- `cd frontend && npm run build`
- `pytest` (temp venv).