Feature: Bind imported transactions — per-row binding, not per-batch

  The Banking settings "Bind imported transactions" card lists import
  batches whose rows are still unbound, each row carrying only the batch
  label + unbound count + one account Select — the whole batch lands on
  one account in one call. The user's ask (2026-12-31): show WHAT is
  happening per transaction (date, description, amount) and let each row
  bind to its own account, instead of guessing one account per batch.

  The card becomes a per-batch grid of the batch's unbound rows: each
  row shows date, description, amount and category, and the Account cell
  is the app's own editable-select contract (the All-transactions
  grid's Account column — the accessor is the raw account id, the cell
  renders the display name, the edit is a Select over every account).
  The row's binding writes ``account_id`` through the full-row PUT
  ``PUT /api/tracker/transactions/{id}`` — the SAME binding path the
  All-transactions grid uses, so the two surfaces can never disagree.
  The whole-batch bulk bind stays available as a select-all +
  "Apply account…" on the same grid (the grid's bulk-apply contract).

  Out of scope: the import-history table (a separate card), the
  transaction EDIT dialog, and the transfer-destination control (a
  transfer row's destination is its own surface — this card binds the
  row's own account only).

  # ------------------------------------------------------------------
  # 1. The per-row view
  # ------------------------------------------------------------------

  Scenario: The card shows each unbound row's date, description, amount
    Given an import batch carrying 8 unbound transactions (a statement's
      rows: a Zelle payment from DAMTE HAILE 500.00, a Zelle payment
      from SELAMAWIT G TEKESTE 2000.00, utility payments -55.57, -66.91,
      -69.03, -66.91, -74.00, -46.00)
    And the batch is the only batch with unbound rows
    When the user opens the Banking section's Settings tab
    Then the bind card renders the batch's rows as grid rows — one per
      transaction — each row showing its date, description and amount
      (the 8 rows read, not a single "8 unbound transactions" summary)
    And the batch label ("eStmt_2026-01-06.pdf") still identifies the
      batch above its rows

  Scenario: Every account the user has is offered on the row's Account
    cell
    Given accounts "NFCU checking", "NFCU savings", "BOA Adv Plus" and
      "Capital One card" exist
    And an import batch carries unbound rows
    When the user opens the bind card and double-clicks a row's Account
      cell
    Then the Account dropdown offers all four accounts (plus the
      "— unbound —" clearing option), each labelled with its display
      name — the same option set the All-transactions grid offers

  # ------------------------------------------------------------------
  # 2. The per-row bind
  # ------------------------------------------------------------------

  Scenario: Binding one row puts that row on its chosen account and
    leaves the other rows unbound
    Given an import batch carrying 3 unbound transactions dated
      2026-12-10 (-55.57), 2026-12-12 (-66.91) and 2026-12-13 (-69.03)
    And account "BOA Adv Plus" exists
    When the user sets the 2026-12-10 row's Account cell to "BOA Adv
      Plus" (the double-click → pick-account path)
    Then the row's PUT /api/tracker/transactions/<its id> body carries
      "account_id": <the BOA Adv Plus account id> and every other field
      pre-filled from the row (date, description, amount, category)
    And the response's transaction carries the account_id set
    And the batch's other two rows still read Account "— unbound —" —
      one row's bind does not sweep the others
    And the row's Account cell now reads "BOA Adv Plus"

  Scenario: Clearing a row's binding unbinds just that row
    Given a row already bound to "NFCU checking"
    When the user sets its Account cell to "— unbound —"
    Then the row's PUT body carries "account_id": null
    And the row's Account cell reads "— unbound —" again (the row
      stays in the batch's unbound set until its binding is re-chosen)

  # ------------------------------------------------------------------
  # 3. The bulk bind survives (the whole-batch path)
  # ------------------------------------------------------------------

  Scenario: Selecting every row and applying one account binds the whole
    batch in one action
    Given an import batch carrying 5 unbound transactions
    And accounts "NFCU checking" and "BOA Adv Plus" exist
    When the user selects all 5 rows and applies "NFCU checking"
      through the grid's "Apply account…" control
    Then each of the 5 rows puts its full-row PUT with "account_id":
      <the NFCU checking id>
    And all 5 rows then read Account "NFCU checking"

  # ------------------------------------------------------------------
  # 4. The empty / no-account states stay
  # ------------------------------------------------------------------

  Scenario: A fully-bound or reverted batch set shows the empty state
    Given every import batch is either fully bound or reverted
    When the user opens the bind card
    Then the card reads "Nothing to bind — every imported batch is
      fully bound or reverted"

  Scenario: No accounts yet is a hint, not a dead end
    Given an import batch carries unbound rows
    And no accounts exist yet
    When the user opens the bind card
    Then the card hints "No accounts yet — add one above (or import a
      statement) before binding batches."
    And the rows' Account dropdowns offer only the "— unbound —"
      clearing option (no account to pick)