# §8.5 step 4 + §8.4 guard — OCR for scanned PDFs + local-only LLM guard (spec)

Two related slices in one: (a) OCRmyPDF/Tesseract text extraction for scanned
PDFs with graceful degradation, (b) the local-only `LLM_HOST` privacy guard.

## Repo rules that apply

- Money: Decimal cents (`api.database.money`) — untouched by this slice
  except where OCR output feeds existing coercion.
- AI air-gap: OCR code lives in `api/services/` (deterministic side) and
  `ai/` (LLM side); `core/` never imports either.
- Fail-safe: OCR failure degrades (text-layer-only path), never crashes the
  endpoint; the LLM guard fails safe to "warn, don't block".
- `pyproject.toml` requires-python `>=3.12`; prod image is `python:3.12-slim`
  (Debian bookworm, Tesseract 5 in apt). The local ma-venv is Python 3.15 —
  ocrmypdf must not break its import (guard with try/except).

## (a) OCR — `api/services/documents.py`

### New helper

```python
def ocr_pdf_pages(raw: bytes) -> List[str]:
    """
    Run OCRmyPDF over a scanned PDF and return per-page text.

    - Lazy import ocrmypdf inside the function (module stays importable
      without the dep; local dev venv may lack it).
    - Write raw to a temporary file; run
      ocrmypdf.ocr(src, dst, skip_text=True, language="eng",
                   output_type="pdf", jobs=1) — --skip-text keeps existing
      text-layer pages untouched; only image-only pages get OCR'd.
    - Read the searchable PDF back with pypdf (extract_pdf_text) and return
      the page texts.
    - Any exception (missing binary, tesseract absent, parse failure) -> [].
    - Clean up temp files in a finally block.
    """
```

### Wire into `prepare_document_text`

Current PDF branch: `extract_pdf_text(raw)`; when all pages are empty it
returns `([], "pdf-no-text-layer")` and the endpoint 400s.

New behavior:

```python
if content_type in ALLOWED_PDF_CONTENT_TYPES or suffix == ".pdf":
    page_texts = extract_pdf_text(raw)
    if not any(page.strip() for page in page_texts):
        # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
        ocr_texts = ocr_pdf_pages(raw)
        if any(page.strip() for page in ocr_texts):
            return ocr_texts, "pdf-ocr"
        return [], "pdf-no-text-layer"
    return page_texts, "pdf-text-layer"
```

- `source` gains the value `"pdf-ocr"` — update the `DocumentPreview.source`
  Literal in `api/schemas.py` (add `"pdf-ocr"`; keep the other three).
- Update the no-text-layer error message: mention OCR was attempted
  ("No text layer found and OCR produced no text — export the PDF as text
  or paste the statement text.").

### Confidence flags (§8.3 step 4)

- `ocr_pdf_pages` returns `List[str]` only (no per-page confidence in this
  slice — ocrmypdf's TSV is a follow-up). Instead add a **warning** when a
  preview used OCR: in `_build_preview`, when `source == "pdf-ocr"`, append
  `"OCR'd from a scanned PDF — verify the extracted text against the
  original."` to the warnings list. Cheap, deterministic, satisfies the
  "flag for manual review" intent.

### Tests (`tests/test_api_documents.py`)

- Monkeypatch `documents_service.ocr_pdf_pages` to return `["scanned page
  text"]` → preview of a `.pdf` upload returns `source == "pdf-ocr"`,
  `page_count == 1`, and the OCR warning present.
- Monkeypatch `ocr_pdf_pages` to return `[]` → 400 with the updated
  no-text-layer message.
- `test_prepare_document_text` unit checks (if the file has a direct unit
  test section; otherwise cover via the API tests above): OCR failure
  (exception) degrades to `[]` — monkeypatch `ocrmypdf` import to raise
  ModuleNotFoundError inside `ocr_pdf_pages` by patching the lazy import
  (simplest: patch `documents_service.ocr_pdf_pages` to raise → but the
  function itself must swallow; test the swallow by monkeypatching
  `ai`… — keep it simple: one test that `ocr_pdf_pages(b"junk") == []`
  with no ocrmypdf installed in the venv, asserting graceful degradation).

## (b) Local-only LLM guard — §8.4

### `api/services/documents.py`

```python
LOCAL_HOST_MARKERS = ("localhost", "127.0.0.1", "0.0.0.0", "::1",
                      "host.docker.internal", ".internal", ".lan", "100.")

def llm_host_is_local() -> bool:
    """True when LLM_HOST points at a local/private endpoint (or is unset)."""
    host = os.getenv("LLM_HOST", "").strip()
    if not host:
        return True  # unconfigured: extraction fails safe anyway
    lowered = host.lower()
    return any(marker in lowered for marker in LOCAL_HOST_MARKERS)
```

- In `_extract_fields` (or `preview_document`), when the host is NOT local,
  append a warning: `"LLM_HOST is not local — document text was sent to a
  remote endpoint."` (warn, never block; the guard is informational per
  §8.4's "warn/block" default — we chose warn).
- Add `import os` at module top if missing.

### Tests

- `test_llm_host_guard_warns_for_remote_hosts` (monkeypatch env
  `LLM_HOST=http://cloud.example:11434`): preview carries the remote-host
  warning.
- `test_llm_host_guard_silent_for_local_hosts` (monkeypatch
  `LLM_HOST=http://host.docker.internal:11434`): no such warning.
- `test_llm_host_guard_silent_for_tailscale_hosts` (monkeypatch
  `LLM_HOST=http://100.92.57.68:11434` — the omlx server on m4-max): no
  such warning.

## (c) Dependencies

- `requirements.txt`: add `ocrmypdf>=16.0` (pip; drives the apt tesseract
  binary). Place alphabetically (after `httpx`, before `itsdangerous`).
- `Dockerfile`: extend the existing `apt-get install` line with
  `tesseract-ocr tesseract-ocr-eng ghostscript qpdf` (bookworm ships
  Tesseract 5; ghostscript is AGPL but called as an external binary).
- Local ma-venv: `pip install ocrmypdf` (it must not break on 3.15; if the
  install fails there, the lazy-import guard keeps tests green — verify).

## (d) Frontend

- `frontend/src/lib/documents.ts`: no changes needed unless the OCR source
  value must be displayed — the preview badge already shows
  `kindLabel(preview.kind) · filename`; add nothing.
- `DocumentUploadCard.tsx`: the OCR warning flows through the existing
  warnings Alert — no component change. (Only if the spec's `source` Literal
  needs a TS mirror: `DocumentPreview.source` type in `types.ts` gains
  `"pdf-ocr"`.)

## Verification

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && ma-venv pytest tests/ -q
```

All green (116 backend + 142 frontend baseline).

## Acceptance criteria

1. Scanned PDF (no text layer) → OCR attempt → `pdf-ocr` source + review
   warning; OCR failure degrades to the existing 400, never a 500.
2. `DocumentPreview.source` Literal + TS type include `"pdf-ocr"`.
3. Remote `LLM_HOST` adds an informational warning; local hosts stay silent.
4. `ocrmypdf` in requirements + Dockerfile apt deps; local venv install
   verified (or documented as degrade-safe).
5. Money/Decimal untouched; no `any`/TODO stubs; tests synthetic only.