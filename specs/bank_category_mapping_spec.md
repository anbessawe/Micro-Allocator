# §12.1 — Bank-category resolution: map, or suggest creating (spec)

Design-first draft for approval. Today a CSV row's bank-provided category is
used only when it **exactly** equals an app category name; any other bank
label falls through to merchant rules and then to `Other Expenses` /
`Other Income`. Capital One's labels (`Dining`, `Merchandise`,
`Payment/Credit`, `Gas/Automotive`, …) never match, so whole statements land
in Other Expenses.

New policy (user, 2026-12-20): **take the bank's category; map it to the
closest existing app category when one is close; otherwise suggest creating
a new category named after the bank's label.** Examples from the user's
Capital One CSV:

| CSV row (bank category, amount) | expected |
|---|---|
| `2026-12-11,…,Payment received. Thank y,Payment/Credit,,3500.00` | no close match → propose a **new** category `Payment/Credit` (positive → income type) |
| `2026-03-29,…,AMAZON RETA* BC16870J2,Merchandise,105.82,` | no close match → propose a **new** category `Merchandise` (negative → payment type) |

## Resolution pipeline (per CSV row, deterministic, no LLM)

Given the row's trimmed bank category `bank_category`, the row's sign
(`row_is_income = amount > 0`), and the existing app categories
(name → `is_income`). Every mapping candidate must be **sign-compatible**:
`compatible(name) := categories[name] == row_is_income` — `commit_import`
rejects income categories with a negative amount and payment categories
with a positive amount, so a sign-mismatched suggestion would fail the
whole commit. (Found on real data: Capital One's `Other` credits and
debits share one label; a sign-blind token match would map both to the
same category and the commit would 400.)

| step | condition | result | `category_source` |
|---|---|---|---|
| 0 | `bank_category` empty | merchant rule → else sign fallback `Other Income` / `Other Expenses` (**unchanged**) | `rule` / `fallback` |
| 1 | an alias exists for the alias key, its target still exists **and** is compatible | the alias's app category | `mapped` |
| 1b | alias exists but the target is missing or not compatible | ignore the alias, continue | — |
| 2 | normalized **or** squashed bank label equals an app category name **and** compatible | that category | `bank` |
| 3 | token-subset close match (either direction) among compatible categories | the closest compatible app category | `mapped` |
| 4 | merchant rule matches the description | the rule's category (unchanged — a rule may still be wrong-signed; that stays a commit-time 400 as today) | `rule` |
| 5 | otherwise | **propose a new category** named after the bank label, typed `is_income = row_is_income` | `new` |

**Normalization** (`normalize_category_label`, pure):
lowercase → every non-alphanumeric run becomes one space → drop stopwords
`{and, the, of, a, an}` → collapse/strip spaces. `squash_label(value)` =
the tokens joined with no spaces (so `Health Care` == `Healthcare`).
Step 2 compares both forms (normalized equality catches `other` ==
`Other`, squashed equality catches `Health Care` == `Healthcare`).

**Close match (step 3):** compare token sets; a match is a non-empty token
set that is a subset of the other (`Dining` ⊆ `Food Dining` → `Food &
Dining`; `Other` ⊆ `Other Expenses` / `Other Income` → sign picks the
compatible one). Several candidates → fewest extra tokens, then
alphabetical app name. No edit distance and no synonym table in this slice
(deferred — `Gas/Automotive`, `Travel`, `Payments and Credits` would
otherwise be guesses the user did not ask for; they fall to **new**).

**Proposed name (step 5):** `bank_category` whitespace-collapsed and
truncated to 80 chars (the `FinancialCategory.name` limit). The row keeps
`bank_category` (raw trimmed label) so the UI can group rows and call the
alias endpoint.

### Dry run on the real Capital One CSVs (2026-12-20)

Bank labels present: `Airfare, Dining, Entertainment, Gas/Automotive,
Health Care, Insurance, Internet, Lodging, Merchandise, Other, Other
Services, Other Travel, Payment/Credit, Phone/Cable, Professional
Services, Fee/Interest Charge`; seeded app categories: `Salary,
Retirement, Bonus, Freelance / Contract, Rental Income, Dividends &
Interest, Side Business, Gifts & Inheritance, Other Income, Housing,
Mortgage, Child Support, Food & Dining, Transportation, Insurance,
Entertainment, Utilities, Personal Care, Healthcare, Debt Payments,
Taxes, Other Expenses`.

| bank label | outcome | source |
|---|---|---|
| `Entertainment`, `Insurance` | exact app category | `bank` |
| `Dining` | `Food & Dining` (token subset) | `mapped` |
| `Health Care` | `Healthcare` (squashed equality) | `mapped` |
| `Other` | `Other Expenses` for debits, `Other Income` for credits (sign-compatible subset) | `mapped` |
| `Airfare`, `Gas/Automotive`, `Internet`, `Lodging`, `Merchandise`, `Other Services`, `Other Travel`, `Phone/Cable`, `Professional Services`, `Fee/Interest Charge` | propose **new** payment category | `new` |
| `Payment/Credit` | propose **new** income category (rows are positive credits) | `new` |

Every `new` group is resolved in the preview (Create / Map to existing… /
per-row override) before the CSV commits — first import needs those
decisions, later imports resolve immediately (`bank` once created, or
`mapped` via an alias).

**Same label, both signs:** if a label never resolves by step 1–3 and
appears on both debit and credit rows, it yields two groups with the same
proposed name (one income, one payment). Creating the category satisfies
the matching-sign group (resolves `bank`); the other-sign group still
proposes the same name, which now conflicts with an existing category.
The panel disables **Create** for a group whose proposed name already
exists (trimmed/collapsed/lowercased equality, matching the server's
duplicate rule) and steers to **Map to existing…** or per-row overrides;
the server still answers 409 as the backstop.

## What commits

- `new` rows are **not committable** until resolved in the preview:
  - **Create category** → `POST /api/tracker/categories` → re-preview → the
    row resolves at step 2 (`bank`).
  - **Map to existing…** → `POST /api/imports/aliases` → re-preview → the
    row resolves at step 1 (`mapped`), and every future import of that bank
    label maps automatically.
  - **Per-row override** (the existing category dropdown) → the override is
    used for that line's commit payload.
- `frontend/src/lib/imports.ts::buildCommitRows` skips `new` rows **unless**
  an override exists for the line. The preview UI states how many rows need
  a decision and that they will be left out otherwise.
- Fallback rows (no bank category at all) keep today's behaviour (committed
  with the sign-fallback category unless overridden; flagged in review).
- `commit_import` validation is unchanged: unknown category → 400;
  `is_income` categories require positive amounts and payment categories
  require negative amounts (so a new category's `is_income` **must** match
  its rows' sign — enforced below).

## Backend

### `api/services/imports.py`

```python
def normalize_category_label(value: str) -> str: ...
def squash_label(value: str) -> str: ...
def category_alias_key(value: str) -> str:       # slug: normalized tokens joined with "-" ("payment-credit")

def resolve_bank_category(
    bank_category: str,
    categories: Mapping[str, bool],              # app category name -> is_income
    aliases: Mapping[str, str],                  # alias key -> app category name
    row_is_income: bool,                         # amount > 0
) -> Tuple[str, Literal["bank", "mapped", "new"]]: ...

ALIASES_KEY = "bank_category_aliases"            # KVState key, JSON object
def list_category_aliases(db: Session) -> List[Dict[str, str]]:
    """[{key, bank_category, category}] sorted by bank_category; entries whose
    target category no longer exists (or malformed rows) are dropped (fail-safe)."""
def get_category_aliases(db: Session) -> Dict[str, str]:   # alias key -> category
def set_category_alias(db: Session, bank_category: str, category: str) -> List[Dict[str, str]]:
    """Upsert by alias key; ValueError when either side is blank or the category
    does not exist. Writes KVState JSON and returns the full list."""
def delete_category_alias(db: Session, key: str) -> bool:  # False when missing
```

- `_suggest_category(db, categories, description, bank_category, amount, rules=None, aliases=None)`:
  apply the table above with `row_is_income = amount > ZERO`. `aliases=None`
  → read via `get_category_aliases`. `preview_import` loads aliases **once**
  (fail-safe `{}` on error) and passes them for every row (same pattern as
  the pre-loaded `rules`).
- The row's `bank_category` is the trimmed raw value when the resolved
  mapping has a category column and the cell is non-empty (else `None`).
- Warnings: when `new_category_rows > 0`, append
  `"{n} row(s) use a new bank category ({names}) — create the category or
  map it to an existing one before importing."` (`names` = distinct
  proposed names sorted, first 3 then `…`).

### `api/services/tracker.py`

```python
class CategoryConflictError(ValueError): ...
def create_category(db: Session, payload: CategoryCreate) -> FinancialCategory:
    """Collapse name whitespace (blank → ValueError); reject a duplicate that
    normalizes to an existing category name (CategoryConflictError → 409);
    insert FinancialCategory(name, description, is_income)."""
```

### `api/schemas.py`

- `ImportPreviewRow.category_source: Literal["bank", "mapped", "new", "rule", "fallback"]`
  and new `bank_category: Optional[str] = None`.
- `ImportPreviewResponse.new_category_rows: int = 0` (non-error,
  non-duplicate, source `new`). `valid_rows` semantics unchanged.
- New: `CategoryCreate {name: str[1..80], description: str[0..200] = "", is_income: bool = False}`;
  `BankCategoryAlias {key, bank_category, category}`;
  `BankCategoryAliasCreate {bank_category: str[1..120], category: str[1..80]}`;
  `ImportAliasesResponse {aliases: List[BankCategoryAlias]}`.

### Routes

- `api/routers/tracker.py`: `POST /api/tracker/categories` (auth) →
  `CategoryResponse` 201; `CategoryConflictError` → 409, `ValueError` → 400.
- `api/routers/imports.py` (auth on all):
  - `GET /api/imports/aliases` → `ImportAliasesResponse`.
  - `POST /api/imports/aliases` → upsert, returns `ImportAliasesResponse`;
    400 on blank/unknown category.
  - `DELETE /api/imports/aliases/{key}` → `{"deleted": True}`; 404 unknown.

## Frontend

- `types.ts`: `ImportPreview.category_source` union extended, `bank_category:
  string | null`, `ImportPreview.new_category_rows: number`; `CategoryCreate`?
  (inline payload types not needed); `BankCategoryAlias {key, bank_category,
  category}`, `ImportAliasesResponse`.
- `lib/imports.ts`:
  - `buildCommitRows`: skip `new` rows without an override.
  - `newCategoryRows(preview)`: clean (non-error, non-duplicate) `new` rows.
  - `newCategoryGroups(preview)`: `Array<{ name: string; bankCategory: string;
    isIncome: boolean; rows: ImportPreviewRow[] }>` grouped by (proposed name,
    sign of `amount`: `"-"` → payment, else income).
  - `importSummary`: add `newCategories` (= `newCategoryRows(preview).length`).
  - `CATEGORY_SOURCE_LABELS` / badge variants extended: Bank (`bank`),
    Mapped (`mapped`), New (`new`, warning), Rule (`rule`), Fallback
    (`fallback`, warning).
  - `rowStatus(row, overridden)`: `invalid` | `duplicate` | `needs_category`
    (`new` without override) | `ready`, with `rowStatusLabel` /
    `rowStatusBadgeVariant` and the source label/variant helpers exported
    from `lib/imports.ts` so the hub's queue items reuse them.
- `components/imports/CategoryMappingPanel.tsx` (new, reusable — the §12.2
  Imports hub reuses it in its CSV queue item):
  - Props: `{ preview, categories: Category[], overrides: Record<number,
    string>, onOverride(line, category), onCreateCategory(name, isIncome):
    Promise<void>, onMapAlias(bankCategory, category): Promise<void>,
    busy?: boolean }`.
  - **New bank categories** section: one block per group — heading
    `New "{name}" · {n} row(s) · {income|payment}`, up to 3 example
    descriptions, **Create category** button (`onCreateCategory`; disabled
    with an inline hint `A category named "{name}" already exists — map it
    or override rows` when `categories` already has that name under the
    trimmed/collapsed/lowercased equality used by `create_category`), **Map
    to existing…** Select (only categories whose `is_income` matches the
    group's sign) + a separate **Map** button → `onMapAlias(bank_category,
    target)` — the Select only stages the choice, and `onMapAlias` takes
    the row's raw bank label (a group's `bankCategory`), not the proposed
    name, plus per-row category Select overrides for the group's rows.
  - **Needs review** section: fallback rows with per-row category Select
    (moved from `BankImportCard`).
  - Loading/busy states disable controls; callback rejections render an
    inline destructive `Alert` (`safeErrorMessage`).
- `BankImportCard.tsx`:
  - Pass full `categories` (already a prop) into the panel.
  - `onCreateCategory`: `POST /api/tracker/categories` then re-preview
    (`handlePreview`); `onMapAlias`: `POST /api/imports/aliases` then
    re-preview (re-preview resets overrides).
  - Grid columns: Source badge uses the extended labels/variants; Status
    cell uses the new `rowStatus` (adds a warning **Needs category** badge).
  - Summary badges gain `New category: {n}` (warning variant); when
    `commitRows.length === 0` but new rows exist, the Commit button stays
    disabled and an info line says those rows need a category decision
    first.
  - Replace the inline needs-review block with `<CategoryMappingPanel />`.
- `components/imports/BankCategoryAliasesCard.tsx` (new): list
  `GET /api/imports/aliases` (bank label → category, per-row Delete with
  busy state, loading/empty/error states; empty state "No bank-category
  mappings yet"); refreshed via a `nonce`/reload when the CSV card maps a
  new alias. Rendered under the CSV import card next to
  `MerchantRulesCard` (moves to the hub's **Rules** tab in §12.2).

## Tests

- **Backend** (`tests/test_api_imports.py`, `tests/test_api_tracker.py`):
  normalization units (`normalize_category_label`, `squash_label`,
  `category_alias_key`); close-match (`Dining` → `Food & Dining` mapped;
  `Health Care` → `Healthcare` mapped; `Merchandise` → new;
  `Payment/Credit` → new with proposed name + `bank_category`); sign-aware
  mapping (`Other` debit → `Other Expenses` mapped, `Other` credit →
  `Other Income` mapped; a `Health Care` debit maps but a `Health Care`
  credit does not → new income; an alias pointing at a payment category is
  ignored for a positive row → new); rule beats
  new (`Merchandise` + `amazon` rule → rule); alias mapping (POST alias →
  preview source `mapped`; delete → back to new); `new_category_rows`
  count + warning text; `POST /api/tracker/categories` 201 / blank 400 /
  normalized-duplicate 409 / auth 401; after creation the same preview row
  resolves `bank` and commits; commit of a `new` category name without
  creation still 400; aliases routes auth/400/404; alias targets a deleted
  category → dropped on read.
- **Frontend** (`lib/imports.test.ts`, `CategoryMappingPanel.test.tsx`):
  `buildCommitRows` skips `new` rows without an override and keeps them with
  one; `newCategoryGroups` grouping by name+sign; `importSummary` new count;
  label/variant helper; panel renders groups, calls `onCreateCategory` /
  `onMapAlias`, renders per-row overrides, disables Create on an existing
  name; alias card empty/delete flow (top-level mock of `api`).

## README / note.md

- README: CSV importer section — bank-category resolution order + new
  category suggestion + bank-category mappings; route list adds
  `POST /api/tracker/categories`, `GET/POST /api/imports/aliases`,
  `DELETE /api/imports/aliases/{key}`.
- note.md: §12 index — §12.1 (this spec) and §12.2 (Imports hub,
  `specs/imports_hub_spec.md`), §12.3 deferred server watched folder.

## Open questions (defaults chosen — flag before implementation if you disagree)

1. **Close-match strictness:** normalized equality + token containment only
   (no edit distance, no synonym table). Default: yes — keeps the examples
   exactly as stated (`Merchandise` and `Payment/Credit` both become new;
   `Dining` maps to `Food & Dining`).
2. **New category type:** `is_income` follows the rows' sign (positive →
   income, negative → payment) because `commit_import` rejects
   sign/type mismatches. A label seen with both signs makes a
   name-uniqueness conflict — the other sign group keeps needing review
   (map or override). Default: sign-derived.
3. **Alias persistence:** explicit **Map to existing…** clicks persist
   (KVState `bank_category_aliases`, no migration); deterministic
   close-matches are recomputed every time and not stored. Default: yes.
4. **Row-level overrides do not create aliases** (an alias is only written
   by the explicit Map action). Default: yes.

**STATUS: approved (2026-12-20) — §12.1 SHIPPED: backend `e4c2aaa`, frontend `e79e0d1` (228 backend / 239 frontend tests; no migration; aliases live in `kv_state`). Implementation record: note.md §12.1a.**
