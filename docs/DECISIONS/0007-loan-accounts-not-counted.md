# 0007. Loan accounts are not counted

Status: Accepted · Date: 2026-10-22

## Context
Loan tracking (FEAT-0018) adds `liability` accounts that hold a lender's payment history.
A payment from checking appears twice: as money out of checking and as a row on the loan.
Lender files also split a payment into principal and interest, which raised the question
of whether interest is spending (spec open question 1). Counting it would change
invariant 4 and the Spending reconciliation.

## Decision
Every row on a liability account is excluded from income, spending, budgets, recurring
detection, Grid totals and review progress. The checking side of a linked payment is a
transfer (method `loan`), so it is not spending either. Interest is shown on the loan page
only.

## Consequences
- Invariant 4 and the Spending reconciliation (Spending equals raw sums excluding
  transfers) are unchanged.
- The household's loan interest does not appear in Spending or Cash flow; the owner reads
  it on the loan page.
- Under an account group, a payment to a loan that is not a member counts as money moved
  out, like any transfer to an account outside the group.
- The checking side of a loan payment (a transfer to a liability, one-sided or paired) is
  still a cash outflow: Recurring detects it and the cash forecast schedules it in every
  scope (once under a group, as money moved out), though it is never spending.
- Liability rows are not in the labeling queue, so they do not count toward review
  progress.
- If interest as spending is wanted later, it is a new decision that supersedes this one.
