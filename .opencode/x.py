import json
import urllib.request

base = "http://localhost:8000"


def probe(url: str):
    try:
        r = urllib.request.urlopen(url, timeout=20)
        return r.status, r.read().decode()[:200]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:200]


for route in [
    "/api/overall/scenario",
    "/api/overall/category-baselines",
    "/api/incomes/category-baselines",
]:
    code, body = probe(base + route)
    print(route, "->", code, body[:120])

# POST the scenario endpoint (should be 401/400 if the route exists).
req = urllib.request.Request(
    base + "/api/overall/scenario",
    data=json.dumps({"months": 2}).encode(),
    headers={"Content-Type": "application/json"},
)
try:
    r = urllib.request.urlopen(req, timeout=20)
    print("POST scenario ->", r.status)
except urllib.error.HTTPError as exc:
    print("POST scenario ->", exc.code, exc.read().decode()[:120])