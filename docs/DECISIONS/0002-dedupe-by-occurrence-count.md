# 0002. De-duplicate imports by occurrence count

Status: Accepted · Date: 2026-10-09

## Context
Chase exports carry no transaction ID, and identical same-day rows are legitimate (two coffees).

## Decision
Key = (account, posted_date, amount_cents, upper(collapsed description)). For each key insert only `count_in_file − count_in_db` rows.

## Consequences
Overlapping and full-history re-uploads are safe. Two identical same-day transactions with only one in the DB are inserted correctly as long as the newer file contains both.
