# §12.7zxg — the review-UX slice: stripped text + possible match + human confirmation

**Status:** spec (not yet built). Follow-up to §12.7zxf (the shape-reconciler layer).
**One-line:** show the user the *data* (not the boilerplate) during preview, surface the
account match as a confirm/correct affordance, and promote the editable-fields path from
fallback to primary — so a wrong field is one keystroke to fix, never a failed preview.

---

## 1. Why (the user's ask, 2026-12-26)

> "what if we show the user the text extraction first stripped of unnecessary documents and
> just data and a possible match during preview and ask the user to update or fill as part
> of the process?"

Three moves, each half-built:

1. **Stripped text first** — page 1 of every NFCU PDF is ~60% boilerplate (deposit-voucher
   instructions, "Say Yes to Paperless", NCUA insurance, the mailing block, the barcode
   string). A deterministic "data-only" stripper keeps the statement-period/amount/account
   lines and drops the marketing chrome. Helps twice: the preview becomes readable AND the
   LLM gets less noise → fewer shape escapes.
2. **Possible match during preview** — already computed (`account_match` /
   `_match_preview_account`, §12.7ze). Just not surfaced as a *confirm/correct* affordance.
3. **User updates/fills as part of the process** — the backend already exists
   (`_validate_edited_fields`, §11.5a). Today it's a fallback; promote it to the primary path
   — fields become editable at preview, not just at commit.

## 2. What already exists (the backend is ready)

- `DocumentPreview.fields` — the validated per-kind extraction (money as decimal strings).
- `DocumentPreview.account_labels` / `account_matches` / `suggested_kinds` — the S1 binding
  data (bank statements), aligned 1:1.
- `DocumentPreview.warnings` — now carries the reconciler's "Shape repair: …" lines (§12.7zxf).
- `_validate_edited_fields(kind, payload)` — validates a full edited fields object on commit
  (HTTP 422 on a bad value), runs the same coerce/warn chain as the LLM path.
- `editableKeysFor(kind)` / `EDITABLE_FIELD_LABELS` / `commitFieldsFor(...)` — the frontend
  edit-form machinery (documents.ts:467-593). **The edit form already renders for every
  non-bank kind** (DocumentImportItem.tsx:1146-1197) and for bank's `account` field
  (DocumentImportItem.tsx:871-896).

**So the "editable fields at preview" is ~80% built** — the gap is *surfacing* it as the
primary confirmation step and adding the stripped-text + match-confirm affordances.

## 3. The three deliverables

### 3.1 The text stripper (backend, deterministic)

A pure function `strip_boilerplate(page_texts: List[str]) -> List[str]` (or a per-page
transform) applied in `prepare_document_text` AFTER text extraction, BEFORE the LLM sees it.
Rules (all deterministic, no LLM):

- Drop the deposit-voucher / mail-instruction block (NFCU page 1: "MARK X TO CHANGE
  ADDRESS/ORDER ITEMS ON REVERSE", "DO NOT SEND CASH THROUGH THE MAIL", "DEPOSIT VOUCHER",
  "ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED").
- Drop the marketing/paperless block ("Say Yes to Paperless Statements", "It's an easy way
  to reduce the risk of identity theft", "Insured by NCUA", "Message and data rates may
  apply").
- Drop the barcode/address-string lines (`#BWNLLSV`, `#000000Q1Y2XTQ9A2#…`, the long
  `43001618902294  0.00  10/11/2026` payment-coupon row).
- Keep everything with a digit-run + a money/date/keyword signal (the statement period, the
  amounts, the account lines, the transaction rows).

**Design decision:** the stripper is *additive to the context*, not a replacement — the
preview still shows the raw text (the user may want to see what was extracted from), but the
LLM's `context` gets the stripped version. This keeps the preview honest and the extraction
clean. (Alternative considered: strip for both — rejected, the user asked to *see* the text.)

**Pin:** one test per boilerplate pattern (the NFCU voucher block, the paperless block, the
barcode line) + one golden test that the combined-NFCU statement's stripped text still
carries the account lines + the transaction rows.

### 3.2 The match-confirm affordance (frontend)

`account_matches[index]` is already an `Optional[AccountResponse]`. Today it renders as a
read-only "matched to X" hint. Promote it to a **confirm/correct** control:

- When `account_matches[index]` is non-null: show "Matched to **{account.name}**" with a
  *Confirm* (default) + a *Change…* (opens the account picker) — the user confirms the
  deterministic match or overrides it.
- When null: show "No matching account — *Create* or *Choose*" (the existing create/choose
  path, pre-filled from `suggested_kinds[index]`).

This is the "possible match during preview" the user asked for. It's a frontend change on
data that already ships.

### 3.3 Editable fields as the primary confirmation (frontend + a little backend)

The edit form already exists for every kind. The promotion:

- **Scalar kinds (W-2 / 1099 / mortgage):** the edit form IS the review surface. Add a
  "Confirm & import" primary action next to the existing per-field inputs, and a "these
  values came from the document" read-only echo of the *stripped* source lines so the user
  can verify against the original. The reconciler's "Shape repair" warnings already ride
  here (§12.7zxf) — keep them visible as the "what was auto-fixed" trail.
- **Bank statements:** the rows grid + the `account` field edit + the match-confirm (§3.2)
  are the review surface. The rows are NOT hand-editable at preview (16 rows), so the
  review is *confirm the account binding + spot-check the rows*, not re-type them.

**Backend touch (small):** `_validate_edited_fields` already validates the full payload. The
one addition: when the commit carries an edited `fields` object, the preview's
`account_matches` must be re-resolved against the *edited* account label (today the match is
computed at preview time from the LLM's label; an edited label could match a different
account). This is a one-line re-resolution in the commit path.

## 4. What this does NOT do (scope guards)

- **No new LLM call.** The stripper + the match-confirm + the edit promotion are all
  deterministic / frontend. The extraction stays one LLM call (the reconciler's retry is the
  only second call, and only on failure).
- **No hand-editing of bank rows at preview.** The rows grid stays read-only except for the
  existing per-row category/source/leg/account overrides (§12.7zv-zr). Re-typing 16 rows is
  not the review; confirming the binding is.
- **No change to the reconciler.** §12.7zxf owns the shape; this slice owns the presentation
  + the human confirmation. They compose: reconciler maximizes pre-fill, review guarantees
  nothing is lost.

## 5. The layered contract (where this slice sits)

```
 1. TEXT PREP        prepare_document_text + STRIPPER   ← §12.7zxg (new)
 2. SHAPE RECONCILER _reconcile_shape                  ← §12.7zxf (done)
 3. LLM EXTRACT      extract_structured                ← done
 4. COERCION         _coerce_* + warnings              ← done
 5. USER REVIEW      edit form + match-confirm + strip ← §12.7zxg (this slice)
```

The rule holds: a contract lives in exactly one layer. The stripper owns *what text the LLM
sees*; the review owns *what the human confirms*. Neither repeats the reconciler's shape job.

## 6. Effort + risk

- **3.1 stripper:** backend, ~1 pure function + 3-4 pins. Low risk (additive to context).
- **3.2 match-confirm:** frontend, ~1 component change on existing data. Low risk.
- **3.3 edit-promotion:** frontend, mostly surfacing + 1 backend re-resolution line.
  Medium risk (the review flow's feel changes; needs its own pins + the loading/empty/error
  states per the fullstack-guardian rule).

**Recommended order:** 3.1 + 3.2 together (both are low-risk, data already ships), then 3.3
as the final slice (the UX-feel change, frontend-heavy).

## 7. Verification plan

- Backend: `pytest tests/ -q` (the stripper pins + the existing 628).
- Frontend: `tsc --noEmit && vitest run && npm run build` (the match-confirm + edit-promotion
  pins + the existing 685).
- Live: the 6-file `Type Of Files` corpus through the preview — every file's stripped text
  carries its data lines, every bank file's match-confirm shows the right account, every
  scalar file's edit form pre-fills the extracted values.

## 8. Open questions (for the user before building)

1. **Stripper scope:** strip for the LLM context only (preview shows raw), or strip for both?
   *Recommendation:* LLM context only — the preview stays honest, the extraction gets clean.
2. **Match-confirm default:** auto-confirm the deterministic match (user just clicks
   "Confirm & import"), or require an explicit confirm per group?
   *Recommendation:* auto-confirm the match, explicit confirm only when the user overrides.
3. **Edit-promotion:** promote the edit form to the primary action for ALL kinds, or keep
   bank's rows-grid-first and only promote the scalar kinds?
   *Recommendation:* promote scalar kinds (W-2/1099/mortgage) to edit-first; bank stays
   rows-grid-first with the account edit + match-confirm as the confirmation step.