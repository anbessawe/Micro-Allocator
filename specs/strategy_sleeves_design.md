# Strategy Sleeves Design (items 2–4)

**Goal:** de-risk the radar sleeve, make BEAR regimes buy dips, add an
income/dividend sleeve, and let core weights rotate toward relative
strength — all toggleable so paper runs can A/B the conservative defaults.

## User decisions (2026-12-17)

- All four features built ("Yes" to the proposed order).
- BEAR dip-buy implemented as a **toggle** (`bear_core_dip`, default off)
  so paper can compare both behaviors.
- Radar diversification via an optional **`radar_etf`** (default empty):
  when set, half the radar cash buys the broad ETF first, the rest splits
  across the concentrated watchlist picks. Concentration stays opt-in.
- Income sleeve is a **4th engine** ("income") funded from deposit splits
  (default schema 60/20/10/10 in the UI; the engine split validator accepts
  any 4-way split summing to 1.0). `income_ticker` (e.g. JEPQ/SCHD) drives
  a gated `run_income_engine` buy.
- Core rotation (`core_rotation`, default off) ranks the core weight
  universe by 6-month momentum and redistributes weight above a
  `rotation_floor` (default 0.25) per holding. Fail-safe: tickers without
  enough history keep their configured weight.

## Implementation map

| Feature | Files |
|---|---|
| BEAR dip-buy | `engines/allocation.py` (`bear_core_dip` branch, `BEAR_CORE_SHARE=0.5`) |
| Core rotation | `engines/allocation.py` (`_rotated_core_weights`, floor + momentum normalization) |
| Radar ETF | `engines/sec_radar.py` (half-cash ETF sleeve gated by `RADAR_ETF`) |
| Income engine | `engines/allocation.py` (`run_income_engine`), `core/ledger.py` + `api/services/ledger.py` (4-way splits), `runner.py` (wired after radar) |
| Config/schema | `ops/config.py` (defaults + bool coercion), `api/schemas.py` (new fields + 4-way split validator), `api/services/sections.py` (pass-through) |
| UI | `frontend/src/types.ts`, `InvestmentsPage.tsx` (Strategy sleeves card, 4-way splits, report config fields) |
| Tests | `tests/test_engines.py` (14 new), updated `test_core.py`, `test_api_sections.py`, `test_scanner.py` |

## Acceptance criteria

1. `pytest` green (53 tests) incl. the AST air-gap test.
2. Frontend `npm run build` green.
3. Defaults reproduce the original behavior exactly (all toggles off,
   empty ETF/income tickers, 65/20/15 splits).
4. Each toggle independently verifiable in paper via Settings.
