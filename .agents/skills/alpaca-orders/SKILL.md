---
name: alpaca-orders
description: Step-by-step recipe for idempotent client_order_id fractional notional orders (TimeInForce.DAY), cash_withdrawable + virtual_cap checks, and CSD/CSW/DIV activity sync via Alpaca Account Activities API.
---

# Alpaca Orders Skill

This skill provides a step-by-step recipe for handling Alpaca orders with proper idempotency, capital checks, and activity synchronization.

## Order Creation Process

1. Generate a unique `client_order_id` using timestamp + random string
2. Validate order amount against `cash_withdrawable` and `virtual_cap`
3. Create fractional notional order with `TimeInForce.DAY`
4. Submit order to Alpaca API

## Capital Validation

Before placing any order:
1. Check `cash_withdrawable` from Alpaca account
2. Verify `virtual_cap` is not exceeded
3. Ensure order amount doesn't exceed available funds

## Activity Synchronization

After placing orders:
1. Poll Alpaca Account Activities API for recent activity
2. Sync CSD (Cash Sweep Down), CSW (Cash Sweep Up), and DIV (Dividend) activities
3. Update local ledger with confirmed activity
4. Handle order completion and status tracking

## Idempotency Measures

To ensure idempotency:
1. Use unique `client_order_id` for each order attempt
2. Check if order already exists before submission
3. Verify order status before re-attempting
4. Log all order creation attempts for audit trail