"""§12.7zg: the "clean the app" script — one command, fresh DB.

When the user asks for a clean app, run THIS script (no more figuring out
what residue each import left behind). Every section is idempotent, so it
is safe to run any time; a section's flag gates it.

    cat scripts/prod_reset.py | ssh meeks@100.70.66.15 \
      'wsl -d Ubuntu -- bash -lc "cat > /tmp/reset.py && python3 /tmp/reset.py [--keep-cash]"'

Sections (each prints what it removed):
  mortgage statements  DELETE /api/documents/mortgage-statements/{id}  (§12.7zg)
  recurring entries    DELETE /api/tracker/recurring/{id}
  import batches       revert each batch, then POST /batches/purge (ghosts)
  document audit rows  DELETE /api/documents/{id}
  accounts             DELETE /api/accounts/{id} (unbinds; transfers kept)

Kept by default: categories, merchant rules, aliases, transfers. Pass
--keep-cash to also keep the account rows (and their balances).

Exit 0 = every call succeeded. Pure stdlib urllib (session cookie auth).
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://localhost:8000"
USERNAME = "Michaelhaile83@gmail.com"
PASSWORD = "h6aX6EPcGMZyDnk"

session: str | None = None


def call(path: str, method: str = "GET", body=None):
    """One API call; carries the session cookie. Returns (status, parsed)."""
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
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    keep_cash = "--keep-cash" in sys.argv

    status, body = call(
        "/api/auth/login", "POST",
        {"username": USERNAME, "password": PASSWORD},
    )
    if status != 200:
        print(f"LOGIN FAILED ({status}): {body}")
        return 1
    print("login:", body.get("username"))

    # --- 1. mortgage statements (§12.7zg: the row delete, not the audit row)
    section("mortgage statements")
    status, statements = call("/api/documents/mortgage-statements")
    assert status == 200, statements
    for statement in statements:
        status, body = call(
            f"/api/documents/mortgage-statements/{statement['id']}", "DELETE"
        )
        print(
            f"  delete mortgage statement {statement['id']} "
            f"({statement['lender']} {statement['statement_date']}): {status}"
        )
        if status != 200:
            return 1

    # --- 2. recurring entries
    section("recurring entries")
    status, entries = call("/api/tracker/recurring")
    assert status == 200, entries
    for entry in entries:
        status, body = call(f"/api/tracker/recurring/{entry['id']}", "DELETE")
        print(f"  delete recurring {entry['id']} ({entry['description']}): {status}")
        if status != 200:
            return 1

    # --- 3. import batches: revert (deletes the transactions) then purge
    section("import batches")
    status, batches = call("/api/imports/batches")
    assert status == 200, batches
    for batch in batches:
        if batch["reverted_at"] is not None:
            print(f"  batch {batch['id']} already reverted — skip")
            continue
        status, body = call(f"/api/imports/batches/{batch['id']}/revert", "POST")
        print(
            f"  revert batch {batch['id']} ({batch['filename']}, "
            f"{batch['transaction_count']} txns): {status} {body}"
        )
        if status != 200:
            return 1
    status, body = call("/api/imports/batches/purge", "POST")
    print(f"  purge ghost batches: {status} {body}")

    # --- 4. document audit rows
    section("document audit rows")
    status, documents = call("/api/documents")
    assert status == 200, documents
    for document in documents:
        status, body = call(f"/api/documents/{document['id']}", "DELETE")
        print(f"  delete document {document['id']} ({document['filename']}): {status}")
        if status != 200:
            return 1

    # --- 5. accounts (optional)
    section("accounts" + (" (kept)" if keep_cash else ""))
    if not keep_cash:
        status, accounts = call("/api/accounts")
        assert status == 200, accounts
        for account in accounts["accounts"]:
            status, body = call(f"/api/accounts/{account['id']}", "DELETE")
            print(
                f"  delete account {account['id']} "
                f"({account['institution']} {account['label']}): {status}"
            )
            if status != 200:
                return 1

    # --- 6. final state
    section("final state")
    status, accounts = call("/api/accounts")
    print("  accounts:", len(accounts["accounts"]))
    status, txns = call("/api/tracker/transactions")
    print("  transactions:", len(txns))
    status, batches = call("/api/imports/batches")
    print("  batches:", len(batches))
    status, statements = call("/api/documents/mortgage-statements")
    print("  mortgage statements:", len(statements))
    status, rec = call("/api/tracker/recurring")
    print("  recurring entries:", len(rec))
    status, docs = call("/api/documents")
    print("  documents:", len(docs))
    status, rules = call("/api/imports/rules")
    print("  merchant rules (kept):", len(rules))
    status, cats = call("/api/tracker/categories")
    print("  categories (kept):", len(cats))

    print("\nCLEAN — done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())