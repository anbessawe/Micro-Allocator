# Prod-Is-The-Judge Rules

## The Verification Loop (§12.7zzz21)

The test apparatus (pytest + vitest) died with the scorched-earth sweep. The
loop per slice is:

1. **Scenarios first** — the BA subagent writes `features/<slice>.feature`
   (Gherkin, checkable via HTTP request or deployed page only).
2. **Static gates** — `ruff check core ai api engines ops runner.py`,
   `npx tsc --noEmit`, `npm run build`.
3. **Scenario walk** — the slice's scenarios are walked against the running
   app (local uvicorn + curl for API; the deployed page for UI). Red → fix →
   green.
4. **Prod smoke** — deploy, then `curl https://money.cascadeplanner.com/api/auth/me`
   → 200.

## A Pin Re-Earns Its Place

A prod bug the scenarios should have caught earns ONE new scenario file for
the next slice — the only way a test re-enters the system. No permanent
suite; scenarios retire into note.md after each walk.

## The Slice-Commit Ritual

One commit per slice (code + note.md + CODEBASE.md together). note.md keeps
ONE short record per slice with the scenarios folded in; CODEBASE.md stays a
map (no baseline paragraphs — there are no baselines to track). Ask before
committing unless the slice loop is pre-approved.
