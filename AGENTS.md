# AGENTS.md — the operating manual

**This file is the ONLY orientation doc.** The old note.md / CODEBASE.md / README.md / architecturalnotes.md died here (the user, 2026-12-30: "remove all .md and codebase as that is confusing you and we are circling back") — their live content folded in below; the slice history lives in the git log + commit messages; the app + its code are the rest of the documentation. Re-explore the tree per slice instead of reading a map.

## Rules (the standing contract)

- **Accuracy Over Brevity:** never sacrifice correctness, edge-case handling, or input validation to save lines. Every public function carries complete type hints and explicit error handling.
- **Architectural Air-Gap:** `core/` MUST be 100% deterministic Python and MUST NEVER import `ai`, `ollama`, `httpx`, `requests`, or `edgar`. (The old AST test died §12.7zzz21 — this rule IS the enforcement; ruff's import checks catch most drift.)
- **Financial & Tax Precision:** ALL currency, share counts, prices, and tax math use `decimal.Decimal` (`ROUND_HALF_UP`), stored as `TEXT` in SQLite. NEVER `float` for money. No JSON floats for money — Pydantic `_strict_decimal` rejects floats/bools/non-finite (422); `MultiLineChart` converts to JS `Number` for SVG geometry only.
- **Paper vs. Live Isolation:** paper mode (`ALPACA_PAPER=true`) uses `data/paper_ledger.db` + enforces `virtual_cap`; live mode uses `data/live_ledger.db`.
- **AI Fail-Safe Contract:** all omlx calls use Pydantic `model_json_schema()`, `temperature=0.0`, and default to `VETO` on any timeout, connection error, or schema validation failure. The LLM is the **omlx server on m4-max** (Tailscale `100.92.57.68:11434`, model `Qwen4-35B-A3B-Uncensored-oQ4e-mtp`, key via `LLM_API_KEY`) — not Ollama; the `OLLAMA_HOST`/`host.docker.internal` fallbacks are legacy.
- **Uploads are pure JSON, not multipart.** CSV imports send `{csv_text}`; document uploads send `{text}`/`{raw_base64}` (client-side base64). No `UploadFile`/`python-multipart` anywhere — keep it that way.
- **Alembic parity:** head = `0025_money_column_type`; a new migration's parity is the deploy's own startup check (the alembic runner fails loudly on drift). SQLite batch-mode gotchas: an FK column added to an existing table needs the NAMED `batch_op.create_foreign_key` pattern; keep `server_default` on added not-null columns; a raw rebuild must mirror the ORM's DECLARED types, not the pre-Alembic shape (0025 fixed a VARCHAR/NUMERIC OID mismatch); the legacy-stamp path stamps at head — a migration's data move only runs on a tracked DB.
- **`formatPercent` has two behaviors** (`frontend/src/lib/format.ts`): numbers → `toFixed(1)`; decimal strings → integer string-shift truncation at 2 decimals (not rounding). The Tax tab uses its own `rateToPercentLabel`. Call sites updated knowingly.
- **`InvestmentsSettings.splits` must include all four buckets** (`core`, `radar`, `shield`, `income`) summing to 1 — a GET→PUT round trip 422s when `income` is dropped.
- **Cadence occurrence math lives in `sections._occurrence_offsets`** — returns `(label_index, months_from_start)` pairs; `months_from_start` is what `duration_months` cuts off against. Legacy named scenarios saved before cadence default to `monthly` on apply.
- **OCR is Ghostscript + Tesseract, degrade-safe.** `ocr_pdf_pages` fails safe to `([], [])`; `MAX_PDF_PAGES = 25` → 400. The SDD walk runs the real path against the running app (no monkeypatches).
- **`LLM_HOST` guard is warn-only.** Unset counts as local; `100.` (Tailscale CGNAT) is on the local list, so prod's omlx endpoint passes silently. omlx requires a non-empty `Bearer` key.
- **IA:** Report tabs read-only; Settings owns entry/edit; Forecast tabs are playgrounds. Grids use `frontend/src/components/grid/DataTable.tsx`.

## Process

- **SDD loop (spec-driven, from 2026-12-31):** every feature/bugfix/refactor slice runs the SDD loop — the BA subagent (`.opencode/agents/ba.md`) writes `features/<slice>.feature` (the SPEC: Gherkin, checkable via HTTP request or deployed page only), the lead writes `features/<slice>.plan.md` (the HOW: target files, contracts, key decisions, risks + the task checklist, ticked as the build progresses). Big slices (2+ files, a migration, a contract change, a called-out risk) get the plan-checker (`.opencode/agents/planner.md`) to review the plan BEFORE the build; small slices self-check. The builder implements, the verifier (`.opencode/agents/verifier.md`) walks the scenarios against the running app. Spec + plan retire into the slice's commit record after the walk; a pin re-enters only when a prod bug escapes. See `.opencode/skills/sdd/SKILL.md` + `.opencode/rules/prod-is-the-judge.md`. (The SDD skill + agents also live globally at `~/.config/opencode/skills/sdd` + `~/.config/opencode/agents/` — the repo's copies carry THIS app's constraints: money decimals, the air-gap, the AI fail-safe.)
- **Verification loop:** `ruff check core ai api engines ops runner.py`, `npx tsc --noEmit && npm run build` (frontend), then the deployed prod smoke — no pytest, no vitest (both died §12.7zzz21). Commands: `.opencode/skills/sdd/references/verify.md`.
- **Questions move to the BA:** the lead stops stopping to ask clarifying questions — the BA asks them before the scenarios exist (2–4 max, each with a recommended default). The lead relays them.
- **Subagent roster:** ba (specs the slice) + planner (reviews big slices' plans) + verifier (walks the scenarios) + the built-ins (explore/general). No qwen4 delegation — the lead implements directly (user, 2026-12-21).
- **Reading discipline (user, 2026-12-23):** files under ~600 lines get ONE full `read`; big files get grep-first, offset-sliced reads. An edit can inject a stray `\x00` that makes `read` refuse the file as "binary" — scan for NUL bytes and strip them.
- **Progress check, 10-count cap (user, 2026-12-21):** after each tool call ask "did this give new information, or move toward the goal?" At 10 consecutive no-progress calls, STOP and change approach.
- **One commit per slice (user, 2026-12-23):** finish build + verify FIRST, then ONE commit containing the code AND its record together. Push + deploy after that single commit.
- **Ask before committing (user, 2026-12-23):** never commit (or push) on your own initiative — REPORT the result and wait for the go-ahead, unless the slice loop is pre-approved for the run.

## Prod / deploy

- Remote: `ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "…"'` (Tailscale host `100.70.66.15`, repo at `~/micro-allocator`).
- Deploy: `git pull` + `docker compose -f docker-compose.prod.yml up -d --build`.
- URL: https://money.cascadeplanner.com · DB via `docker-compose.prod.yml exec -T postgres psql` · openapi at `/api/openapi.json` (NOT `/openapi.json`).
- **Prod API credentials:** username `Michaelhaile83@gmail.com` (case-insensitive), temporary password `h6aX6EPcGMZyDnk` (user-created 2026-12-21; the user swaps to a personal password later via the UI change-password card — the live gate and the kv_state override then agree, after the 2026-12-30 fix). Login: `POST /api/auth/login` `{"username": "...", "password": "..."}` → session cookie. Cloudflare 1010 blocks the default urllib UA — send a browser `User-Agent`. The scripts family reads `MA_USER`/`MA_PASSWORD` (defaults in `scripts/_credentials.py`).
- **Prod smoke:** `curl https://money.cascadeplanner.com/api/auth/me` → 200 after every deploy; the fuller `scripts/prod_smoke.py` (login → openapi check → live-gate suggest → commit → accept → re-accept → cleanup) runs via `cat scripts/prod_smoke.py | ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "cat > /tmp/prod_smoke.py && python3 /tmp/prod_smoke.py"'` (stdin is the only reliable transfer — scp lands on the host, not inside WSL).
- **Prod reset ("clean the app"):** `scripts/prod_reset.py` — one idempotent run clears mortgage statements / recurring entries / import batches / document audit rows / accounts (`--keep-cash` keeps accounts + balances) / the ledger (trading mode off, then RESTORED). When the user asks for a clean app, run THIS. Pipe it like the smoke script.
- **Prod walkthrough:** `scripts/prod_walkthrough.py` (clean slate → live-omlx preview → account create → commit → Zelle split → balance/alerts/reports). **Folder-import driver:** `scripts/folder_import_sim.py` (replays the UI queue flow for a whole folder; run inside WSL).

## Open threads

- **Blocked on the user (the S6 gate):** the W-2 template + investment-account statements gate S6 (investments/401k), the W-2 gross-baseline reconciliation (D5 — the variance card lights up when a W-2 exists), and the garnishment/deferred inputs (D12). Everything else in the decision log shipped.
- **User-deferred (do not re-raise):** the §12.3 watched-folder import; the §12.5 card-sign auto-correction; §11.10 (PWA/mobile polish) + the 2026-12-20 skip list (OCR vision fallback, OFX/QFX bulk imports, multi-user/household).

## Slice-log pointer

Every slice's record (what/why/verification + its retired scenarios + the plan's outcome) lives in its commit message + the `features/` retirement. The narrative era (note.md §12.7z*) is closed — `git log --oneline` is the slice index.