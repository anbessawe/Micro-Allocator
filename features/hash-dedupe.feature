Feature: Hash dedupe — a re-imported statement dedupes despite the LLM
  label flip

  The import dedupe hash keys the account label verbatim, but the omlx
  extraction is NON-DETERMINISTIC: the same statement PDF re-imports under
  a different statement-level account label per run ("MICHAEL DAMTE HAILE -
  3340 2895 5110" vs "... Adv Plus Banking - 3340 2895 5110"; a per-section
  NFCU heading vs a combined label). Every label flip re-imported that
  file's rows wholesale — a folder re-import was not idempotent and the
  ledger grew ~19 duplicate rows from one double-run.

  The fix: when the import's account label resolves to an existing account
  through the identity chain (normalized account number → institution/label
  equality → kind label → institution+number find), the hash's account
  component becomes that account's STABLE identity instead of the raw
  label, so a label flip that resolves to the same account hashes
  identically and the re-import dedupes. A label the chain cannot resolve
  (no 4+ digit number, no match) keeps keying the raw label verbatim —
  the escape hatch, unchanged behavior.

  The verifier walks these against the running app: HTTP via curl against
  a local uvicorn (or prod) for the endpoint scenarios, the deployed page
  for the scan-limit observation. Accounts are referenced by their display
  names ("NFCU checking", "Capital One card"); money is the payload
  vocabulary's decimal strings. The document-path scenarios post
  {"fields": {...}} (the committed extraction shape — the LLM's
  non-determinism lives behind that payload, so the walk can pin the two
  label runs explicitly).

  Out of scope (the separate known issue): the mortgage schedule-seed
  duplication — every mortgage commit re-seeds the recurring entry
  (recurring ids 41/42 duplicate 39/40). It has its own slice; no
  scenario here depends on or pins it.

  # ------------------------------------------------------------------
  # 1. The happy path: a label flip to the SAME account dedupes
  # ------------------------------------------------------------------

  Scenario: A re-import whose account label flipped text but resolves to
    the SAME account imports 0 new rows
    Given an NFCU account displayed as "NFCU checking" carrying account
      number "7077096985"
    And it carries a committed transaction dated 2026-09-04, description
      "ONLINE PYMT", amount "-250.00", recorded under the account label
      "MICHAEL DAMTE HAILE - 3340 2895 5110" (the run-1 label form)
    When the user posts the same statement's rows again to
      POST /api/imports/commit with account "MICHAEL DAMTE HAILE - Adv
      Plus Banking - 3340 2895 5110" (the run-2 label form — different
      text, same 3340 2895 5110 number resolving to the same account) and
      one row: line 1, date "2026-09-04", description "ONLINE PYMT",
      amount "-250.00"
    Then the response's imported count reads 0 and its
      skipped_duplicates count reads 1
    And GET /api/tracker/transactions carries exactly ONE transaction
      with that date, description and amount — the ledger did not grow a
      second copy

  Scenario: A folder re-import of an already-imported statement is
    idempotent end to end through the document path
    Given an NFCU account displayed as "NFCU checking" carrying account
      number "7077096985", and it carries the committed rows of
      eStmt_2026-09-04.pdf (the run-1 commit, source "Statement Import")
    When the user re-commits the SAME statement to
      POST /api/documents/commit with kind "bank_statement", the same
      filename, and a fields object whose statement-level account is the
      run-2 label form "MICHAEL DAMTE HAILE - Adv Plus Banking - 3340
      2895 5110" while every row (date, description, amount) is unchanged
      from the run-1 commit
    Then the response's status reads "committed", its imported count
      reads 0 and its skipped_duplicates count reads the statement's full
      row count
    And GET /api/tracker/transactions shows no NEW transaction for that
      statement's rows — the re-import changed the ledger not at all

  # ------------------------------------------------------------------
  # 2. The edge cases: no cross-account collision, the escape hatch,
  #    the CSV path, preview/commit agreement
  # ------------------------------------------------------------------

  Scenario: A label whose number names a DIFFERENT account does not steal
    the first account's dedupe
    Given two committed NFCU accounts: "NFCU checking" with account number
      "7077096985" and "NFCU savings" with account number "3097190072"
    And "NFCU checking" carries a committed transaction dated 2026-11-01,
      description "ZELLE TO SAVINGS", amount "-500.00"
    When the user posts to POST /api/imports/commit with account "EveryDay
      Savings - 3097190072" (a text flip, but the number resolves to
      "NFCU savings", NOT "NFCU checking") and one row: line 1, date
      "2026-11-01", description "ZELLE TO SAVINGS", amount "-500.00"
    Then the response's imported count reads 1 — the row is NEW under the
      savings account's identity; the "NFCU checking" row's dedupe did not
      swallow it
    And the committed transaction's account binds to "NFCU savings"

  Scenario: An unbound label (no number, no match) still keys itself —
    the escape hatch is unchanged
    Given the ledger carries a committed transaction dated 2026-12-07,
      description "CARD PURCHASE", amount "-42.10", recorded under the
      account label "MICHAEL DAMTE HAILE" (no 4+ digit number; the
      identity chain matches no account)
    When the user posts to POST /api/imports/commit with account "MICHAEL
      DAMTE HAILE" (the same unresolvable label) and one row: line 1, date
      "2026-12-07", description "CARD PURCHASE", amount "-42.10"
    Then the response's imported count reads 0 and its skipped_duplicates
      count reads 1 — the raw label still keys the hash exactly as before
    And GET /api/tracker/transactions carries exactly ONE transaction
      with that date, description and amount

  Scenario: The CSV path keeps deduping on the multiset (the Capital One
    label shape)
    Given a Capital One account displayed as "Capital One card" and a
      committed CSV-import transaction dated 2026-12-15, description
      "AUTOPAY CAPITAL ONE", amount "-600.00", recorded under the account
      label "Capital One Credit Card 1234"
    When the user posts to POST /api/imports/preview with account
      "Capital One Credit Card 1234" and csv_text carrying one data row:
      date "2026-12-15", description "AUTOPAY CAPITAL ONE", amount
      "-600.00"
    Then the response's duplicate_rows count reads 1 and its valid_rows
      count reads 0
    And when the user posts the same row to POST /api/imports/commit with
      the same account label, the response's imported count reads 0 and
      its skipped_duplicates count reads 1

  Scenario: The preview's duplicate flag mirrors what the commit inserts
    Given an NFCU account displayed as "NFCU checking" carrying account
      number "7077096985", and it carries a committed transaction dated
      2026-09-04, description "ONLINE PYMT", amount "-250.00" (recorded
      under the run-1 label form "MICHAEL DAMTE HAILE - 3340 2895 5110")
    When the user posts to POST /api/imports/preview with account "MICHAEL
      DAMTE HAILE - Adv Plus Banking - 3340 2895 5110" (the run-2 label
      form) and csv_text carrying one data row: date "2026-09-04",
      description "ONLINE PYMT", amount "-250.00"
    Then the preview row's duplicate flag reads true
    And posting the same row to POST /api/imports/commit with the same
      account label yields imported 0 / skipped_duplicates 1 — the
      preview predicted the commit exactly
    And GET /api/tracker/transactions shows the date/description/amount
      pair once (no second row inserted by the commit)

  # ------------------------------------------------------------------
  # 3. The secondary fix: the 41-file statements folder scans whole
  # ------------------------------------------------------------------

  Scenario: A 41-file statements folder scans whole — no file over the
    limit
    Given the user's statements folder holds 41 supported statement files
      (including "New Rez/Monthly Statement.pdf", the file the 40-file cap
      skipped on the first run)
    When the user scans the folder through the import queue on the
      deployed Import page
    Then the scan queues 41 files and reports no "over the limit"
      truncation count — the limit reads 50, so every file fits

  Scenario: The queue still truncates, at the new 50-file limit, and says
    so
    Given the user's statements folder holds 51 supported statement files
    When the user scans the folder through the import queue on the
      deployed Import page
    Then the scan queues 50 files and reports "1 file over the 50-file
      limit" — the truncation copy names the 50 limit, not 40
