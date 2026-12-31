# Prod-Is-The-Judge Rules

## The Verification Loop (§12.7zzz21)

The test apparatus (pytest + vitest) died with the scorched-earth sweep. The
loop per slice is:

1. **Spec first** — the BA subagent writes `features/<slice>.feature`
   (Gherkin, checkable via HTTP request or deployed page only).
2. **Plan second** — the lead writes `features/<slice>.plan.md` (target
   files, contracts, key decisions, risks + the task checklist). Big slices
   (2+ files, a migration, a contract change) get the plan-checker
   (`.opencode/agents/planner.md`) to review it before the build.
3. **Build against the tasks** — the lead implements, ticking each task as
   it lands.
4. **Static gates** — `ruff check core ai api engines ops runner.py`,
   `npx tsc --noEmit`, `npm run build`.
5. **Scenario walk** — the slice's scenarios are walked against the running
   app (local uvicorn + curl for API; the deployed page for UI). Red → fix →
   green.
6. **Prod smoke** — deploy, then `curl https://money.cascadeplanner.com/api/auth/me`
   → 200.

## A Pin Re-Earns Its Place

A prod bug the scenarios should have caught earns ONE new scenario file for
the next slice — the only way a test re-enters the system. No permanent
suite; scenarios + plans retire into the slice's commit record after each
walk (the commit message IS the record — there is no note.md anymore).

## The Slice-Commit Ritual

One commit per slice: the code AND its record together — the commit message
carries the slice's record with the scenarios + the plan folded in (no
note.md, no CODEBASE.md; AGENTS.md is the operating manual and changes only
when a rule or the deploy changes). Ask before committing unless the slice
loop is pre-approved.