"""End-to-end prod smoke test for the AI suggestion flow (§12.7yb).

Runs against the LIVE API (login -> suggest -> commit -> accept -> verify
the engine re-categorized -> idempotent re-accept -> full cleanup), so the
prod box never keeps smoke-test residue. Pure stdlib urllib — pipe it into
the WSL box and run it there:

    cat scripts/prod_smoke.py | ssh meeks@100.70.66.15 \\
      'wsl -d Ubuntu -- bash -lc "cat > /tmp/prod_smoke.py && python3 /tmp/prod_smoke.py"'

The ssh+wsl+heredoc pattern is deliberate: nested quotes over ssh die, and
scp lands on the host (not inside WSL), so stdin is the only reliable way
to move a script onto the box. Exit code 0 = every assertion passed.

Credentials come from the env (MA_USER / MA_PASSWORD) or the defaults
below; override with --user/--password for a rotated password.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = "http://localhost:8000"
DEFAULT_USER = os.environ.get("MA_USER", "Michaelhaile83@gmail.com")
DEFAULT_PASSWORD = os.environ.get("MA_PASSWORD", "h6aX6EPcGMZyDnk")

#: The unruled merchant the smoke CSV carries (no seeded rule claims it).
SMOKE_MERCHANT = "SOME UNRULLED MERCHANT LLC"
#: A category that already exists in every seeded prod ledger (so the
#: accept path's create_category stays false and the cleanup is trivial).
FALLBACK_CATEGORY = "Other Expenses"
#: The unruled-CSV shape: NO Category column (the chain's "bank" step would
#: claim a labelled row before the fallback — an unruled family only exists
#: for rows the label/rule/alias/transfer steps never claimed).
SMOKE_CSV = f"Date,Description,Amount\n2026-12-15,{SMOKE_MERCHANT},-9.99\n"


class SmokeError(RuntimeError):
    """One failed assertion — aborts the run with the context attached."""


def _request(
    base: str,
    path: str,
    body: dict | None = None,
    method: str = "POST",
    cookie: str | None = None,
) -> tuple[int, str, str | None]:
    """One JSON POST/DELETE/GET; returns (status, text, set-cookie)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    if cookie is not None:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            return (
                response.status,
                response.read().decode(),
                response.headers.get("Set-Cookie"),
            )
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), exc.headers.get("Set-Cookie")


def _login(base: str, user: str, password: str) -> str:
    """Authenticate and return the session cookie header value."""
    status, text, cookie = _request(
        base, "/api/auth/login", {"username": user, "password": password}
    )
    if status != 200:
        raise SmokeError(f"login failed ({status}): {text[:200]}")
    session = (cookie or "").split(";")[0]
    if not session:
        raise SmokeError("login returned no session cookie")
    return session


def _post(base: str, path: str, body: dict, cookie: str) -> dict:
    status, text, _ = _request(base, path, body, cookie=cookie)
    if status >= 400:
        raise SmokeError(f"POST {path} -> {status}: {text[:200]}")
    return json.loads(text)


def _get(base: str, path: str, cookie: str | None) -> dict | list:
    status, text, _ = _request(base, path, method="GET", cookie=cookie)
    if status >= 400:
        raise SmokeError(f"GET {path} -> {status}: {text[:200]}")
    return json.loads(text)


def _delete(base: str, path: str, cookie: str) -> int:
    status, text, _ = _request(base, path, method="DELETE", cookie=cookie)
    if status >= 400:
        raise SmokeError(f"DELETE {path} -> {status}: {text[:200]}")
    return status


def run(base: str, user: str, password: str) -> int:
    """The full smoke flow; returns 0 on success, raises SmokeError on fail."""
    cookie = _login(base, user, password)
    print(f"login: ok ({user})")

    # 1. Health + openapi: both new endpoints registered.
    status, text, _ = _request(base, "/api/health", method="GET")
    if status != 200:
        raise SmokeError(f"health check -> {status}: {text[:200]}")
    print(f"health: {text[:80]}")
    openapi = _get(base, "/api/openapi.json", cookie=None)
    paths = openapi.get("paths", {})
    for endpoint in (
        "/api/imports/rules/suggest",
        "/api/imports/rules/suggestions/accept",
    ):
        if endpoint not in paths:
            raise SmokeError(f"openapi missing {endpoint}")
    print("openapi: both endpoints registered")

    # 2. Suggest against the live gate: a real proposal (or a clean fail-safe).
    suggestion_body = _post(
        base,
        "/api/imports/rules/suggest",
        {"csv_text": SMOKE_CSV, "account": "smoke-checking"},
        cookie,
    )
    suggestions = suggestion_body.get("suggestions", [])
    error = suggestion_body.get("error", "")
    print(f"suggest: {len(suggestions)} suggestion(s), error={error[:80]!r}")
    if suggestions:
        proposal = suggestions[0]
        print(
            f"  proposal: {proposal['pattern']!r} -> {proposal['category']!r}"
            f" (create={proposal['create_category']})"
        )
    elif error == "":
        raise SmokeError("suggest returned neither proposals nor an error")

    # 3. Commit a catchall row, then accept the first proposal (or a
    #    hand-rolled one when the gate fail-safed) — the accept path must
    #    seed the rule and re-run the engine.
    pattern = (
        suggestions[0]["pattern"]
        if suggestions
        else "some unrulled merchant llc"
    )
    category = (
        suggestions[0]["category"] if suggestions else FALLBACK_CATEGORY
    )
    _post(
        base,
        "/api/imports/commit",
        {
            "filename": "smoke.csv",
            "account": "smoke-checking",
            "rows": [
                {
                    "line": 2,
                    "date": "2026-12-15",
                    "description": SMOKE_MERCHANT,
                    "amount": "-9.99",
                    "category": "Other Expenses",
                }
            ],
        },
        cookie,
    )
    print("commit: smoke catchall row committed")

    accept = _post(
        base,
        "/api/imports/rules/suggestions/accept",
        {
            "patterns": [pattern],
            "category": category,
            "create_category": suggestions and suggestions[0]["create_category"],
            "is_income": False,
        },
        cookie,
    )
    rule = accept.get("rule")
    rerun = accept.get("rerun_updated", 0)
    print(
        f"accept: category_created={accept.get('category_created')} "
        f"rule={(rule or {}).get('pattern')!r} rerun_updated={rerun}"
    )
    if rule is None:
        raise SmokeError("accept seeded no rule")
    if rerun != 1:
        raise SmokeError(f"accept re-ran {rerun} rows, expected 1")

    # 4. The engine re-categorized the catchall row.
    transactions = _get(base, "/api/tracker/transactions", cookie)
    categories = [row["category"] for row in transactions]
    if category not in categories:
        raise SmokeError(f"row not re-categorized to {category!r}: {categories}")
    print(f"verify: transaction now in {category!r}")

    # 5. Idempotent second accept: no new category, no new rule, nothing re-run.
    second = _post(
        base,
        "/api/imports/rules/suggestions/accept",
        {
            "patterns": [pattern],
            "category": category,
            "create_category": False,
            "is_income": False,
        },
        cookie,
    )
    if (
        second.get("category_created")
        or second.get("rule") is not None
        or second.get("rerun_updated", 0) != 0
    ):
        raise SmokeError(f"second accept was not idempotent: {second}")
    print("verify: second accept idempotent")

    # 6. Cleanup: delete the seeded rule, revert + purge the smoke batch so
    #    the prod box keeps its fresh-start state (0 batches / 0 tx).
    rules = _get(base, "/api/imports/rules", cookie)
    seeded = [row for row in rules if row["pattern"] == pattern]
    for row in seeded:
        _delete(base, f"/api/imports/rules/{row['id']}", cookie)
    print(f"cleanup: deleted {len(seeded)} seeded rule(s)")

    batches = _get(base, "/api/imports/batches", cookie)
    smoke_batches = [b for b in batches if b["filename"] == "smoke.csv"]
    for batch in smoke_batches:
        _post(base, f"/api/imports/batches/{batch['id']}/revert", {}, cookie)
    if smoke_batches:
        purge = _post(base, "/api/imports/batches/purge", {}, cookie)
        print(f"cleanup: reverted {len(smoke_batches)} batch(es), purged {purge}")
    else:
        print("cleanup: no smoke batch to revert")

    final = _get(base, "/api/imports/batches", cookie)
    if len(final) != 0:
        raise SmokeError(f"prod not clean after smoke: {len(final)} batches left")
    print("cleanup: prod restored (0 batches)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--user", default=os.environ.get("MA_USER", DEFAULT_USER))
    parser.add_argument(
        "--password", default=os.environ.get("MA_PASSWORD", DEFAULT_PASSWORD)
    )
    args = parser.parse_args()
    try:
        return run(args.base, args.user, args.password)
    except SmokeError as exc:
        print(f"SMOKE FAIL: {exc}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"SMOKE FAIL (network): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
