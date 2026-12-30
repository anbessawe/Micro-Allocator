"""§12.7 end-to-end prod walkthrough: clean slate + BOA eStmt_2026-01-06.pdf."""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

BASE = "http://localhost:8000"
PDF_CANDIDATES = [
    "/home/meeks/data/eStmt_2026-01-06.pdf",
    "/Users/meeks/Downloads/Financial Statements/BankOfAmerica Statement/eStmt_2026-01-06.pdf",
    "/home/meeks/Downloads/Financial Statements/BankOfAmerica Statement/eStmt_2026-01-06.pdf",
]
USERNAME = os.environ.get("MA_USER", "Michaelhaile83@gmail.com")
PASSWORD = os.environ.get("MA_PASSWORD", "h6aX6EPcGMZyDnk")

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


def pdf_b64():
    for candidate in PDF_CANDIDATES:
        if os.path.exists(candidate):
            with open(candidate, "rb") as handle:
                return base64.b64encode(handle.read()).decode()
    raise SystemExit("statement PDF not found")


def section(title):
    print(f"\n=== {title} ===")


status, body = call("/api/auth/login", "POST",
                    {"username": USERNAME, "password": PASSWORD})
assert status == 200, body
print("login:", body)

section("clean slate")
status, mort = call("/api/documents/mortgage-statements")
assert status == 200
for statement in mort:
    status, body = call(f"/api/documents/{statement['id']}", "DELETE")
    print(f"delete document {statement['id']}: {status}")

status, rec = call("/api/tracker/recurring")
assert status == 200
for entry in rec:
    status, body = call(f"/api/tracker/recurring/{entry['id']}", "DELETE")
    print(f"delete recurring {entry['id']}: {status}")

status, batches = call("/api/imports/batches")
assert status == 200
for batch in batches:
    status, body = call(f"/api/imports/batches/{batch['id']}/revert", "POST")
    print(f"revert batch {batch['id']} ({batch['filename']}): {status} {body}")

status, docs = call("/api/documents")
assert status == 200
for document in docs:
    status, body = call(f"/api/documents/{document['id']}", "DELETE")
    print(f"delete document {document['id']} ({document['filename']}): {status}")

status, accs = call("/api/accounts")
assert status == 200
for account in accs["accounts"]:
    status, body = call(f"/api/accounts/{account['id']}", "DELETE")
    print(f"delete account {account['id']} ({account['label']}): {status}")

section("preview eStmt_2026-01-06.pdf (real LLM extraction)")
raw = pdf_b64()
status, preview = call(
    "/api/documents/preview", "POST",
    {"filename": "eStmt_2026-01-06.pdf", "content_type": "application/pdf",
     "raw_base64": raw},
)
assert status == 200, preview
fields = preview["fields"]
print("kind:", preview["kind"], "| source:", preview["source"],
      "| pages:", preview["page_count"])
print("warnings:", preview["warnings"])
print("account:", fields.get("account"))
print("account_type:", fields.get("account_type"))
print("ending_balance:", fields.get("ending_balance"),
      fields.get("ending_balance_date"))
print("account_labels:", preview["account_labels"])
print("account_matches:", [m["id"] if m else None for m in preview["account_matches"]])
print("suggested_kinds:", preview["suggested_kinds"])
rows = fields.get("rows", [])
print(f"rows ({len(rows)}):")
for row in rows:
    print(f"  {row['date']}  {row['amount']:>10}  {row['description'][:70]!r}"
          f"  category={row.get('category')!r}  source={row.get('category_source')!r}")

section("create the account (the create form's pre-fill)")
label = preview["account_labels"][0]
suggested = preview["suggested_kinds"][0]
institution = label.split("3340")[0].strip(" :-#") or "Bank of America"
create_body = {
    "institution": institution,
    "kind": suggested or "checking",
    "account_number": "3340 2895 5110",
    "label": label,
    "display_name": "",
    "is_asset": True,
    "notes": "Created during the §12.7 walkthrough (BOA eStmt 2026-01-06).",
}
print("create payload:", create_body)
status, account = call("/api/accounts", "POST", create_body)
assert status == 201, account
print("created account:", account["id"], account["institution"], account["kind"],
      account["account_number"], account["label"])

section("commit the import")
status, commit = call(
    "/api/documents/commit", "POST",
    {"filename": "eStmt_2026-01-06.pdf", "content_type": "application/pdf",
     "raw_base64": raw, "kind": "bank_statement", "fields": fields,
     "account_ids": [account["id"]]},
)
assert status == 201, commit
print("commit:", json.dumps({k: commit[k] for k in
                             ("status", "imported", "skipped_duplicates",
                              "batch_id", "batch_ids")}, indent=1))
print("bound_accounts:", [
    (b["label"], b["account"]["id"], b["account"]["institution"], b["account"]["kind"])
    for b in commit["bound_accounts"]
])
print("commit warnings:", commit["warnings"])

section("categories after commit")
status, txns = call("/api/tracker/transactions")
assert status == 200
boa = [t for t in txns if t["account_id"] == account["id"]]
for t in boa:
    print(f"  {t['date'][:10]}  {t['amount']:>10}  {t['category']:<16}"
          f"  {t['description'][:60]!r}")

# TransactionUpdate is extra="forbid" — rebuild the body from the
# response's allowed fields only.
fixes = [("rent", "Rental Income"), ("DAMTE HAILE", "Gifts & Inheritance")]
for needle, category in fixes:
    for txn in boa:
        if needle.lower() in txn["description"].lower():
            body = {
                "date": txn["date"],
                "description": txn["description"],
                "amount": txn["amount"],
                "category": category,
                "subcategory": txn["subcategory"],
                "is_child_support": txn["is_child_support"],
                "source": txn["source"],
                "notes": txn["notes"],
                "account_id": txn["account_id"],
            }
            status, fixed = call(f"/api/tracker/transactions/{txn['id']}", "PUT", body)
            print(f"fix {txn['id']} ({needle!r}) -> {category}: {status} "
                  f"{fixed.get('category') if status == 200 else fixed}")

section("stored balance")
status, acc = call(f"/api/accounts/{account['id']}")
print("balance:", acc["balance"], "as_of:", acc["balance_as_of"])
status, cash = call("/api/accounts/cash")
print("cash total:", cash["total"],
      "| suggested_starting_cash:", cash["suggested_starting_cash"])

section("alerts feed (ack path)")
status, alerts = call("/api/alerts?horizon_days=90")
print("alerts:", len(alerts["alerts"]))
for alert in alerts["alerts"]:
    print(f"  [{alert['severity']}] {alert['key']}: {alert['message'][:80]}")

section("monthly report (January 2026)")
status, monthly = call("/api/tracker/reports/monthly?year=2026&month=1")
print("report_period:", monthly["report_period"])
print("total_income:", monthly["total_income"],
      "total_expenses:", monthly["total_expenses"])
print("net_income:", monthly["net_income"], "savings_rate:", monthly["savings_rate"])
print("health_score:", monthly["health_score"])
print("income_by_category:", {k: str(v) for k, v in monthly["income_by_category"].items()})
print("expenses_by_category:", {k: str(v) for k, v in monthly["expenses_by_category"].items()})

section("incomes report (Dec 6 2025 - Jan 6 2026)")
status, incomes = call("/api/incomes/report?start=2025-12-06&end=2026-01-06")
print("total_income:", incomes["total_income"])
print("income_by_category:", {k: str(v) for k, v in incomes["income_by_category"].items()})

section("payments report (Dec 6 2025 - Jan 6 2026)")
status, payments = call("/api/payments/report?start=2025-12-06&end=2026-01-06")
print("total_payments:", payments["total_payments"])
print("payments_by_category:", {k: str(v) for k, v in payments["payments_by_category"].items()})
print("child_support_paid:", payments["child_support_paid"],
      "mortgage_paid:", payments["mortgage_paid"])

section("overall report (Dec 6 2025 - Jan 6 2026)")
status, overall = call("/api/overall/report?start=2025-12-06&end=2026-01-06")
print("total_income:", overall["total_income"],
      "total_payments:", overall["total_payments"])
print("net_cash_flow:", overall["net_cash_flow"], "savings_rate:", overall["savings_rate"])
print("health_score:", overall["health_score"], "mode:", overall["mode"])

print("\nDONE")
