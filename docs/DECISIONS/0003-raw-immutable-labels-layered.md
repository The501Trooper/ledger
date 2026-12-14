# 0003. Raw bank columns immutable, labels layered

Status: Accepted · Date: 2026-10-09

## Context
Re-imports and rule changes must never lose the bank's record or the owner's manual work.

## Decision
Raw columns never change after insert except pending reconciliation (spec §5 step 5). Labels (payee, category, tags, note) live in separate columns. Manual labels beat rules; rules never write notes.

## Consequences
Re-running rules is always safe. The original row can always be shown next to its labels.
