---
name: SDD
description: Spec-driven build workflow — the BA writes Gherkin acceptance
  scenarios (the SPEC), the lead writes the HOW (a plan + task checklist
  in a sibling .plan.md), the slice is built against the tasks, and the
  scenarios are walked against the running app as the verification gate.
  Use for every feature, bugfix, or refactor slice.
---

## What SDD means here

Three artifacts per slice, all in `features/`:

1. **The spec** — `features/<slice>.feature`: the WHAT (Gherkin scenarios,
   business language, checkable against THIS app only). The BA writes it.
2. **The plan** — `features/<slice>.plan.md`: the HOW (target files,
   contracts, key decisions, risks). The lead writes it; the plan-checker
   reviews it on big slices (see below).
3. **The tasks** — the ordered checklist inside the plan file, ticked as
   the lead builds.

The plan + the spec retire together into the slice's commit record after
the walk (the commit message IS the record).

## Workflow per slice

1. **Spec first.** The BA subagent (`.opencode/agents/ba.md`) writes
   3–8 Gherkin scenarios to `features/<slice>.feature` — business language,
   checkable against THIS app only (an HTTP request the API answers, or a
   deployed-page observation). The BA asks the user 2–4 clarifying
   questions (each with a recommended default) BEFORE writing when the data
   shape or the actor's intent is genuinely ambiguous.
2. **Review the spec.** Show the user the scenarios — one numbered
   message. Wait for the go-ahead unless the user pre-approved the loop
   for this run.
3. **Write the plan.** The lead writes `features/<slice>.plan.md` — see
   the format below. A **big slice** (2+ files touched, a migration, a
   contract change, or anything the user called out as risky) gets the
   plan-checker (`.opencode/agents/planner.md`) to review the plan against
   the spec + the code BEFORE the build; the checker reports gaps, the
   lead fixes the plan, then builds. Small slices self-check.
4. **Build** against the plan's tasks, ticking each one as it lands (the
   ticked checklist is the slice's build log). The lead implements
   directly (no qwen4 delegation).
5. **Verify** — see `references/verify.md`. The scenarios are WALKED
   against the running app (local uvicorn + curl for API scenarios, the
   deployed page for UI scenarios). Red → fix → green.
6. **Retire them.** Fold the scenarios + the plan's outcome into the
   slice's COMMIT MESSAGE (the commit IS the record — there is no
   note.md anymore), then delete `features/<slice>.feature` and
   `features/<slice>.plan.md`. Do NOT convert scenarios into permanent
   pins — the pin apparatus died in §12.7zzz21; prod is the judge.

## The plan file format

```markdown
# <slice> — plan

## Spec
<one-line pointer to features/<slice>.feature + the outcome it must hit>

## Target files
- `path/to/file.py` — what changes and why

## Contracts
<the endpoint / schema / type shapes the slice introduces or changes>

## Key decisions
<the choices made, with the alternative rejected in one line>

## Risks
<what could break; the fallback>

## Tasks
- [ ] task 1 (ordered; each is a step the build performs)
- [ ] task 2
```

Every task names its observable outcome (the walk checks it); a task
whose outcome only an internal function can confirm is the wrong task —
re-cast it.

## Scenario format

```gherkin
Feature: Duplicate import shows the paired leg

  Scenario: A re-imported duplicate echoes the original commit's leg
    Given a committed transfer pair
    When the same CSV is imported again
    Then the preview row shows leg "inflow"
    And the row's flags carry no "leg" entry
```

Every scenario names its check: the endpoint + the assertion, or the page +
the visible cell. A scenario that needs an internal function to verify is
the wrong scenario — re-cast it as an observable outcome.

## Hard rules that survive the sweep

- Money: `decimal.Decimal` ROUND_HALF_UP, TEXT storage, decimal-string
  payloads (AGENTS.md).
- `core/` air-gap: never import `ai`, `ollama`, `httpx`, `requests`, `edgar`.
- AI fail-safe: Pydantic schema + temperature 0 + VETO on any failure.
- Paper/live isolation (`data/paper_ledger.db` vs `data/live_ledger.db`).
- One commit per slice (code + docs together); ask before committing unless
  the slice loop is pre-approved.