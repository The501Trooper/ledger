# Data model

Source of truth: `backend/ledger/models.py` (and the Alembic migrations in
`backend/alembic/versions/`). Money is **integer cents**. Dates are ISO `DATE`. Every
table with `created_at` / `updated_at` gets them from the database (`CURRENT_TIMESTAMP`).

## accounts

| column | type | meaning |
|---|---|---|
| id | int PK | |
| last4 | str(4), unique, null | Last 4 digits of the Chase account (from the export filename `ChaseNNNN_Activity_*.csv`). Null for `liability` accounts (0012) |
| name | str(100) | Display name, editable |
| kind | str(16) | `checking` · `savings` · `credit` · `external` · `liability` (check constraint; `liability` added in 0012, FEAT-0018) |
| is_tracked | bool | False only for `external` accounts (money leaves to them; no data file) |
| opening_balance_cents | int | Signed opening balance (owed is negative) for running-sum accounts such as cards: the balance at the start of `opening_balance_date`, or before the first row when the date is null. Bank accounts use Chase's Balance column instead |
| opening_balance_date | date, null | Date the opening balance applies to |
| archived | bool | Hidden from pickers, data kept |
| subtype | str(32), null | Liability only: `auto`, `student`, ... (free label) |
| original_amount_cents | int, null | Liability only: the amount borrowed, positive; the base for "% paid off" |
| opened_on | date, null | Liability only: loan start date |
| interest_rate_bps | int, null | Liability only: rate in basis points |
| payment_match_key | str(100), null | Liability only: a normalized description prefix (`normalize_description`, at least 4 characters after normalizing). Checking rows whose `normalized_key` starts with it are linked to this loan by the `loan` matcher tier |
| created_at / updated_at | datetime | |

## imports

One row per committed file. The original file is archived under `data/uploads/`.

| column | type | meaning |
|---|---|---|
| id | int PK | |
| account_id | FK accounts, indexed | Account the file belongs to |
| original_filename | str(255) | Name as uploaded |
| stored_path | str(500) | Path of the archived copy, relative to the data dir |
| sha256 | str(64), unique | Hash of the file bytes; the same file can't be committed twice |
| parser | str(32) | `chase_bank` or `chase_card` |
| min_date / max_date | date, null | Posted-date range covered by the file (null for a header-only file) |
| rows_total | int | Data rows in the file |
| rows_new | int | Rows inserted |
| rows_duplicate | int | Rows already in history (dedupe by occurrence count) |
| rows_pending_updated | int | Previously pending rows that this file flipped to posted |
| rows_pending_unmatched | int | Pending rows marked `pending_unmatched` because they never posted |
| transfers_matched | int | Transfer pairs linked during the import (from M2; 0 in M1) |
| warnings | JSON list | Parse / balance-continuity warnings shown in history |
| imported_at | datetime | Commit time |

## transactions

| column | type | meaning |
|---|---|---|
| id | int PK | |
| account_id | FK accounts | |
| import_id | FK imports, indexed | The import that inserted the row |
| posted_date | date | Chase `Posting Date` (bank) / `Post Date` (card) |
| txn_date | date, null | Card `Transaction Date`; null for bank accounts |
| raw_description | str(500) | Description exactly as in the file |
| amount_cents | int | Signed: negative = money out |
| bank_details | str(16), null | Bank `Details` column (`DEBIT`, `CREDIT`, `CHECK`, `DSLIP`) |
| bank_type | str(32), null | Bank/card `Type` (`ACH_DEBIT`, `Sale`, `Payment`, …) |
| balance_cents | int, null | Bank running balance; null for card rows and for pending rows |
| check_no | str(32), null | `Check or Slip #` |
| bank_category | str(64), null | Card `Category` from Chase (a hint only; our categories come in M3) |
| row_index | int | 0-based position in the source file (0 = newest; Chase lists newest first) |
| dedupe_key | str(600) | `YYYY-MM-DD|amount_cents|UPPER(collapsed description)`, scoped by `account_id` |
| normalized_key | str(500), indexed | `ledger.normalize.normalize_description(raw_description)` |
| status | str(8) | `pending` or `posted` (check constraint) |
| pending_unmatched | bool | A pending row that a newer file covering its date never confirmed |
| dismissed_at | datetime, null | Review › Pending "Dismiss" (FEAT-0012): the row is hidden everywhere but kept, so a re-imported file still counts it as a duplicate. Cleared by undo, or when a later import reconciles the row to a posted charge |
| not_transfer | bool | The owner said "not a transfer": never auto-matched, never listed as unpaired (M2) |
| transfer_manual | bool | The owner linked or unlinked this row by hand; the automatic matcher skips it (M2) |
| payee_id | FK payees, null, indexed | ON DELETE SET NULL (M3) |
| category_id | FK categories, null, indexed | Null = Uncategorized (transfers show ⇄ instead) (M3) |
| note | str(1000), null | Owner's note; rules never write it (M3) |
| label_state | str(12), indexed | `unprocessed` · `auto` (set by a rule) · `reviewed` (check constraint) (M3) |
| rule_id | FK rules, null | The rule that labeled an `auto` row; ON DELETE SET NULL (M3) |
| created_at / updated_at | datetime | |

Indexes: `(account_id, dedupe_key)`, `(account_id, posted_date)`, `import_id`, `normalized_key`.

### Notes

- **Dedupe.** For each `(account_id, dedupe_key)` the importer inserts only
  `count_in_file − count_in_db` rows (ADR 0002). Pending rows take part in the counts.
- **normalized_key** strips store numbers, phone numbers, city/state tails, dates and IDs
  so that one merchant groups together. It drives grouping in Review (M3) and fuzzy
  pending matching.
- **row_index** picks the end-of-day balance when several rows share a date: the row
  with the lowest `row_index` on a date is the last one that happened that day.
- **status / pending_unmatched.** Chase bank exports include pending rows with a blank
  balance. They are stored as `pending`. When a later file contains the posted version, the
  row is updated in place to `posted` (spec §5 step 5). The match is either an exact
  `dedupe_key`, or the same amount with `posted_date` 0–7 days after the pending date and a
  compatible `normalized_key` (equal, or one a prefix of the other). Raw columns change only
  here, and labels are kept. A pending row that isn't confirmed, in a file whose max date is
  more than 7 days past it, gets `pending_unmatched = true` and shows in Review › Pending.
  Nothing is silently deleted. Pending rows are never counted in totals.
- **is_tracked** is false only for `external` accounts.

## transfers (M2)

Money moving between the owner's own accounts. Transfers never count as income or
spending. A transaction is in at most one transfer; `transfer_id` from the spec is
derived by joining this table, not stored on `transactions` (that would be a circular FK).

| column | type | meaning |
|---|---|---|
| id | int PK | |
| from_txn_id | FK transactions, unique, null | Money-out side (negative amount) |
| to_txn_id | FK transactions, unique, null | Money-in side (positive amount) |
| external_account_id | FK accounts, null | Set for one-sided transfers to/from an `external` account, or to a `liability` account whose own row has not been imported yet (0012). Upgraded to a two-sided link, and cleared, when the loan row appears |
| method | str(16) | `txn_id` (shared `transaction#`), `amount_date` (card payment or amount/date fallback), `external`, `manual`, `loan` (a checking payment linked to a liability by its match key, 0012) |
| bank_ref | str(32), null | The shared `transaction#` for `txn_id` links |
| created_at | datetime | |

`transfer_rejections(txn_a_id, txn_b_id)` (0007, BUG-0003): pairs the owner unlinked, stored
with `txn_a_id < txn_b_id`, both FKs to `transactions` with cascade. The matcher never links
a rejected pair again, even after an import delete clears both rows' `transfer_manual`.
Hand-linking the same pair later removes the rejection.

`transfer_external_rejections(txn_id, account_id)` (0009, BUG-0015): one-sided links to an
external account the owner unlinked; same rules, both FKs cascade.

Check: at least one of `from_txn_id` / `to_txn_id` is set. Both FKs cascade on delete,
so deleting a transaction removes its transfer.

## Labels (M3)

Non-reviewed rows' payee, category, tags and `rule_id` are owned by the rules and recomputed
by `apply_rules()` (see ARCHITECTURE "Labels and rules").

| table | columns | notes |
|---|---|---|
| payees | `name` unique, `default_category_id` FK categories (SET NULL) | The default fills the category when a rule sets only the payee |
| category_groups | `name` unique, `sort`, `kind` ∈ {expense, income} | Seeded: Income, Food, Housing, Transport, plus one same-named group per standalone category |
| categories | `group_id`, `name` (unique per group), `sort`, `archived` | Seeded with the spec's 18 starter categories. Archived, never deleted |
| tags | `name` unique | |
| transaction_tags | (`transaction_id`, `tag_id`) PK, both CASCADE | |
| rules | `name`, `priority` (lower first), `enabled`, `match_field` ∈ {normalized_key, raw_description}, `match_op` ∈ {contains, starts_with, equals, regex}, `match_value` (≤300), optional `account_id` (CASCADE), `bank_type`, `amount_min_cents`, `amount_max_cents`, `transfer_from_account_id` / `transfer_to_account_id` (0014, FEAT-0023, CASCADE: a transfer rule matches only both sides of transfers between those accounts, and its amounts bound the transfer's size); actions `set_payee_id`, `set_category_id` (SET NULL), `add_tag_ids` (JSON); `last_applied_at` | Seeded: Payroll, Interest, Monthly service fee, Bank fees |
| app_settings | `key` PK, `value` | `normalizer_version`: stored keys (rows' `normalized_key` and loans' `payment_match_key`) are recomputed on startup when it differs from `NORMALIZER_VERSION` |

## budgets (M6)

| column | type | notes |
|---|---|---|
| id | int pk | |
| category_id | int → categories (cascade), null | expense categories only (enforced by the API); null for a moved-out budget |
| group_id | int → account_groups (cascade), null | the scope (FEAT-0016); null = All accounts |
| moved_to_account_id | int → accounts (cascade), null | a budget for money moved out of the group to this account (an allowance) |
| month | `YYYY-MM` | one budget per (scope, target, month): unique expression index `uq_budgets_scope_target_month` on coalesce(group_id, 0), coalesce(category_id, 0), coalesce(moved_to_account_id, 0), month |
| amount_cents | int ≥ 0 | 0 = "don't spend here" |
| created_at, updated_at | datetime | |

Check `ck_budgets_target`: exactly one of category_id / moved_to_account_id is set.

## account_groups, account_group_members (0008, FEAT-0016)

`account_groups(id, name unique, is_default, sort, created_at, updated_at)`: at most one
default (partial unique index on `is_default = 1`). `account_group_members(group_id →
account_groups cascade, account_id → accounts cascade, PK both)`: an account may be in
several groups; external accounts may be members. Deleting a group removes its members
and budgets, never transactions.

## recurring_series, recurring_members (M7)

| column | type | notes |
|---|---|---|
| id | int pk | |
| payee_id | int → payees (set null), null | grouping key when the rows have a payee |
| normalized_key | str, null | grouping key otherwise |
| cadence | weekly / biweekly / semimonthly / monthly / quarterly / yearly | semimonthly: income only (0010) |
| anchor_days | str, null | semimonthly: the two days of month, e.g. `1,15` |
| expected_amount_cents | int | the latest amount: negative for a charge, positive for income (FEAT-0009) |
| source | detected / manual | manual: added by hand; detection never touches it |
| name, account_id | str / int → accounts (set null), null | manual items |
| amount_override_cents, amount_min_override_cents, amount_max_override_cents | int, null | the owner's edits: an exact amount, or a range (both bounds) with an optional typical amount |
| cadence_override, next_date_override | str / date, null | the owner's edits; "Reset" clears every override |
| amount_tolerance_pct | int | 15 |
| first_date, last_date, next_expected_date | date | next keeps the billing day, clamped to month length |
| state | detected / confirmed / dismissed | kept across re-detection |

`recurring_members(series_id → recurring_series cascade, transaction_id → transactions
cascade, unique)`: a transaction belongs to at most one series.

## transaction_splits (0011, FEAT-0007)

The parts of a split charge: `id, transaction_id → transactions (cascade), amount_cents (≠ 0,
the charge's sign), category_id → categories (set null), note, sort`. The parts add up to
the charge; while split, the charge's own `category_id` is null and it is `reviewed`.
Payee, tags and the charge's note stay on the charge. Raw columns are never changed.

## forecast_items (0010, FEAT-0009)

Planned one-offs for the cash-flow forecast: `id, group_id → account_groups (cascade, null =
All accounts), date, amount_cents, note, created_at`. Removed a week after their date when
a forecast is read. `account_groups.forecast_warning_cents` (default 0) is the group's
warning level.

## account_valuations (0012, FEAT-0018)

A liability's balance as the owner typed it, for loans with no imported file (e.g. student
loans). Composite PK `(account_id, as_of)`; `value_cents` (signed, owed is negative),
`note` (str(200), null). Cascades with the account. A liability's balance series comes from
the balance column of its rows when it has any (valuations before the first data day are
kept, later ones ignored); with no rows the valuations are the series.

## transaction_loan_parts (0012, FEAT-0019)

The lender's split of one payment row: `transaction_id` PK (FK transactions, cascade),
`principal_cents`, `interest_cents`, `fees_cents` (null). The parts add up to the payment.
Written by the `html_loan` parser; read by the loan page.

Rows on a liability account are never income or spending (ADR 0007); see
`docs/ARCHITECTURE.md` for where that is enforced.

## rule_suggestion_dismissals, bank_category_map (0013, FEAT-0010)

- `rule_suggestion_dismissals`: (`match_field`, `match_op`, `match_value` upper-cased) PK,
  `dismissed_at`. A dismissed rule suggestion never comes back until the list is cleared.
- `bank_category_map`: `bank_category` PK (Chase's card category text), `category_id`
  (FK categories, set null). A row with a category maps it; a row with null means
  "ignore"; no row means not decided yet. Deleting a mapped category turns it into
  "ignore". Read only by rule suggestions.

## Future tables (added by later milestones)

| table | milestone | defined in spec |
|---|---|---|
