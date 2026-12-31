"""§12.8 folder-import acceptance driver — replays the UI queue flow via HTTP.

ONE script, re-run after every fix until the whole folder imports clean.
Pure stdlib (urllib): it talks the exact same JSON contract the ImportsInbox
UI does — nothing else:

    scan/plan      = planScan() walk of the folder (hidden + unsupported
                     skipped, path-sorted, MAX_SCAN_FILES cap)
    document item  = POST /api/documents/preview  (filename, content_type,
                     raw_base64/text; kind omitted so the backend sniffs)
    bank commit    = POST /api/documents/commit   (fields rebuilt from the
                     preview exactly like commitFieldsFor: rows verbatim +
                     rows_status/ending_balance/ending_balance_date/
                     account_type; account_ids from the preview matches
                     like bankCommitAccountIds; non-bank kinds commit the
                     unedited fields; the mortgage schedule-seed POST when
                     the commit offers one)
    csv item       = POST /api/imports/preview    (csv_text + the account
                     label the UI would type: the filename stem, or the
                     shared label for the Capital One "(1)" duplicate)
    csv commit     = POST /api/imports/commit     (buildCommitRows: the
                     error-free non-duplicate rows with a resolved category)

Realistic user choices baked in (this IS the acceptance scenario):
  * the two Capital One CSV exports get the SAME account label so the
    cross-file dedupe can claim the overlap (the UI hint says to do this);
  * the CSV bind Select falls back to the preview's account_match (the
    UI pre-selects it), else the missing-account create form's POST
    /api/accounts with the parseAccountLabel pre-fill, kind defaulting
    to credit_card the way the UI does;
  * every bank-statement label binds to its preview match when one exists
    (defaultBankSelections) — otherwise the commit's silent auto-create
    binds it (the UI's "no draft saved" path);
  * the AI suggestion ask/accept runs once per previewed item (the card's
    button), accepting every proposal the gate returns;
  * the mortgage statement's schedule suggestion is seeded (the
    CommitConfirmation one-step action).

Run it INSIDE the WSL box against localhost:8000:

    cat scripts/folder_import_sim.py | ssh meeks@100.70.66.15 \
      'wsl -d Ubuntu -- bash -lc "cat > /tmp/fis.py"'
    ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc \
      "python3 /tmp/fis.py /mnt/c/Users/meeks/Downloads/Financial Statements"'

Exit 0 = every queued file previewed AND committed with zero errors.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "http://localhost:8000"
USERNAME = os.environ.get("MA_USER", "Michaelhaile83@gmail.com")
PASSWORD = os.environ.get("MA_PASSWORD", "h6aX6EPcGMZyDnk")
MAX_SCAN_FILES = 50
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CSV_CHARS = 2_000_000

session: str | None = None


def call(path: str, method: str = "GET", body=None, timeout: int = 420):
    """One API call with the session cookie; returns (status, parsed).

    The default covers the slowest real stage — a document preview runs the
    omlx extraction gate, which took 196s on a 442 KB Navy Federal statement
    during the §12.7zi acceptance run (2026-08-11_STMSSCM.pdf)."""
    global session
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method=method,
    )
    if session:
        req.add_header("Cookie", session)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            cookie = resp.headers.get("Set-Cookie")
            if cookie:
                session = cookie.split(";")[0]
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def detail_of(body) -> str:
    if isinstance(body, dict):
        return str(body.get("detail", body.get("raw", body)))
    return str(body)


# ---------------------------------------------------------------------------
# scan/plan (mirrors planScan)
# ---------------------------------------------------------------------------

def is_ignored(path: str) -> bool:
    segments = path.split("/")
    for segment in segments:
        if segment.startswith(".") or segment == "__MACOSX":
            return True
    name = segments[-1] if segments else ""
    return name.startswith("._") or name.lower() in {"thumbs.db", "desktop.ini"}


def classify(path: str):
    lower = path.lower()
    if lower.endswith(".pdf") or lower.endswith(".txt"):
        return "document"
    if lower.endswith(".csv"):
        return "csv"
    return None


def plan_scan(root: str):
    """Walk the folder like walkDroppedEntries + planScan: relative paths,
    sorted ascending, hidden/unsupported skipped, MAX_SCAN_FILES capped."""
    files = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            files.append((rel, full))
    entries, skipped = [], []
    for rel, full in files:
        if is_ignored(rel):
            skipped.append((rel, "hidden"))
            continue
        pipeline = classify(rel)
        if pipeline is None:
            skipped.append((rel, "unsupported"))
            continue
        entries.append((rel, full, pipeline))
    entries.sort(key=lambda item: item[0])
    truncated = max(0, len(entries) - MAX_SCAN_FILES)
    return entries[:MAX_SCAN_FILES], skipped, truncated


def read_payload(full: str):
    """Mirrors readPayload: PDFs go as base64, text/CSV as text."""
    name = os.path.basename(full)
    if name.lower().endswith(".pdf"):
        size = os.path.getsize(full)
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(f"PDF too large: {size} bytes")
        with open(full, "rb") as handle:
            return {
                "filename": name,
                "content_type": "application/pdf",
                "raw_base64": base64.b64encode(handle.read()).decode(),
            }
    with open(full, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    cap = MAX_CSV_CHARS if name.lower().endswith(".csv") else 400_000
    if len(text) > cap:
        raise ValueError(f"{name} too large: {len(text)} chars")
    return {
        "filename": name,
        "content_type": "text/csv" if name.lower().endswith(".csv") else "text/plain",
        "text": text,
    }


# ---------------------------------------------------------------------------
# the realistic user choices
# ---------------------------------------------------------------------------

#: CSV account labels. The UI pre-fills the filename stem, but the hint
#: copy says "use the same label for every export of the same account" —
#: the user follows it and gives BOTH exports of the Capital One card ONE
#: label (the cross-file dedupe then claims the overlap).
CSV_SHARED_LABEL = "Capital One Credit Card 1234"


def csv_account_label(rel: str) -> str:
    name = rel.split("/")[-1]
    stem = name.rsplit(".", 1)[0]
    if "transaction_download" in stem:
        # Both downloads of the Capital One card export — one label (the
        # hint), so the second file's overlapping rows dedupe cleanly.
        return CSV_SHARED_LABEL
    return stem


def sign_compatible(category: dict, is_income: bool) -> bool:
    return bool(
        category.get("is_transfer") or category.get("sign_agnostic")
        or category.get("is_income") == is_income
    )


def first_compatible(categories, is_income: bool):
    hits = [c for c in categories if sign_compatible(c, is_income)]
    hits.sort(key=lambda c: c["name"])
    return hits[0]["name"] if hits else "Uncategorized"


# ---------------------------------------------------------------------------
# document items
# ---------------------------------------------------------------------------

def preview_document(payload: dict):
    body = {
        "filename": payload["filename"],
        "content_type": payload["content_type"],
    }
    if payload.get("text") is not None:
        body["text"] = payload["text"]
    if payload.get("raw_base64") is not None:
        body["raw_base64"] = payload["raw_base64"]
    return call("/api/documents/preview", "POST", body)


def commit_fields_for(kind: str, preview_fields: dict, account: str | None):
    """commitFieldsFor for the UNEDITED path: every editable key keeps the
    preview's value ("" -> null), the bank statement additionally carries
    rows/rows_status/ending_balance/ending_balance_date/account_type."""
    out = {}
    if kind == "bank_statement":
        if account is not None:
            out["account"] = account
        else:
            out["account"] = preview_fields.get("account")
        for key in ("rows_status", "ending_balance", "ending_balance_date", "account_type"):
            if preview_fields.get(key) is not None:
                out[key] = preview_fields[key]
        out["rows"] = preview_fields.get("rows", [])
        return out
    # non-bank kinds: the editable keys, trimmed strings or null
    keys = {
        "w2": ["employer", "ein", "tax_year", "state", "box1_wages",
               "box2_federal_withheld", "box3_ss_wages", "box4_ss_tax",
               "box5_medicare_wages", "box6_medicare_tax",
               "box16_state_wages", "box17_state_tax"],
        "tax_1099": ["form", "payer", "tin", "tax_year", "interest_income",
                     "federal_withheld", "ordinary_dividends",
                     "qualified_dividends"],
        "mortgage": ["lender", "loan_number", "statement_date", "due_day",
                     "total_payment", "principal", "interest", "escrow",
                     "remaining_balance", "interest_rate_percent"],
    }[kind]
    for key in keys:
        value = preview_fields.get(key)
        if value is None or (isinstance(value, str) and value.strip() == ""):
            out[key] = None
        elif isinstance(value, (int, float)):
            out[key] = value
        else:
            out[key] = str(value).strip()
    return out


def bank_commit_account_ids(labels, matches, selections):
    """bankCommitAccountIds: the selection when present, else the match."""
    ids = []
    for index, label in enumerate(labels):
        if label in selections:
            chosen = selections[label]
            if chosen is not None:
                ids.append(chosen)
            continue
        match = matches[index] if index < len(matches) else None
        if match is not None:
            ids.append(match["id"])
    return ids


def run_ai_suggestions(rows, account, categories_seen, errors, tag):
    """The Ask-the-AI button (statements variant): one suggest + accept-all."""
    status, result = call(
        "/api/imports/rules/suggest", "POST",
        {"rows": rows, "account": account},
    )
    if status != 200:
        errors.append(f"{tag}: suggest failed {status}: {detail_of(result)}")
        return
    for suggestion in result.get("suggestions", []):
        status, accepted = call(
            "/api/imports/rules/suggestions/accept", "POST",
            {
                "patterns": [suggestion["pattern"]],
                "category": suggestion["category"],
                "create_category": suggestion["create_category"],
                "is_income": suggestion["is_income"],
            },
        )
        if status != 201:
            errors.append(f"{tag}: accept failed {status}: {detail_of(accepted)}")
        elif accepted.get("category_created"):
            categories_seen.add(accepted["category"])


def process_document(rel: str, full: str, state, errors):
    payload = read_payload(full)
    status, preview = preview_document(payload)
    if status != 200:
        errors.append(f"{rel}: preview failed {status}: {detail_of(preview)}")
        return
    kind = preview["kind"]
    tag = f"{rel} [{kind}]"

    # The bank-row statement rows (bankRows shape) for the AI ask.
    rows_payload = []
    if kind == "bank_statement":
        for row in preview["fields"].get("rows", []):
            if isinstance(row, dict):
                rows_payload.append({
                    "date": row.get("date") or "",
                    "description": row.get("description") or "",
                    "amount": row.get("amount") or "",
                    "category": "",
                })
        if rows_payload:
            account = preview["fields"].get("account") or ""
            run_ai_suggestions(
                rows_payload, account, state["categories"], errors, tag,
            )

    labels = preview.get("account_labels", [])
    matches = preview.get("account_matches", [])
    selections = {}
    for index, label in enumerate(labels):
        match = matches[index] if index < len(matches) else None
        selections[label] = match["id"] if match is not None else None

    fields = commit_fields_for(
        kind, preview["fields"],
        preview["fields"].get("account") if kind == "bank_statement" else None,
    )
    body = {
        "filename": payload["filename"],
        "content_type": payload["content_type"],
        "kind": kind,
        "fields": fields,
    }
    if payload.get("text") is not None:
        body["text"] = payload["text"]
    if payload.get("raw_base64") is not None:
        body["raw_base64"] = payload["raw_base64"]
    if kind == "bank_statement":
        ids = bank_commit_account_ids(labels, matches, selections)
        if ids:
            body["account_ids"] = ids

    status, result = call("/api/documents/commit", "POST", body)
    if status != 201:
        errors.append(f"{tag}: commit failed {status}: {detail_of(result)}")
        return
    counts = (
        f"imported={result.get('imported', 0)} "
        f"dupes={result.get('skipped_duplicates', 0)} "
        f"batches={result.get('batch_ids', [])}"
    )
    print(f"  COMMIT {rel}: {kind} — {counts}")

    # The CommitConfirmation's one-step schedule seed (mortgage only).
    suggestion = result.get("schedule_suggestion")
    if suggestion is not None:
        status, seeded = call("/api/tracker/recurring", "POST", {
            "kind": suggestion["kind"],
            "description": suggestion["description"].strip(),
            "category": suggestion["category"].strip(),
            "amount": suggestion["amount"].strip(),
            "start_date": suggestion["start_date"].strip(),
            "duration_months": suggestion["duration_months"],
            "cadence": suggestion["cadence"].strip(),
            "notes": suggestion["notes"].strip(),
        })
        if status not in (200, 201):
            errors.append(f"{tag}: schedule seed failed {status}: {detail_of(seeded)}")


# ---------------------------------------------------------------------------
# csv items
# ---------------------------------------------------------------------------

def process_csv(rel: str, full: str, state, errors):
    payload = read_payload(full)
    label = csv_account_label(rel)
    status, preview = call("/api/imports/preview", "POST", {
        "csv_text": payload["text"],
        "account": label,
    })
    if status != 200:
        errors.append(f"{rel}: preview failed {status}: {detail_of(preview)}")
        return
    tag = f"{rel} [csv]"

    # Row-level fixes the user makes in the mapping panel.
    rows = preview["rows"]
    for row in rows:
        if row["category_source"] == "new" and row.get("category"):
            # New bank category: create it (the panel's Create action),
            # then the re-preview resolves it at the bank step.
            name = row["category"]
            is_income = not row["amount"].strip().startswith("-")
            status, created = call("/api/tracker/categories", "POST", {
                "name": name, "description": "", "is_income": is_income,
            })
            if status not in (200, 201):
                errors.append(f"{tag}: create category {name!r}: {detail_of(created)}")
            else:
                state["categories"].append(created)
                state["categories"].sort(key=lambda c: c["name"])

    # The AI suggestion ask (the panel's button) — CSV variant.
    run_csv_suggestions(payload["text"], label, state, errors, tag)

    # Re-preview after the category/rule changes so every row resolves.
    status, preview = call("/api/imports/preview", "POST", {
        "csv_text": payload["text"],
        "account": label,
    })
    if status != 200:
        errors.append(f"{tag}: re-preview failed {status}: {detail_of(preview)}")
        return

    categories = state["categories"]
    overrides: dict = {}
    for row in preview["rows"]:
        if row["errors"] or row["duplicate"]:
            continue
        if row["category_source"] == "new":
            # Still unproposed (or uncreatable): pick the first
            # sign-compatible existing category (the row Select).
            overrides[row["line"]] = first_compatible(
                categories, not row["amount"].strip().startswith("-"),
            )

    commit_rows = []
    for row in preview["rows"]:
        if row["errors"] or row["duplicate"]:
            continue
        category = overrides.get(row["line"], row.get("category"))
        if not category:
            continue
        commit_rows.append({
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": category,
        })
    if not commit_rows:
        errors.append(f"{tag}: no committable rows ({preview['total_rows']} total)")
        return

    # The bind Select: the preview's account_match pre-selects; else the
    # missing-account create form runs (parseAccountLabel pre-fill).
    account_id = None
    match = preview.get("account_match")
    if match is not None:
        account_id = match["id"]
    else:
        account_id = state.get("csv_account_id_by_label", {}).get(label)
        if account_id is None:
            kind = "credit_card"
            status, account = call("/api/accounts", "POST", {
                "institution": label,
                "kind": kind,
                "account_number": "",
                "label": label,
                "display_name": "",
                "is_asset": kind != "credit_card",
            })
            if status not in (200, 201):
                errors.append(f"{tag}: create account: {detail_of(account)}")
            else:
                account_id = account["id"]
                state.setdefault("csv_account_id_by_label", {})[label] = account_id

    status, result = call("/api/imports/commit", "POST", {
        "account": label,
        "account_id": account_id,
        "filename": payload["filename"],
        "rows": commit_rows,
    })
    if status != 201:
        errors.append(f"{tag}: commit failed {status}: {detail_of(result)}")
        return
    print(
        f"  COMMIT {rel}: csv — imported={result.get('imported', 0)} "
        f"dupes={result.get('skipped_duplicates', 0)} "
        f"transfers={result.get('transfers_created', 0)} "
        f"batch={result.get('batch_id')}"
    )


def run_csv_suggestions(csv_text: str, account: str, state, errors, tag):
    status, result = call("/api/imports/rules/suggest", "POST", {
        "csv_text": csv_text, "account": account,
    })
    if status != 200:
        errors.append(f"{tag}: suggest failed {status}: {detail_of(result)}")
        return
    for suggestion in result.get("suggestions", []):
        status, accepted = call(
            "/api/imports/rules/suggestions/accept", "POST",
            {
                "patterns": [suggestion["pattern"]],
                "category": suggestion["category"],
                "create_category": suggestion["create_category"],
                "is_income": suggestion["is_income"],
            },
        )
        if status != 201:
            errors.append(f"{tag}: accept failed {status}: {detail_of(accepted)}")
        elif accepted.get("category_created"):
            status, cats = call("/api/tracker/categories")
            if status == 200:
                state["categories"] = cats
                state["categories"].sort(key=lambda c: c["name"])


# ---------------------------------------------------------------------------

def main() -> int:
    if len(sys.argv) < 2:
        print("usage: folder_import_sim.py <folder-root>")
        return 2
    root = sys.argv[1]

    status, body = call("/api/auth/login", "POST",
                        {"username": USERNAME, "password": PASSWORD})
    if status != 200:
        print(f"LOGIN FAILED ({status}): {body}")
        return 1

    status, categories = call("/api/tracker/categories")
    assert status == 200, categories
    state = {"categories": categories}

    entries, skipped, truncated = plan_scan(root)
    print(f"SCAN: {len(entries)} queued, {len(skipped)} skipped"
          + (f", {truncated} truncated" if truncated else ""))
    for rel, reason in skipped:
        print(f"  skip ({reason}): {rel}")

    errors: list = []
    for rel, full, pipeline in entries:
        print(f"PROCESS {rel} ({pipeline})")
        # One retry: the omlx LLM gate can time out a single call
        # (transient) — a retry of the whole file mirrors the user
        # clicking the card's button again.
        attempt_errors: list = []
        for _attempt in (1, 2):
            try:
                if pipeline == "document":
                    process_document(rel, full, state, attempt_errors)
                else:
                    process_csv(rel, full, state, attempt_errors)
            except Exception as exc:  # driver resilience: report, keep going
                attempt_errors.append(f"{rel}: driver error: {exc}")
            if not attempt_errors:
                break
        errors.extend(attempt_errors)

    print(f"\n=== {len(errors)} error(s) ===")
    for error in errors:
        print(f"  {error}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
