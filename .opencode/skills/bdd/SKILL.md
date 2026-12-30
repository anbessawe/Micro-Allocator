---
name: BDD
description: Scenario-first build workflow — the BA writes Gherkin acceptance
  scenarios before any code, the slice is built against them, and the
  scenarios are walked against the running app as the verification gate.
  Use for every feature, bugfix, or refactor slice.
---

## Workflow per slice

1. **Scenarios first.** The BA subagent (`.opencode/agents/ba.md`) writes
   3–8 Gherkin scenarios to `features/<slice>.feature` — business language,
   checkable against THIS app only (an HTTP request the API answers, or a
   deployed-page observation). The BA asks the user 2–4 clarifying questions
   (each with a recommended default) BEFORE writing when the data shape or
   the actor's intent is genuinely ambiguous.
2. **Review.** Show the user the scenarios — one numbered message. Wait for
   the go-ahead unless the user pre-approved the loop for this run.
3. **Build** the minimal code that satisfies them. The lead implements
   directly (no qwen4 delegation).
4. **Verify** — see `references/verify.md`. The scenarios are WALKED against
   the running app (local uvicorn + curl for API scenarios, the deployed
   page for UI scenarios). Red → fix → green.
5. **Retire them.** The scenario file is the slice's record: fold the
   scenarios + their PASS/FAIL outcome into the slice's COMMIT MESSAGE (the
   commit IS the record — there is no note.md anymore), then delete
   `features/<slice>.feature`. Do NOT convert scenarios into permanent pins —
   the pin apparatus died in §12.7zzz21; prod is the judge.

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
