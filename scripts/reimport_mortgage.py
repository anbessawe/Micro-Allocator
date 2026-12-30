"""§12.7zxl: re-import the two committed NFCU mortgage statements.

The statements' payment-history children were extracted BEFORE the
"Past Payments Breakdown" / "Paid Last Month" map wording landed (§12.7zxl),
so they carry the wrong columns (or none). Re-committing the same files is a
fingerprint UPSERT — each statement row updates in place and its history
children are REPLACED, so no duplicates appear. Run against the prod web
container (localhost:8000) with the PDFs at the repo-relative paths.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

BASE = "http://localhost:8000"
USERNAME = os.environ.get("MA_USER", "Michaelhaile83@gmail.com")
PASSWORD = os.environ.get("MA_PASSWORD", "h6aX6EPcGMZyDnk")

PDF_PATHS = [
    "/tmp/2025-10-11_STMSSBM.pdf",
    "/tmp/2026-12-18_MORTSTMT.pdf",
    # §12.7zxn: the NewRez statement (47) — its YTD breakdown columns,
    # maturity date and Transaction Activity ledger fill in on re-commit.
    "/tmp/NewRezMortgage.pdf",
]

session = None


def call(path, method="GET", body=None):
    global session
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method=method,
    )
    if session:
        req.add_header("Cookie", session)
    try:
        with urllib.request.urlopen(req) as resp:
            cookie = resp.headers.get("Set-Cookie")
            if cookie:
                session = cookie.split(";")[0]
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def section(title):
    print(f"\n=== {title} ===")


status, body = call("/api/auth/login", "POST",
                    {"username": USERNAME, "password": PASSWORD})
assert status == 200, body
print("login:", body)

status, before = call("/api/documents/mortgage-statements")
assert status == 200, before
print("\nBEFORE:")
for statement in before:
    print(f"  statement {statement['id']}: {statement['lender']} "
          f"{statement['loan_number']} — {len(statement['payments'])} payments")

for pdf in PDF_PATHS:
    with open(pdf, "rb") as handle:
        raw = base64.b64encode(handle.read()).decode()
    filename = pdf.rsplit("/", 1)[-1]

    section(f"re-commit {filename}")
    status, preview = call(
        "/api/documents/preview", "POST",
        {"filename": filename, "content_type": "application/pdf",
         "raw_base64": raw, "kind": "mortgage"},
    )
    assert status == 200, preview
    fields = preview["fields"]
    history = fields.get("payment_history", [])
    print(f"  kind={preview['kind']} warnings={preview['warnings']}")
    print(f"  payment_history rows: {len(history)}")
    for row in history:
        print(f"    {row.get('payment_date')}: P&I={row.get('principal_and_interest')} "
              f"escrow={row.get('escrow')} total={row.get('total')} "
              f"ytd={row.get('ytd_interest')}")

    status, commit = call(
        "/api/documents/commit", "POST",
        {"filename": filename, "content_type": "application/pdf",
         "raw_base64": raw, "kind": "mortgage", "fields": fields},
    )
    assert status == 201, commit
    print(f"  commit: document_id={commit['document_id']} "
          f"audit_id={commit['audit_id']} warnings={commit['warnings']}")

status, after = call("/api/documents/mortgage-statements")
assert status == 200, after
print("\nAFTER:")
for statement in after:
    print(f"  statement {statement['id']}: {statement['lender']} "
          f"{statement['loan_number']} — {len(statement['payments'])} payments")
    for row in statement["payments"]:
        print(f"    {row.get('payment_date')}: P&I={row.get('principal_and_interest')} "
              f"escrow={row.get('escrow')} total={row.get('total')} "
              f"ytd={row.get('ytd_interest')}")

assert len(after) == len(before), f"statement count changed: {len(before)} -> {len(after)}"
print("\nOK — same statement count (the upsert replaced in place).")
