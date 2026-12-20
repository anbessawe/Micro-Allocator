# §8.2 Document extraction — backend spec (W-2 + mortgage + bank PDFs)

Slice 1 of the §8.2 track: `ai/extract.py`, `api/services/documents.py`,
`tax_documents` + `document_imports` tables, the `/api/documents` router,
and tests. (Frontend upload cards are a follow-up slice.)

## Repo rules that apply (from AGENTS.md + .opencode/rules)

- Money: `decimal.Decimal` quantized to cents (`ROUND_HALF_UP`) via
  `api.database.money()`; stored as TEXT/NUMERIC via `api.database.MoneyColumn`
  (which is `DecimalText(18, 2)`). NEVER `float` for money.
- AI air-gap: `ai/` must never be imported by `core/` (AST test already
  enforces); `api/services/` may import `ai` (deterministic side stays in
  services, LLM call in `ai/`).
- AI fail-safe contract: every Ollama/omlx call uses Pydantic
  `model_json_schema()`, `temperature=0.0`, and returns a fail-safe result
  (here: an error for review — never partial data) on timeout, connection
  error, malformed JSON or schema-validation failure.
- `python -m py_compile` must pass for every touched Python file.
- Tests: in-memory SQLite + `TestClient`, synthetic data only (no real
  bank/W-2 fixtures with PII).

## Files to create

### 1. `ai/extract.py`

Mirror `ai/gate.py` exactly in style: stdlib `urllib` only (no httpx),
`HOST_ENV_VAR = "LLM_HOST"`, `API_KEY_ENV_VAR = "LLM_API_KEY"`, `_post_chat`
POSTs `{host}/v1/chat/completions`, `_extract_content`, `_strip_fences`.

Public API:

```python
class ExtractResult(Generic[T]):   # module-level generic helper
    """Outcome of one LLM structured-extraction attempt."""
    value: T | None
    error: str | None
    @property
    def ok(self) -> bool: ...

def extract_structured(
    prompt: str,
    schema_model: type[BaseModel],
    *,
    context: str = "",
    model: str = "Qwen4-35B-A3B-Uncensored-oQ4e-mtp",
    timeout: float = 120.0,
) -> ExtractResult:
    ...
```

Implementation notes:

- Payload: `{"model": model, "messages": [{"role": "system", "content":
  prompt}, {"role": "user", "content": context}], "temperature": 0.0,
  "num_ctx": 8192, "format": schema_model.model_json_schema()}`.
- On success parse with `schema_model.model_validate_json(...)` (use the
  same fence-stripping gate.py uses). On any `Exception` (including
  `urllib.error.URLError`, `json.JSONDecodeError`, `ValidationError`)
  return `ExtractResult(None, f"Fail-safe: {type(exc).__name__} - {exc}")`.
- No partial data ever: either the full validated model or an error string.
- Reuse the same private helpers as gate.py (copy `_post_chat`,
  `_extract_content`, `_strip_fences` into extract.py — gate.py stays
  untouched; do not refactor gate.py in this slice).

### 2. `api/services/documents.py`

Deterministic side. Import `ai.extract` lazily **inside functions** (never at
module import time) so unit tests of the deterministic helpers never touch
the LLM. Everything re-validates LLM output as untrusted input.

Constants:

```python
DOCUMENT_KINDS = ("w2", "mortgage", "bank_statement")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024        # 10 MB
MAX_TEXT_CHARS = 400_000                    # ~pages cap guard
ALLOWED_PDF_CONTENT_TYPES = {"application/pdf"}
ALLOWED_TEXT_SUFFIXES = {".txt", ".text", ".md"}
```

#### 2a. File sniffing + text extraction (deterministic, no OCR yet)

```python
def sniff_pdf(page_texts: list[str]) -> str:
    """Guess the document kind from concatenated page text."""
    # Scan text (case-insensitive) for "FORM W-2" / "WAGE AND EARNINGS STATEMENT"
    # -> "w2"; for mortgage keywords ("escrow", "principal and interest",
    # "loan number"/"loan #", "lender") -> "mortgage"; else "bank_statement".
```

```python
def extract_pdf_text(raw: bytes) -> list[str]:
    """Return per-page text from a PDF; [] when pypdf is missing or fails."""
    # try: from pypdf import PdfReader; reader = PdfReader(io.BytesIO(raw));
    # [page.extract_text() or "" for page in reader.pages]
    # except Exception: return []
```

The endpoint contract (below) passes text either way:

```python
def prepare_document_text(
    *, filename: str, content_type: str, raw: bytes, provided_text: str | None
) -> tuple[list[str], str]:
    """
    Return (page_texts, source) where source is one of
    "pdf-text-layer", "pdf-no-text-layer", "upload-text".
    - If content_type == "application/pdf": run extract_pdf_text(raw).
      If all pages empty -> ([], "pdf-no-text-layer") (endpoint then errors).
    - Else if provided_text (non-empty after strip): ([provided_text], "upload-text").
    - Else: ValueError("Provide document text ...").
    Reject raw longer than MAX_UPLOAD_BYTES with ValueError.
    """
```

#### 2b. Pydantic extraction schemas (module level, exported for tests)

```python
class W2Fields(BaseModel):
    model_config = ConfigDict(extra="ignore")
    employer: str
    ein: str = ""
    tax_year: int
    box1_wages: Decimal | None = None
    box2_federal_withheld: Decimal | None = None
    box3_ss_wages: Decimal | None = None
    box4_ss_tax: Decimal | None = None
    box5_medicare_wages: Decimal | None = None
    box6_medicare_tax: Decimal | None = None
    box16_state_wages: Decimal | None = None
    box17_state_tax: Decimal | None = None
    state: str = ""
```

`Decimal` fields are **strings in** (`Decimal("...")` from JSON numbers is
fine — pydantic parses both; the fail-safe never uses float math because we
quantize via `money()` below). Validation re-quantizes with
`api.database.money()` in the service before storing.

```python
class MortgageFields(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lender: str
    loan_number: str = ""
    statement_date: str | None = None     # ISO date or null
    due_day: int | None = None            # 1..31
    total_payment: Decimal | None = None
    principal: Decimal | None = None
    interest: Decimal | None = None
    escrow: Decimal | None = None
    remaining_balance: Decimal | None = None
    interest_rate_percent: Decimal | None = None
```

```python
class BankStatementFields(BaseModel):
    model_config = ConfigDict(extra="ignore")
    account: str = ""
    rows: list[BankRow] = []              # date/description/amount strings
class BankRow(BaseModel):
    date: str
    description: str
    amount: str                            # signed; negative = debit
    running_balance: str | None = None
```

Prompt builders (deterministic, pure):

```python
def w2_prompt() -> str: ...       # "Extract the W-2 fields as JSON …
                                  #  Boxes may be null when absent."
def mortgage_prompt() -> str: ...
def bank_prompt() -> str: ...
```

#### 2c. Reconciliation checks (flag, never auto-accept)

```python
def w2_warnings(fields: W2Fields) -> list[str]:
    # - tax_year must be 1999..2100 and present.
    # - employer non-empty.
    # - if box3_ss_wages and box4_ss_tax present: ss tax ≈ 6.2% of ss wages
    #   (flag when |ss_tax - 0.062*ss_wages| > 1.00).
    # - if box5_medicare_wages and box6_medicare_tax present: medicare tax
    #   ≈ 1.45% of medicare wages (flag when |diff| > 1.00).
    # - flag when box1_wages present and box3+box5 both present and
    #   box1 > box3 + box5 (unusual but legal — informational warning).
    # - each warning is a human sentence, e.g. "Box 4 withheld tax looks
    #   inconsistent with Box 3 wages (expected about $X)."

def mortgage_warnings(fields: MortgageFields) -> list[str]:
    # - when total_payment, principal, interest, escrow all present:
    #   |principal + interest + escrow - total| > 0.01 -> warning
    #   "Principal + interest + escrow ($X) does not equal the total payment ($Y)."
    # - due_day present must be 1..31.
    # - remaining_balance negative -> warning.
    # - interest_rate_percent outside (0, 20] -> warning.

def bank_warnings(fields: BankStatementFields) -> list[str]:
    # - rows with unparseable dates/amounts -> one warning each naming the row.
    # - > MAX rows (say 2000) -> warning "truncated".
    # - sign sanity: all-positive amounts on a checking statement is fine
    #   (no warning); do not over-flag.
```

#### 2d. Main pipeline

```python
class DocumentPreviewError(ValueError): ...   # -> 400

def preview_document(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: str | None,
    kind: str | None,          # None = sniff
) -> DocumentPreview:
    """
    1. prepare_document_text(...) -> page_texts, source.
       Empty/no-text-layer PDF -> DocumentPreviewError with a clear message
       ("No text layer found; OCR support arrives later — export the PDF as
       text or paste the statement text.").
    2. joined = "\n\n".join(page_texts); if len > MAX_TEXT_CHARS -> error.
    3. kind = kind or sniff_pdf(joined).
    4. source_sha256 = hashlib.sha256(raw).hexdigest() when raw else
       hashlib.sha256(joined.encode()).hexdigest().
    5. duplicate: existing DocumentImport with same source_sha256 -> flag
       (duplicate of its filename), still return the preview.
    6. LLM: model = W2Fields/MortgageFields/BankStatementFields per kind;
       result = ai.extract.extract_structured(prompt, model, context=joined[:MAX]).
       - On result.error -> DocumentPreviewError(f"Extraction failed: {error}").
       - Validate/coerce every field deterministically:
         money via api.database.money(), dates via datetime.date.fromisoformat,
         clamp/flag per warnings above.
    7. Build and return DocumentPreview:
       {kind, filename, source, warnings, duplicate: bool, duplicate_of,
        fields: <the validated model dict with decimal STRINGS>,
        page_count: len(page_texts)}.
    NOTE: does NOT write the tax_documents row yet — commit does.
    """
```

`raw` is the full file bytes for PDFs (used for the sha256 fingerprint and
pypdf text extraction); for text uploads (`content_type` not
`application/pdf`) the caller passes `raw=b""` and `provided_text` holds the
document text (browser reads it with `file.text()`, exactly like the CSV
importer). `prepare_document_text` enforces `MAX_UPLOAD_BYTES` on `raw` and
`MAX_TEXT_CHARS` on `provided_text`. The router decodes
`payload.raw_base64` via `base64.b64decode(..., validate=True)` into `raw`
(before the preview/commit service calls) and maps `base64.binascii.Error`
to a 400.

```python
def commit_document(db: Session, payload: DocumentCommitRequest) -> DocumentCommitResult:
    """
    1. preview_document(db, filename=payload.filename,
       content_type=payload.content_type, raw=payload.raw,
       provided_text=payload.text, kind=payload.kind) -> DocumentPreview
       (re-validate; LLM is deterministic at temperature 0).
    2. kind == "w2": upsert TaxDocument keyed by (tax_year, issuer):
       update existing row's box columns/state/source_sha256 when present,
       else insert. Result status "committed", warnings passthrough.
    3. kind == "mortgage": insert MortgageStatement row (no upsert).
    4. kind == "bank_statement": build CSV text from preview.fields rows
       ("Date,Description,Amount\\n...") and feed it through the existing
       imports service path (preview_import + commit_import with account =
       fields.account) — deterministic, no duplicated logic; rows that fail
       validation become warnings, not crashes. Count imported /
       skipped_duplicates from the imports result.
    5. Always insert a DocumentImport audit row (filename, source_sha256,
       kind, status="committed", warnings joined by "\\n", created_at).
       Return {document_id?, imported, skipped_duplicates, status, warnings}.
    """
```

### 3. `api/routers/documents.py`

```python
router = APIRouter(prefix="/api/documents", tags=["documents"])

@router.post("/preview", response_model=DocumentPreview)   # 200
def preview(payload: DocumentPreviewRequest, db, _user=Depends(require_user))

@router.post("/commit", response_model=DocumentCommitResult, status_code=201)
def commit(payload: DocumentCommitRequest, db, _user=Depends(require_user))

@router.get("", response_model=list[DocumentImportResponse])
def list_documents(db, _user=Depends(require_user))

@router.delete("/{document_id}")
def delete_document(document_id: int, db, _user=Depends(require_user))
# 404 when missing; deletes the DocumentImport audit row (tax_documents /
# mortgage rows are kept — audit row only).
```

ValueErrors / DocumentPreviewError -> 400 with `str(exc)` (same pattern as
`api/routers/imports.py`).

### 4. Models (`api/models.py`) — append after `ForecastSnapshot`

```python
class TaxDocument(Base):
    """A W-2 (and later 1099) tax record for one tax year."""
    __tablename__ = "tax_documents"
    __table_args__ = (
        UniqueConstraint("tax_year", "issuer", name="uq_tax_documents_year_issuer"),
    )
    id, tax_year: int, issuer: str (String(120)), ein: str (String(20), default ""),
    state: str (String(40), default ""),
    box1_wages..box17_state_tax: 8 × MoneyColumn (nullable=True),
    form_type: str = "W-2" (String(16)), source_sha256: str (String(64)),
    created_at/updated_at (DateTime(timezone=True), _utcnow defaults)

class MortgageStatement(Base):
    """One mortgage statement extraction."""
    __tablename__ = "mortgage_statements"
    id, lender: str (String(120)), loan_number: str (String(60), default ""),
    statement_date: date (Date, nullable=True), due_day: int (nullable),
    total_payment/principal/interest/escrow/remaining_balance: MoneyColumn (nullable),
    interest_rate_percent: DecimalText(9, 4) (nullable),
    source_sha256: str, created_at

class DocumentImport(Base):
    """Audit/history row for every committed document upload."""
    __tablename__ = "document_imports"
    id, filename: str (String(200)), source_sha256: str (String(64), indexed),
    kind: str (String(24)), status: str (String(16), default "committed"),
    warnings: Text (default ""), created_at
```

Use the same `mapped_column` style as `NamedScenario`/`ForecastSnapshot`
(`_utcnow` defaults, `MoneyColumn` for money, `DecimalText(18, 2)` for rate
unless noted — follow the exact import list at the top of models.py).

### 5. Migration `alembic/versions/0006_document_extraction.py`

- `revision = "0006_document_extraction"`, `down_revision =
  "0005_calibration_snapshots"`.
- Create all three tables exactly matching the ORM (parity is asserted by
  `tests/test_migrations.py`): money columns use
  `api.database.DecimalText(precision=18, scale=2)`; `interest_rate_percent`
  on mortgage uses `api.database.DecimalText(precision=9, scale=4)`; dates
  use `sa.Date()`; timestamps `sa.DateTime(timezone=True), nullable=False`
  (no server_default needed — the ORM supplies `_utcnow`; parity test only
  compares types).
- Index on `document_imports.source_sha256`; unique constraint on
  `tax_documents (tax_year, issuer)`.
- Update `tests/test_migrations.py` head assertion to
  `"0006_document_extraction"` (currently `"0005_calibration_snapshots"`,
  line ~63).

### 6. Schemas (`api/schemas.py`) — append after the calibration schemas

```python
MAX_DOCUMENT_TEXT_CHARS = 400_000

class DocumentPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="text/plain", max_length=80)
    # Document text (the browser reads it with file.text()); required unless
    # a PDF text layer is supplied via raw. Kept in the request so preview
    # and commit are both pure-JSON like the CSV importer.
    text: Optional[str] = Field(default=None, max_length=MAX_DOCUMENT_TEXT_CHARS)
    kind: Optional[Literal["w2", "mortgage", "bank_statement"]] = None
    # Optional raw PDF bytes as a base64 string (PDF uploads only), so the
    # whole pipeline stays pure-JSON (no python-multipart in this slice).
    raw_base64: Optional[str] = Field(default=None, max_length=14_000_000)

class DocumentPreview(BaseModel):
    kind: Literal["w2", "mortgage", "bank_statement"]
    filename: str
    # "pdf-no-text-layer" is produced by prepare_document_text; the endpoint
    # turns it into a 400, so it never appears in a *successful* preview but
    # the schema Literal must still admit it.
    source: Literal["pdf-text-layer", "pdf-no-text-layer", "upload-text"]
    page_count: int
    duplicate: bool
    duplicate_of: Optional[str] = None
    warnings: List[str]
    fields: Dict[str, Any]     # decimal strings; shape per kind

class DocumentCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="text/plain", max_length=80)
    text: Optional[str] = Field(default=None, max_length=MAX_DOCUMENT_TEXT_CHARS)
    raw_base64: Optional[str] = Field(default=None, max_length=14_000_000)
    kind: Literal["w2", "mortgage", "bank_statement"]

class DocumentCommitResult(BaseModel):
    status: Literal["committed"]
    document_id: Optional[int] = None     # tax_documents / mortgage row id
    imported: int = 0                     # bank rows committed
    skipped_duplicates: int = 0
    warnings: List[str]

class DocumentImportResponse(BaseModel):
    id: int
    filename: str
    source_sha256: str
    kind: str
    status: str
    warnings: List[str]      # split stored warnings text on "\n" for response
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
```

(No multipart/upload endpoint in this slice — the browser sends text, same
as the CSV importer. `python-multipart` waits for the PDF-upload slice.)

### 7. Router registration

`api/main.py`: `from api.routers import documents` +
`app.include_router(documents.router)` after `imports.router`.

### 8. requirements.txt

Add `pypdf>=5.0` (text-layer extraction only; OCRmyPDF/pdfplumber come in
the OCR phase). Keep the list alphabetical-ish with the existing file.

### 9. Tests

**`tests/test_extract.py`** (new) — mirrors `tests/test_gate.py` style with
the `_FakeResponse` pattern:

- `extract_structured` returns ok + validated model on valid JSON
  (monkeypatch `extract.urllib.request.urlopen`).
- Returns error (not raise) when `LLM_HOST` unset.
- Returns error on malformed JSON / schema mismatch / urlopen raising
  `URLError`.
- Payload check: capture the request — `temperature == 0.0` and
  `"format"` present with `model_json_schema()` shape (assert on the
  serialized payload dict).

**`tests/test_api_documents.py`** (new) — copy the header/fixture pattern
from `tests/test_api_imports.py` (env vars, `client` fixture, `_login`):

- Unauthenticated `GET /api/documents` -> 401.
- `POST /api/documents/preview` with `content_type="text/plain"` +
  synthetic W-2 text; monkeypatch `ai.extract.extract_structured` (patch at
  `api.services.documents` import site or `ai.extract` module) to return
  `ExtractResult(W2Fields(...), None)` -> 200, `kind == "w2"`, fields
  decimal-quantized strings; warnings include the SS-tax inconsistency case
  when constructed that way.
- Preview with no text and `content_type="application/pdf"` and no pypdf
  content -> 400 with the "No text layer" message (pass `raw=b""`/text
  None).
- Commit W-2 twice (same year+issuer) -> upsert: second commit updates the
  row (assert one TaxDocument row, updated box values), and
  `GET /api/documents` lists the audit rows.
- Commit mortgage with consistent split -> 201 + MortgageStatement row;
  inconsistent split -> warning present, still commits.
- Commit bank statement with 2 synthetic rows -> `imported == 2`, then
  re-commit -> `skipped_duplicates == 2` (dedupe via the imports path).
- `GET /api/documents` -> list with warnings parsed; `DELETE
  /api/documents/{id}` -> 200 then 404 on repeat.
- Invalid kind via query/body -> 422 (Literal validation).
- Unknown `filename` handling: `DocumentPreviewRequest.filename` is required
  (min length 1 via `Field(min_length=1)`).

Keep everything synthetic: employer "ACME ROBOTICS INC", EIN
"12-3456789", lender "PIEDMONT MORTGAGE", etc.

### 10. Verification (run in this order, all green before finishing)

```sh
/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python -m pytest tests/ -q
```

(from `frontend/`: `npx tsc --noEmit && npx vitest run && npm run build` —
only needed if frontend files were touched; this slice should not touch
them.)

## Acceptance criteria

1. `pytest tests/ -q` fully green (existing 90 + new extract/documents
   tests).
2. Migration head assertion updated to `0006_document_extraction` and
   `test_baseline_migration_matches_orm_models` passes (schema parity).
3. `core/` still air-gapped (no new imports there); `api/services/documents.py`
   imports `ai.extract` lazily inside functions.
4. All money fields quantized to cents via `api.database.money()`; response
   `fields` carry decimal strings (never floats).
5. Fail-safe: LLM failure surfaces as a 400 with the fail-safe message,
   never partial data; preview/commit are idempotent-safe (W-2 upsert,
   bank dedupe).
6. No `float` for money anywhere; no `any`/bare-except silencing in new code
   (explicit `except Exception` with a message is fine in the fail-safe
   paths, matching gate.py).