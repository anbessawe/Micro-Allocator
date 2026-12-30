Feature: Transfer destination model
  The all-transactions grid (and the shared edit dialog, which reads the
  SAME derivations) tells the account-aware truth: on a credit card the
  sign meaning inverts (a negative row is a payment INTO the card, a
  positive row a purchase out of it), a transfer row's type names the
  transfer's PURPOSE instead of reading the generic "Transfer", "Goes to"
  names the counterpart/destination account for a transfer row, and an
  unpaired transfer row gets a per-row "set where it goes" control that
  binds the destination ON RECORD — a Transfer forms between the row's
  account and the selected account, the row is stamped, and both the
  Bound and the "Goes to" columns then show the selected account.

  The verifier walks these against the running app: HTTP via curl against
  a local uvicorn (or prod) for the endpoint scenarios, the deployed page
  for the grid-cell / edit-dialog observations. Accounts are referenced
  by their display names ("Capital One card", "NFCU checking", "NewRez
  mortgage"); money is the payload vocabulary's decimal strings.

  # ------------------------------------------------------------------
  # 1. Direction is account-type-aware (the card inversion)
  # ------------------------------------------------------------------

  Scenario: A payment into a credit card reads as money flowing IN
    Given a credit card account displayed as "Capital One card"
    And a transaction on that card dated 2026-12-15, description
      "ONLINE PYMT", amount "-250.00"
    When the user opens the Banking section's All transactions page
    Then the row's Direction cell reads "Inflow"
    When the user opens that row's edit dialog
    Then the Row details block's "Direction" entry reads "Inflow"

  Scenario: A purchase on a credit card reads as money flowing OUT
    Given a credit card account displayed as "Capital One card"
    And a transaction on that card dated 2026-12-16, description
      "WHOLE FOODS 4402", amount "45.10"
    When the user opens the Banking section's All transactions page
    Then the row's Direction cell reads "Outflow"
    And the row's edit dialog's Row details "Direction" entry reads
      "Outflow"

  Scenario: A checking account keeps the natural reading
    Given a checking account displayed as "NFCU checking"
    And a transaction on it dated 2026-12-01, description "RENT PAYMENT",
      amount "-6087.02"
    And a transaction on it dated 2026-12-01, description "PAYROLL",
      amount "5200.00"
    When the user opens the Banking section's All transactions page
    Then the "-6087.02" row's Direction cell reads "Outflow"
    And the "5200.00" row's Direction cell reads "Inflow"

  # ------------------------------------------------------------------
  # 2. Transfer type shows the transfer's PURPOSE (paired rows)
  # ------------------------------------------------------------------

  Scenario: A paired card payment's type reads "Loans" and Goes to names
    the card, not the row's own account
    Given a checking account displayed as "NFCU checking"
    And a transaction on it dated 2026-12-05, description
      "AUTOPAY CAPITAL ONE", amount "-600.00", in a transfer category,
      paired at import with a leg on the "Capital One card" account
      (the row carries a transfer pair link)
    When the user opens the Banking section's All transactions page
    Then the row's Transfer-type cell reads "Loans" (not "Transfer")
    And the row's "Goes to" cell reads "Capital One card" — the
      counterpart account the money went to, NOT the row's own "NFCU
      checking" account
    When the user opens that row's edit dialog
    Then the Row details block's "Transfer type" entry reads "Loans"
    And the Row details block's "Goes to" entry reads "Capital One card"

  Scenario: A mortgage payment's type reads "Mortgages"; a plain internal
    move still reads "Transfer"
    Given a checking account displayed as "NFCU checking"
    And a transaction on it dated 2026-12-03, description
      "NEWREZ MORTGAGE PYMT", amount "-1850.00", in a transfer category,
      paired at import with a leg on the "NewRez mortgage" account
    And a transaction on it dated 2026-12-08, description "MOVE TO
      SAVINGS", amount "-500.00", in a transfer category, paired at
      import with a plain savings-account leg (no card, mortgage or
      refund purpose)
    When the user opens the Banking section's All transactions page
    Then the "-1850.00" row's Transfer-type cell reads "Mortgages"
    And the "-500.00" row's Transfer-type cell reads "Transfer"

  # ------------------------------------------------------------------
  # 3. Set-destination: the per-row binding control for unpaired rows
  # ------------------------------------------------------------------

  Scenario: Setting the destination of an unpaired transfer row forms the
    Transfer and both Bound and "Goes to" show the selected account
    Given a checking account displayed as "NFCU checking"
    And a mortgage account displayed as "NewRez mortgage"
    And an unpaired transfer-category transaction on "NFCU checking"
      dated 2026-12-20, description "ZELLE TO NEWREZ", amount "-400.00",
      carrying no transfer pair link (the grid's Bound cell reads
      "Unpaired")
    When the user picks "NewRez mortgage" in the row's "Set goes to"
      control on the All transactions page
    Then the control puts {"to_account_id": <the NewRez mortgage account
      id>} to PUT /api/tracker/transactions/<the row's id>/destination
    And the response's transaction carries a transfer pair link set and
      its direction stamped "outflow", and the ledger
      GET /api/accounts/transfers now carries the formed transfer: its
      from side is "NFCU checking", its to side is "NewRez mortgage",
      its amount is "400.00"
    And the All transactions page's row now shows the Bound cell reading
      "NewRez mortgage" and the "Goes to" cell reading "NewRez mortgage"

  Scenario: "Goes to" on a plain (non-transfer) row still shows the row's
    own account
    Given a checking account displayed as "NFCU checking"
    And a non-transfer transaction on it dated 2026-12-18, description
      "PUBLIX 5521", amount "-52.30", category "Groceries"
    When the user opens the Banking section's All transactions page
    Then the row's "Goes to" cell reads "NFCU checking" — the account
      the row is filed under (there is no counterpart to show)
    When the user opens that row's edit dialog
    Then the Row details block's "Goes to" entry reads "NFCU checking"

  # ------------------------------------------------------------------
  # 4. The failure shape the user actually hits
  # ------------------------------------------------------------------

  Scenario: Setting a destination on a row whose own account is unbound
    is refused, and the row stays unpaired
    Given an unpaired transfer-category transaction, description
      "ZELLE TO NEWREZ", amount "-400.00", carrying no account binding
      (the grid's Account cell reads "Unbound") and no transfer pair link
    When the user puts {"to_account_id": <the NewRez mortgage account
      id>} to PUT /api/tracker/transactions/<the row's id>/destination
    Then the endpoint responds 400 with a detail naming the missing
      account (the row's own account must be bound first — the same
      vocabulary as the grid's "Unbound — pick or create an account"
      flag)
    And the All transactions page's row still reads Account "Unbound",
      no transfer pair link, and its Bound cell still reads "Unpaired"
