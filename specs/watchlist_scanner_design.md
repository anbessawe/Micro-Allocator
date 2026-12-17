# Watchlist Scanner Design

**Goal:** the engine builds its own watchlist candidate suggestions (like the
architect's SOFI/RKLB/ASTS/TOST/IOT/CFLT analysis), proposes them after every
daily run, auto-applies them, and lets the user override anytime.

## User decisions (2026-12-17)

- **Data source:** Alpaca + Ollama (no new dependency). Alpaca-py 0.45 has no
  fundamentals endpoint, so the scanner scores *momentum and volatility* from
  real bars (1d/3mo/6mo) plus latest price; manual config `fundamentals` still
  override the deterministic gate when present.
- **Decision flow:** auto-apply with user override. The scanner writes
  `kv_state.watchlist_suggestion` after every run; the UI lets the user
  **Apply** or **Dismiss** it. The applied list is merged into the effective
  config's watchlist (user-typed watchlist wins on duplicates).
- **Frequency:** "look at the law and tax and how many times I can trade" —
  the scanner re-proposes only when trading reality makes the decision matter:
  a 14-day minimum between proposals, skipped entirely while wash-sale locks
  are active (fewer trading events), and only meaningful when radar cash can
  afford at least one minimum-order buy.

## Architecture (air-gap preserved)

```
runner.py --use-app-db (daily 09:35)
   └─ scanners/watchlist.py        <- runs inside the runner (outside core/)
        ├─ AlpacaMarketData.fetch_candidate_metrics()   (real bars via AlpacaBroker)
        ├─ deterministic score     (momentum 3m/6m, downside-volatility penalty)
        ├─ gate_fn("WATCHLIST_SUGGEST", summary) -> Ollama commentary (VETO-safe)
        └─ kv_state.watchlist_suggestion = JSON {tickers, scores, notes,
                                                generated_at, expires_at}
api/
   ├─ services/sections.py  -> merges suggestion into effective config watchlist
   ├─ routers/sections.py   -> GET/PUT /api/investments/watchlist-suggestion
   └─ schemas.py            -> WatchlistSuggestion schemas
frontend/InvestmentsPage.tsx -> "Engine suggestions" card in the report tab
```

`core/` is untouched: the scanner imports `core.broker` + `core.db` only
through the runner, so the AST air-gap test stays green.

## Scoring

For each candidate ticker (config `universe`, default 25 names):

- `mom_3m`, `mom_6m`: percentage price change over ~63 and ~126 trading days.
- `ret_1d`: latest-day change.
- `vol_3m`: stdev of daily returns over 3 months (penalty for wildness).
- `score = 100 * (0.5*norm(mom_6m) + 0.3*norm(mom_3m) + 0.2*norm(ret_1d)) - 10*norm(vol_3m)`
  where `norm(x)` is a min-max across the candidate set (bounded 0..1).

Candidates with missing bars are skipped (never fabricated), mirroring the
radar engine's fail-safe rule.

## Auto-apply semantics

- `kv_state.watchlist_suggestion` stores the proposal.
- Effective config watchlist = user watchlist + suggested tickers not already
  present (capped at `max_suggestion_tickers`, default 8 total additions).
- **Apply** copies `suggestion.tickers` into the saved section settings
  (dedup, user entries first). **Dismiss** sets `dismissed_at` and the card
  shows a hint until the next proposal.

## Frequency gate (kv_state)

`watchlist_scan_state = {last_scan: date, dismissed_at: date|null, suppressed_reason: str}`

Re-scan when: `trading_mode != off` AND no active wash locks AND
(`last_scan` older than 14 days OR never scanned) AND radar cash >= min_order.
Otherwise print the suppression reason and keep the previous suggestion.

## API

- `GET /api/investments/watchlist-suggestion` -> current proposal + gate state
  (auth required).
- `POST /api/investments/watchlist-suggestion/apply` -> merges suggestion
  tickers into section settings watchlist.
- `POST /api/investments/watchlist-suggestion/dismiss` -> records dismissal.

## Frontend

New "Engine suggestions" card at the top of the report tab (read-only report
convention: cards here are display + approve/dismiss actions, all editing
forms stay in Settings). Shows ranked tickers with scores, momentum, generated
date, Ollama notes, and Apply / Dismiss buttons. Loading/empty/error states
included.

## Acceptance criteria

1. `pytest` green incl. new scanner tests (scoring math, gate window, apply
   idempotence) and the AST air-gap test.
2. Frontend `npm run build` green.
3. Daily runner writes a suggestion JSON when the gate opens; suppression
   prints a reason otherwise.
4. UI shows the suggestion with Apply/Dismiss; applied tickers flow into the
   radar engine's next run.
