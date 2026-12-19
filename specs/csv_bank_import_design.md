# CSV Bank Import — Design

## Goal

Let the user import a bank/checking statement CSV into the tracker with a
**preview → confirm → commit** flow, so recorded income/payment transactions
(and therefore the Incomes/Payments reports and forecast baselines) come from
real statements instead of manual entry. Deterministic parsing only: no AI in
this slice, but the preview/commit/dedupe plumbing is reused by the planned
PDF/W-2 document ingestion.

## Data model (Alembic `0003_bank_imports`)

- `merchant_rules` — `id`, `pattern` (lowercased, unique), `category`
  (must exist in `financial_categories`), `priority` (int, higher wins),
  `created_at`, `updated_at`.
- `transactions.import_hash` — nullable `String(64)` + non-unique index.
  `sha256(account | ISO date | signed amount 2dp | trimmed description)`.
  Manual transactions leave it `NULL`.

## API (`/api/imports`, all session-gated)

- `POST /preview` — `{csv_text, account?, mapping?}` → parsed rows with
  suggested category, source (`bank|rule|fallback`), duplicate flag, per-row
  errors, plus resolved column mapping and warnings. Read-only.
- `POST /commit` — `{account?, filename?, rows[]}` → inserts approved rows in
  one transaction; skips duplicates; returns counts + ids + skipped lines.
- `GET/POST /rules`, `PUT/DELETE /rules/{id}` — merchant→category rules.

## Parsing contract

- CSV only (≤ 2,000,000 chars, ≤ 5,000 data rows). Delimiter sniffed among
  `, ; \t`, fallback `,`.
- Header required. Auto-mapped columns: date (`date`, `posted`, `transaction
  date`), description (`description`, `payee`, `merchant`, `memo`, `details`,
  `name`), amount (`amount`, `transaction amount`) or debit/credit
  (`debit`/`withdrawal` vs `credit`/`deposit`), optional category. Explicit
  `mapping` overrides auto-detection; values are header names.
- Dates: ISO `YYYY-MM-DD`, `YYYY/MM/DD`, `MM/DD/YYYY`, `MM/DD/YY`,
  `MM-DD-YYYY`. US month-first.
- Amounts: strip `$`, commas, spaces, quotes; parentheses mean negative;
  credit positive / debit negative when split columns are used. `Decimal` only,
  quantized to cents, never floats.
- Invalid date/amount/description rows are returned with `errors` and are not
  committable.
- Category: bank-provided category if it exists → `bank`; else merchant rule
  (priority desc, then longest pattern) → `rule`; else fallback
  `Other Income`/`Other Expenses` by sign → `fallback` (shown for review).
- Sign rules match manual entry: income categories require `amount > 0`,
  payment categories require `amount < 0`; `Child Support` auto-flags
  `is_child_support`.

## Dedupe semantics

Re-uploading the same statement must not double-count, while two genuinely
identical same-day charges must still both import. Per hash: let `existing` =
number of committed transactions with that hash, `seen` = occurrences already
processed in this request. A row is a duplicate when `seen < existing`; commit
skips exactly that many rows per hash. This is a multiset comparison, not a
plain unique constraint (hence the non-unique index).

## Frontend

- `BankImportCard` in Incomes Settings and Payments Settings: choose CSV +
  account → Preview → summary counts, warnings, preview grid, "needs review"
  list for fallback rows with category selects, invalid-row list, Commit.
- `MerchantRulesCard` (rendered by the import card): list/add/delete rules so
  future previews suggest categories automatically.
- Read-only report tabs stay untouched; all imports happen from Settings per
  the IA. Loading/empty/error states and responsive layout required.

## Security

- Every endpoint requires a session; CSV text is treated as untrusted input.
- No raw SQL, parameterized ORM queries only; category names validated against
  `financial_categories`; descriptions/notes length-bounded and rendered as
  text (React escaping, no `dangerouslySetInnerHTML`).
- Errors include line numbers and reasons but never echo full file contents.
- Hash is deterministic and contains no secrets; file text is not persisted.
