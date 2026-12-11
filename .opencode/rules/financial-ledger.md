# Financial Ledger Rules

## Decimal Precision

All currency, share counts, prices, and tax math MUST use `decimal.Decimal` (`ROUND_HALF_UP`) and be stored as `TEXT` in SQLite. NEVER use `float` for money.

## Paper vs. Live Isolation

Paper mode (`ALPACA_PAPER=true`) MUST use `data/paper_ledger.db` and enforce `virtual_cap`; Live mode (`ALPACA_PAPER=false`) MUST use `data/live_ledger.db`.

## 4-Bucket Safe-to-Pocket Waterfall

1. `tax_escrow = max(0, net_taxable * 0.27)` (Federal + Georgia)
2. Loss-offsetting that releases excess escrow
3. `safe_to_pocket = max(0, net_taxable - tax_escrow - payouts)`

## 31-day IRS Wash-Sale Lockout

Any ticker sold at a realized loss MUST be subject to a 31-day IRS wash-sale lockout.