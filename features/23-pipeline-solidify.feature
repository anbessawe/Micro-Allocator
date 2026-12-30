# Slice 23 — the pipeline solidification: ONE row shape per stage.
#
# The user's ask: "solidify that pipeline with an effort to create a master
# transaction table with temp tables that mirror the transaction table for
# the different stages" — settled as IN-MEMORY typed mirrors (the pipeline
# spine's dataclass pattern, NOT SQL temp tables), ONE shape per stage
# mirroring the master `transactions` column set.
#
# The locked decisions (answered before the scenarios):
#   1. In-memory typed mirrors — the row shapes stay dataclasses.
#   2. Kill `StagedRow`, keep `_PlannedRow` — the plan shape (in
#      api/services/process_csv.py) keeps its name and home and gains the
#      flags-consumption role; `StagedRow` (constructed at exactly one site
#      to feed `staged_flags`) dies; `classify_row`/`parse_staged_amount`
#      retire or re-home as the consolidation demands.
#   3. The spine docstring (`api/pipeline/__init__.py`) names only REAL
#      modules — the nonexistent `api.pipeline.extract` reference is
#      corrected to the real homes (`process_csv`'s CSV parse;
#      `api/services/documents/` for the PDF/OCR/LLM chain). No new module.
#   4. The contract lives in the SURVIVING row shape's own docstring —
#      which columns each stage owns (raw → resolved → derived → inserted)
#      and that it mirrors `transactions`' column set. No new doc file.
#
# Checkability: every scenario is a walk — an HTTP request the API answers
# (named) or a SOURCE-LEVEL observation (the contract itself is the
# deliverable; the check states the file and what the file must say).
# Money travels as decimal strings ("-2500.00").

Feature: The pipeline solidifies — one row shape, one derivation, one truth
  As the owner of the import pipeline
  I want every stage to carry ONE row shape mirroring the transactions table
  So that what the preview shows, what processing derives, and what the
  commit inserts can never disagree — each derivation is computed once

  Background:
    Given I am logged in to the app (local uvicorn for the HTTP walks; the
      repo source for the contract walks)

  # ------------------------------------------------------------------
  # The one-shape contract — observable over HTTP
  # ------------------------------------------------------------------

  Scenario: The preview, the plan and the committed row agree on every derivation
    Given a checking account bound to a "payment" category's vocabulary
    And a CSV with one row: line 1, date "2026-12-15", description
      "RENTAL PAYMENT", amount "-2500.00", category "Rent"
    When I POST it to POST /api/imports/preview (with the account bound)
    Then the previewed row carries its bucket, leg and source derivations
    When I POST the same row to POST /api/imports/process
    Then the plan row carries the SAME bucket, leg and source values the
      preview showed
    When I commit through POST /api/imports/commit
    Then the transaction inserted (GET /api/tracker/transactions) carries
      the SAME bucket, leg and source the plan derived
    And the amount on the committed row is "-2500.00" — the preview, the
      plan and the insert all read ONE derivation chain, never re-derived

  Scenario: The flags still fire after the consolidation
    Given the staged-row flag shape now lives on the surviving plan row
    And a CSV row whose category resolves to nothing and whose import
      carries no account bind
    When I POST it to POST /api/imports/preview
    Then the row still carries its per-cell fix prompts — the account flag
      ("pick or create an account"), the category flag ("pick one"), the
      bucket flag ("bind an account first") and the source flag
      ("unassigned") each state what is missing and what fixes it
    And a FILLED cell never flags — a row with a resolved category and a
      bound account shows no category or account flag

  Scenario: The plan runs once — process shows exactly what commit inserts
    Given a CSV whose rows include one duplicate of an already-recorded
      transaction
    When I POST the rows to POST /api/imports/process
    Then the process response marks the duplicate as skipped and carries
      the pair/leg state for the fresh rows
    When I commit the same rows through POST /api/imports/commit
    Then the committed transactions equal the process response's fresh rows
      — the duplicate inserted once (no second row on GET
      /api/tracker/transactions), and each inserted row's bucket, leg and
      source match the plan the process endpoint returned

  # ------------------------------------------------------------------
  # The truthful spine — source-level checks
  # ------------------------------------------------------------------

  Scenario: The spine docstring names only modules that exist
    Given the pipeline spine is the api/pipeline/ package
    When I read api/pipeline/__init__.py's module docstring
    Then every module it names as a stage exists in the tree — the stage
      map lists identity, classify, pair and commit
    And the extraction stage names its REAL homes — "process_csv" (the CSV
      parse) and "api/services/documents/" (the PDF/OCR/LLM chain) — and
      no "api.pipeline.extract" (the module never existed)
    And the docstring no longer calls "StagedRow" the pipeline's unit —
      it names the ONE surviving row shape (the plan row) as the unit of
      work, with every derivation computed exactly once

  Scenario: The surviving row shape documents the stage contract
    Given the consolidation killed the duplicate row shape (StagedRow) and
      kept the plan row (_PlannedRow, api/services/process_csv.py)
    When I read the plan row's class docstring
    Then it states the stage contract — which columns each stage owns:
      raw (the imported cells) → resolved (the account bind) → derived
      (bucket, leg, source, institution) → inserted (the transactions row)
    And it states that the row mirrors the master "transactions" table's
      column set — the in-memory mirror of the master table for the
      pipeline's stages
    And no second row shape remains: "StagedRow" appears nowhere in the
      api/ tree (check: grep the package for the name)

  Scenario: The old classification helpers leave no orphan
    Given classify_row and parse_staged_amount served the dead row shape
    When I search the api/ tree for their call sites
    Then each is either retired with the consolidation or re-homed onto
      the surviving shape — no function references a row shape that no
      longer exists
    And the per-cell flag builder (staged_flags) still runs over the
      surviving shape — the preview's fix prompts survive the merge
      (observable: POST /api/imports/preview still returns per-row flags)