# Verification loop (§12.7zzz21 — the post-scorched-earth gate)

No pytest, no vitest: the scenario walk IS the test run.

## Static gates (always)

```sh
PY=/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python
$PY -m ruff check core ai api engines ops runner.py
cd frontend && npx tsc --noEmit && npm run build
```

## Scenario walk (per slice)

API scenarios — local uvicorn + curl (or the deployed prod URL):

```sh
$PY -m uvicorn api.main:app --port 8000 &
curl -s localhost:8000/api/health
# then the slice's scenarios as curl calls; each PASS/FAIL is recorded
```

UI scenarios — the deployed page (browser eyes, or the prod smoke curl).

## Prod smoke (every deploy)

```sh
ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "cd ~/micro-allocator && git pull && docker compose -f docker-compose.prod.yml up -d --build"'
curl -s -o /dev/null -w '%{http_code}' https://money.cascadeplanner.com/api/auth/me   # → 200
```

A prod bug the scenarios should have caught earns ONE new scenario file for
the next slice — the only way a pin re-enters the system.
