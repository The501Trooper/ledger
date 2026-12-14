# Architecture

Data model: `docs/DATA_MODEL.md`.
File formats: `docs/IMPORT_FORMATS.md`. Decisions: `docs/DECISIONS/`.

## 1. Overview

One container. FastAPI serves the JSON API under `/api` and the built React SPA for
every other path. SQLite (WAL mode) lives in the bind-mounted `/data` directory together
with the archive of every uploaded file and the backups. There is no auth: the app is LAN-only.

```mermaid
flowchart LR
  B[Browser] -->|/api/*| API[FastAPI routers]
  B -->|/, /assets/*| SPA[Static React build]
  API --> ING[ingest service]
  ING --> IMP[importers: CSV parsers]
  ING --> PLAN[planner: dedupe + pending]
  API --> DB[(SQLite /data/ledger.db)]
  ING --> DB
  ING --> UP[/data/uploads archive/]
  OPS[ops: backups] --> BK[/data/backups/]
```

## 2. Modules (`backend/ledger/`)

| Module | Responsibility | Depends on | Status |
|---|---|---|---|
| `importers/` | One parser per format: `detect(header)`, `parse(text) -> list[RawTxn]`. Pure, no DB | — | ✅ M1 |
| `ingest/` | `planner.py` (pure dedupe + pending reconciliation), `balance.py`, `coverage.py`, `service.py` (staging, preview, commit, delete) | importers, db | ✅ M1 |
| `transfers/` | `matcher.py` (pure tiers), `service.py` (rematch, manual link/unlink, not-a-transfer, unpaired + suggestions) | db | ✅ M2 |
| `labels/` | `rules.py` (pure rule matching + validation), `service.py` (apply rules, bulk label + undo snapshots, notes, rule impact, Review groups and progress), `keys.py` (recompute `normalized_key` when the normalizer version changes), `suggest.py` + `merchants.py` (rule suggestions, FEAT-0010) | db, transfers | ✅ M3 |
| `analytics/` | `service.py`: read-only aggregates (summary, monthly cash flow, spending tree, trend); `kind_expr()` shared with the Grid totals. `balances.py`: end-of-day balance series, net worth, external flows. `budgets.py`: budget vs actual per month, copy previous, history | db | ✅ M6 |
| `recurring/` | Detect recurring series | db, normalizer | M7 |
| `loans/` | `service.py`: loan progress for one liability (balance series, percent paid off, linked payments, principal/interest parts) | db, analytics | ✅ FEAT-0018 |
| `api/` | HTTP routes and Pydantic schemas. Thin; delegates to the modules above | all | ✅ partial |
| `ops/` | `backup.py` (verified `VACUUM INTO` backups, retention, NAS copy), `nightly.py` (lifespan job); `logs.py` JSON logs; `api/ops.py` backups + export | db | ✅ M8 |

Shared helpers: `money.py` (cents and date parsing), `normalize.py` (merchant key),
`models.py` (ORM), `db.py` (engine with WAL + foreign keys), `migrations.py`,
`config.py` (`Settings`, env prefix `LEDGER_`), `main.py` (`create_app` factory and SPA
mount), `serve.py` (container entrypoint: migrate, then uvicorn on :8000).

## 3. Import pipeline

**Preview never writes to the database. Commit does.**

1. **Stage.** `POST /api/imports/preview` saves each uploaded file to
   `data/staging/<token>/<filename>` (token = 32 hex chars). Staged folders older than
   24 h are removed on the next upload.
2. **Analyze** (`service.analyze`, also used by `repreview` after the user picks an
   account). It hashes the file (an identical file already imported is flagged
   `already_imported`), decodes it (UTF-8/BOM, then cp1252), detects the parser from the
   header, parses, and resolves the account (an explicit `account_id`, otherwise
   `last4` from the filename). It loads the account's stored rows dated within the file's
   range widened by 7 days on each side, plus every stored pending row up to the file's
   last date, and runs the planner.
3. **Plan** (`planner.plan_import`, pure; ADR 0002):
   1. *Dedupe by count:* per `dedupe_key`, insert `max(0, n_file − n_db)` rows. A stored
      pending row whose exact key appears posted in the file is flipped to posted first.
   2. *Fuzzy pending reconciliation:* a stored pending row dated on or before the file's
      last date (also before its first date: a pending charge often posts in the next
      export) whose key is absent from the file matches a new posted row with the same amount,
      posted 0–7 days later, with a compatible `normalized_key` (equal or prefix). That row
      becomes an update of the pending row (labels survive) instead of an insert.
   3. Pending rows still unconfirmed when the file reaches more than 7 days past them are
      flagged `pending_unmatched` for Review (once). Nothing is deleted.
   4. *Older file imported late:* a pending row in the file whose posted version is
      already stored (same amount, posted 0–7 days later, compatible key) is counted as
      a duplicate, not inserted. Commit order therefore doesn't matter.
4. **Commit** (`service.commit_staged`). This refuses parse errors, already-imported
   files, files with no account, and external accounts. It copies the original to
   `data/uploads/<YYYY>/<sha256[:12]>_<filename>`, inserts the `imports` row and
   transactions, applies pending updates and flags, **re-runs transfer matching**
   (`transfers.rematch`, count stored in `transfers_matched`), then computes warnings, all
   in one DB transaction. Files in a batch are committed sequentially, so overlapping files in one
   batch de-duplicate against each other.
5. **Warnings** are stored on the import: an empty file, pending rows that never posted,
   and **balance gaps**. The balance check recomputes end-of-day balances over all posted
   bank rows of the account (same-day order is unknown, so the previous day's end balance
   plus today's amounts must equal one of today's balances). Gaps within the file's range
   are reported as "An export period may be missing."

**Delete import** (`DELETE /api/imports/{id}`) is refused with 409 while a newer import
for the same account overlaps its dates, because rows the newer file only counted as
duplicates would vanish. Delete newest first. Otherwise it first writes a backup
(`data/backups/ledger-<stamp>-pre-delete-import-<id>.db`). It then removes exactly the
transactions whose `import_id` is that import, including pending rows that a newer import
later updated to posted, the transfers touching them (the other side becomes unpaired and
matching re-runs), and the archived file. The same file can be re-imported after a delete.

### Transfer matching (M2, spec §5 step 6)

`transfers/matcher.py` is pure and runs over posted rows that are transfer-like (bank
`ACCT_XFER` / `LOAN_PMT`, Chase card-autopay debits `CHASE CREDIT CRD AUTOPAY`, and
`Payment` rows on credit accounts; Zelle never is), not already linked, not marked
`not_transfer`, and not `transfer_manual`. Tiers in order:

1. `txn_id`: the same `transaction#` in two different accounts with opposite amounts.
2. `amount_date`: a `LOAN_PMT` naming "card ending in NNNN", or a card-autopay debit (names
   no card, so any credit account), ↔ a card `Payment` with the opposite amount within
   ±5 days, nearest first. An autopay that names a card goes to that card; one that fits
   payments on several cards is left unpaired for Review (BUG-0003). It can still link on
   a later rematch once another link has used one of its candidates, leaving one fit.
   2b: a transfer-like row naming a tracked `...NNNN` ↔ a
   transfer-like row in that account, opposite amount, ±3 days, refs and counterparties
   consistent.
3. `external`: `...NNNN` is an `external` account, giving a one-sided transfer.
4. `loan` (FEAT-0018): a money-out row on a non-liability account whose `normalized_key`
   starts with exactly one active (not archived) liability's `payment_match_key`, whether or
   not it looks transfer-like. It links to the loan's own row (opposite amount, ±5 days,
   nearest wins); with no such row yet, a one-sided link to the liability is made
   (`transfers.external_account_id` = the liability). When a later import brings the loan
   row, `upgrade_loan_links` completes the one-sided link into a pair. A key that fits two
   liabilities links nothing.
5. Everything else transfer-like is **unpaired** and listed in Review › Transfers with
   suggestions (opposite amount, other account, ±3 days). A pair the owner unlinked comes
   last and says so.

Unlinked pairs (`transfer_rejections`) and unlinked one-sided links to an external account
(`transfer_external_rejections`, 0009) are remembered, so the matcher never recreates them,
even after an import delete frees the rows.

Matching only adds links; it never removes one (the one change is the loan upgrade above;
the rematch count includes upgrades). Changing a loan's match key leaves existing links
in place; saving a key links every row it matches. Deleting a loan import deletes the
upgraded links to its rows along with them, including hand-made ones; key-matching payments
relink one-sided on the next match. Unlinking by hand marks both rows
`transfer_manual` so they're never auto-linked again, and "Not a transfer" sets
`not_transfer`. On real exports most transfers pair by `txn_id`; rows whose other side
predates the covering export stay unpaired.

### Labels and rules (M3, spec §6)

- **States:** `unprocessed` → `auto` (a rule set it) → `reviewed` (the owner set or
  confirmed it). Any payee, category or tag edit by the owner marks the row `reviewed`.
  Notes never change the state.
- **Rules own every non-reviewed row's labels.** `labels.service.apply_rules()`
  recomputes payee, category, tags and `rule_id` from scratch: the first enabled rule by
  `(priority, id)` wins, otherwise the row goes back to `unprocessed` with no labels.
  - It runs after every import commit, every rule create, update, delete, reorder or
    toggle, payee changes, and once at app startup. It takes about 50 ms on ~2.5k rows.
  - Editing or deleting a rule therefore never leaves stale labels.
  - `reviewed` rows are only touched when the owner ticks "overwrite reviewed" while
    saving a rule (`overwrite_reviewed`).
  - **Transfer rules** (FEAT-0023): a rule with `transfer_from_account_id` and/or
    `transfer_to_account_id` matches only rows that move money between those accounts
    (`transfers.service.transfer_ends()`): both sides of a linked transfer (the external or
    loan account stands in for a missing side), and unlinked rows whose description names
    another tracked account (`...8101`, direction from the sign). Its amount bounds compare
    the transfer's size (positive). Linking, unlinking, rematching and "not a transfer"
    re-run the rules. A row a transfer rule labelled leaves Transfers › Unpaired. The
    analytics are unchanged: transfers still don't count (or show as moved under a group).
  - Notes are never touched.
- **Matching** (`labels/rules.py`) is case-insensitive.
  - `match_field` is the normalized merchant key or the raw description (whitespace
    collapsed).
  - `match_op` is `contains`, `starts_with`, `equals` or `regex` (compiled and validated
    on save, at most 300 characters).
  - Optional conditions: account, bank type, signed amount range.
  - A payee's `default_category_id` fills the category when a rule sets only the payee.
- **Impact preview** (`POST /api/rules/preview`) buckets every row the rule matches:
  - new label (non-reviewed and this rule wins)
  - already same (reviewed, same label)
  - reviewed different (kept unless overwritten)
  - earlier rule wins
  - It also returns a sample with the matched span highlighted.
- **Review groups** are unprocessed rows that aren't in a transfer, grouped by
  `normalized_key`.
  - Variants (the raw description without dates, refs, phone numbers and order IDs)
    let the owner exclude a sub-merchant.
  - The suggestion is the most common reviewed (payee, category) for the same key.
  - Linked transfers count as processed and never appear in groups.
- **Undo:** `POST /api/labels` returns a `before` snapshot of every row (labels, state,
  rule, tags); `POST /api/labels/restore` puts it back exactly.
- **Rule suggestions** (FEAT-0010, `labels/suggest.py`): proposed `equals`/`starts_with`
  rules on the merchant key, recomputed on every read from the Review groups (transfer-like
  groups left out). Keys are grouped first: under a known merchant's prefix
  (`labels/merchants.py`, an editable starter list), then by a shared 2-word or 1-word
  (≥ 5 letters) prefix when there are ≥ 3 keys or ≥ 5 rows; a payment processor's tag
  (SQ, TST, PAYPAL …) doesn't count as a word. What's left gets an exact rule when you
  labelled the key alike at least twice, or when Chase files it under one mapped category.
  - A group's labels come from, strongest first: reviewed rows under it (≥ 2, never
    contradicting each other; a group whose rows disagree isn't proposed), an existing
    payee named by its leading words and that payee's usual category, the owner's mapping
    of Chase card categories (`bank_category_map`), then the starter list. Without a
    payee, one named after the merchant is created on accept.
  - Accept creates an ordinary rule after the others and applies it; undo deletes it and
    any payee the accept created that nothing else uses. Dismissals are stored.
  - Shown in Rules › Suggestions and, per group, in Review › Groups.

### Analytics (M4, spec §7)

- **Counted rows** are posted and not a side of a transfer. Every total covers exactly
  these rows. Transfers (outflow sides) and pending rows are reported separately as
  "excl." numbers.
- **Income vs spending:**
  - A row is income when its category's group has kind `income`.
  - It is spending when the group has kind `expense`, so a refund nets against its
    category.
  - Uncategorized rows go by sign.
  - Therefore `income + spending = net = Σ amount of counted rows` on every screen. The
    real-data test asserts it.
  - The Grid footer uses the same SQL (`analytics.service.kind_expr`).
- **Breakdown:** group → category → payee. The leaf is the payee, or the normalized
  merchant key when the row has no payee. Uncategorized is a top-level node with
  merchants directly under it. Each node carries the previous period's amount.
- **Frontend:**
  - ECharts (tree-shaken `echarts/core`, SVG renderer) with the Ledger theme copied from
    `docs/design/` to `src/lib/chartTheme.ts`. `components/EChart.tsx` re-inits on a
    theme change.
  - Option builders: `lib/charts.ts`.
  - Global Account and Range filters: `lib/filters.tsx`, kept in the URL and mirrored to
    localStorage.
  - Ranges and their comparison period: `lib/range.ts`. The filter bar's "vs previous
    period / vs a year earlier" choice (`cmp` in the URL, BUG-0005) picks one:
    - previous period: a month-aligned range compares with the same number of whole
      previous months;
    - a year earlier: the same whole months a year back (otherwise the same dates).

    The Dashboard compares this month with last month or the same month last year.
  - Import reminder: the Dashboard lists tracked accounts whose newest data is over 10
    days old (`lib/dashboard.ts` `staleAccounts`, from `/api/accounts/coverage`).
  - Every chart and table row drills down through `lib/drill.ts` to Review › Grid. The
    link carries `transfer=0&status=posted`, the dates, the clicked dimension and
    `from=<page>` (which shows a back link).

### Split transactions (FEAT-0007)

- **Line items.** `ledger/analytics/lines.py` `lines_select()` gives one line per part of
  a split charge, else one line per charge.
- **Readers on line items:** every category reader. That is `_counted` (summary, monthly,
  budgets, forecast band), the spending aggregates and trend, and the Grid's category,
  uncategorized and kind filters and footer. Under a category filter, a split charge is
  listed and only its matching parts count.
- **Readers per charge:** tags and payee totals, recurring, transfers and balances, since
  they belong to the whole charge.
- **Invariant:** Σ lines = Σ charges.
- **Split API:** `PUT/DELETE /api/transactions/{id}/splits` (`ledger/labels/splits.py`)
  validates the parts: at least two, they add up, the charge's sign, posted, not a
  transfer.
- **Guards:**
  - a category label on a split charge is 422;
  - rules skip split charges;
  - a split charge can't be linked as a transfer.
- **Grid:** S or "Split…" opens the dialog. Ctrl+Z restores the previous parts.

### Cash-flow forecast (FEAT-0009)

- **Recurring detection** also finds income (positive amounts, grouped apart from
  charges), including a `semimonthly` cadence (income only). The owner can edit any series
  (an exact amount or a range, cadence, next date) as overrides that survive re-detection,
  or add items by hand (`source = manual`). Totals keep charges and income apart.
- **`ledger/forecast/service.py`** returns today's balance of the scope's cash accounts
  (checking, savings, credit; equal to Balances) and dated entries over 30/60/90 days:
  - pending charges (one per account, tomorrow);
  - confirmed series expanded by cadence; an overdue occurrence lands tomorrow, flagged
    late;
  - money moved out of or into a group, from chain detection over its crossing
    transfers, computed on the fly. One account is treated as a group of one, so its
    own transfers (checking to savings, a loan payment) are projected too;
  - planned one-offs (`forecast_items`), for a group or All accounts (not one account).

  It also gives the everyday band: counted spending that is neither confirmed recurring
  nor moved, per day, over the last 90 days or fewer when the scope's data is younger
  (`band_days`). A detected series' range covers its charges since its latest price
  change.
- **Frontend:** `lib/forecast.ts` draws the expected, worst and best lines; the everyday
  band moves the expected line only. Items
  switch on and off without a round trip. Balances › Forecast shows the chart, the
  entries and planned items; the Dashboard shows the lowest point in 60 days.

### Loans (FEAT-0018, FEAT-0019, ADR 0007)

- A `liability` account is imported into like any other, but **every row on it is outside
  income, spending, budgets, recurring, Grid totals and review progress** (`analytics`,
  `recurring`, `labels` and the Grid exclude `kind = 'liability'`). The checking side of a
  linked payment is a transfer. Interest appears only on the loan page. Under an account
  group, a payment to a loan that is not a member counts as moved out.
- The checking side of a loan payment (`loan_payment_ids_select`: the money-out side of a
  transfer whose other side is a liability, or whose external account is one) stays in
  recurring detection and the forecast in every scope; under a group the forecast projects
  it once, as moved (`_recurring` skips series of crossing transfers).
- The `html_loan` parser reads a credit union's saved "Print Transactions" `.htm` page. It is
  not CSV, so it is detected from the content (`detect_text`: "Transaction History" and
  `tr class="rows"`), not by header. See `docs/IMPORT_FORMATS.md`.
- Match keys are normalized with `normalize_match_key` (`normalize_description` on the
  stripped, whitespace-collapsed key) both when `PATCH /api/accounts/{id}` stores them and
  in `GET /api/accounts/{id}/match-preview`, and again with the rows' keys when
  `NORMALIZER_VERSION` bumps (`labels/keys.py`). The preview counts
  `transfers.loan_key_rows`: the rows the `loan` tier would link (free, not split, not
  unlinked from this loan, the key fitting this loan alone) plus the rows already linked to
  it, so the count equals what saving links. Saving a key under 4 characters after
  normalizing is a 422; the preview shows 0.
- `GET /api/loans/{id}` (`loans/service.py`) returns the balance points, current and
  original amount, percent paid off, linked payments with their principal/interest parts,
  and totals. 404 for a non-liability account. Frontend: `pages/LoanPage.tsx` at
  `/loans/:accountId`, loan details and match key in `components/LoanDetails.tsx`.
- Student loans have no files: the owner types valuations (`PUT/DELETE
  /api/accounts/{id}/valuations`) and the `loan` tier links the checking payments.

### Account groups (FEAT-0016)

- **Scope:** every analytics reader takes a scope: All accounts, one account, or an
  account group (`group_id`). `ledger/analytics/scope.py` loads a group's member
  accounts; they may include external accounts.
- **Crossing transfers count:** under a group, a transfer side on a member account whose
  other side is outside the group (the counterpart's account, or the external account of
  a one-sided link) is a counted row. It is income if positive, spending if negative,
  never categorized, and labelled with the counterpart account.
  - `scope.crossing_select(members)` is the one SQL definition. `_counted`, spending and
    trend (a "Moved out of {group}" node), budgets, recurring totals, balances and the
    Grid list and totals all use it, so every drill reconciles.
  - Transfers between two members stay excluded, as before.
- **Unchanged scopes:** All accounts and single-account scopes behave exactly as before.
- **Union invariant:** Joint + Pat totals, with the transfers between them taken out,
  equal the totals of their union. Unit and real-data tests assert it.
- **Budgets:**
  - Budgets belong to a scope (`budgets.group_id`, null = All accounts).
  - A group can budget money moved out to one account (`moved_to_account_id`), e.g. an
    allowance.
- **Frontend:**
  - `lib/scope.ts` resolves the scope from the URL (`grp`, `acct`), falling back to the
    default group.
  - Pages wait for the groups to load before fetching.
  - Nav counts use the default group.

### Balances & net worth (M5, spec §7)

- `analytics/balances.py`. **Every posted row counts, transfers included** (a transfer
  moves money between balances and nets out of net worth). Pending rows are never in a
  balance, matching Chase's column; they are reported per account.
- **Bank accounts** (rows carry Chase's balance): a day's end-of-day balance is the
  previous end-of-day plus the day's sum when that is one of the day's balances (the
  import continuity rule). Otherwise it is the newest row's balance (latest import, then
  lowest `row_index`), so a gap resyncs on the bank's own figure.
- **Running accounts** (cards, or no balance data): `opening + Σ amounts to date −
  Σ amounts before the opening date`. The opening balance is signed (owed is negative)
  and is the balance at the start of `opening_balance_date`, or before the first row
  without a date.
- **Liability accounts** (`loan_series`): a loan's rows are payments, not a running sum, so
  each day with data ends at its newest row's balance column. With no rows the owner's
  valuations are the series. Net worth includes liabilities (owed is negative).
- Before its first row an account holds its pre-data balance, so net worth doesn't jump
  when an account's data begins (a new account's is 0).
- **Net worth** = Σ non-external accounts (archived included). External accounts show
  sent / received through one-sided external transfers only.
- The API returns change points inside the range plus the carried value at its start and
  end. The real-data test compares every bank day with the CSV's own topmost balance for
  that day.
- **Frontend:** `pages/BalancesPage.tsx` (net-worth area, per-account step lines, account
  table with footer = net worth, external accounts), `lib/balances.ts`, and
  `balanceOption` in `lib/charts.ts`. The Dashboard shows a Net worth tile and a Balances
  panel.

### Budgets (M6, spec §7)

- `budgets` table: one amount per expense category and month (`YYYY-MM`), ≥ 0; 0 is a
  real "don't spend here" budget. Income categories are rejected (they never have
  spending rows).
- **Actual = the Spending view's figure:** counted spending rows in the category for the
  month (refunds reduce it), via the same `analytics.service._counted` rows. Tests and the
  real-data test compare them.
- The month view lists budgeted categories plus categories that spent without a budget
  (`unbudgeted`); others are omitted. Totals: spent in budgets + unbudgeted +
  Uncategorized = total spending. States: under, warn (≥ 85%), over.
- Copy last month adds the previous month's budgets to categories without one; it never
  overwrites. History: Σ budgets vs spending in the categories budgeted that month, or one
  category's budget vs spending.
- **Frontend:** `pages/BudgetsPage.tsx` (month picker in `?month=`, Account filter only),
  `components/BudgetBar.tsx` + `lib/budgets.ts` (DESIGN §5: pace tick, rescale and hatch
  when over), `budgetHistoryOption`. Dashboard Budgets panel (top 5 by % used); the nav
  shows "n over" for the current month, refreshed on `ledger:budgets-changed`.

### Recurring (M7, spec §7)

- Reads posted, non-transfer rows with amount < 0. Groups by payee, or by merchant key
  when a row has no payee.
- **Detection** (`recurring/detect.py`, pure):
  - Walks back from a group's latest charge. Each earlier charge must be one cadence
    period before (monthly may skip one) and within ±15% of its later neighbour.
  - A series needs at least 3 charges and must pass the regularity check: ≥ 50% of the
    group's rows over its span (≥ 80% when amounts vary by more than 5%).
  - The search repeats, so one merchant can hold several series (e.g. two pledges).
  - Windows: weekly 6–8, biweekly 13–15, monthly 27–34, quarterly 85–97, yearly 360–370.
  - Tuned on the owner's data.
- **Re-detection** (`recurring/service.py`) runs after an import commit, after an import
  delete, at startup and from Re-detect.
  - A found series is matched to a stored one by shared members, else by key, cadence
    and amount; a match keeps its state, so dismissed series never come back.
  - Unmatched `detected` series are deleted.
- **Flags** are measured against the newest posted date of the series' account (the
  data horizon), not today:
  - late n d
  - missed: more than 1.5× the cadence since the last charge
  - ended: more than 3× the cadence; not late and not on the Dashboard
  - price change: only after a steady price
- **Amounts:** expected = latest charge, typical = median, annual = expected × periods
  per year. Totals cover confirmed series only.
- **Frontend:**
  - `pages/RecurringPage.tsx`: J/K select, Y confirm, N dismiss, ↵ shows the charges,
    with a link to the Grid via `recurring_series_id`.
  - `lib/recurring.ts`.
  - Dashboard: Recurring · next 14 days. Nav: "n late".

### Operations (M8, spec §8)

- **Backups.** `ops/backup.py`:
  - `backup(settings, engine, reason)` writes `VACUUM INTO` (consistent while the app
    runs), checks it with `PRAGMA integrity_check`, copies it to the NAS folder (`/backup`
    when mounted, or `LEDGER_BACKUP_COPY_DIR`), then prunes both places.
  - Retention: `BACKUP_KEEP` nightly and as many manual copies; `pre-*` safety copies
    90 days.
  - Names: `ledger-YYYYMMDD-HHMMSS-ffffff-<reason>.db`. Files with other names in the
    folder are ignored and never pruned.
- **When backups run:**
  - Nightly, from a task in the app lifespan at `BACKUP_HOUR` local time, catching up
    after downtime.
  - Before every migration: `migrations.migrate()`, used by `serve.py` and `dev.py serve`.
  - Before an import delete.
  - On demand from Settings › Data & backups.
- **Export:** `GET /api/export` returns a zip with one CSV per table plus
  `manifest.json` (schema version, row counts).
- **Restore** is manual by design (docs/OPERATIONS.md "Backup and restore"):
  - Stop the container.
  - Move `ledger.db` and its `-wal`/`-shm` files aside, copy a backup in, start.
  - An older backup migrates forward after its own pre-migration backup.
  - Tested by `tests/test_restore.py` and by a drill with the real image (CHORE-0001).
- **Logs:** one JSON object per line on stdout (`logs.py`), uvicorn included. Field names
  passed as `extra=` must not shadow LogRecord attributes such as `created`; the drill
  caught that crash.

### Import robustness (BUG-0001, BUG-0002, FEAT-0011)

- **Serialized writes:** `ingest.WRITE_LOCK` serializes import writes (`commit_staged`,
  `delete_import`), planning included, so overlapping files committed at once can't
  both insert their overlap. The app runs one uvicorn worker; more processes would need
  `BEGIN IMMEDIATE`.
- **Failures:**
  - A failed commit only removes the archived file it created itself.
  - A duplicate-file `IntegrityError` reads "already imported".
  - In a batch, an unexpected error fails only its own item.
- **Balance continuity check:** when no previous day confirms the end-of-day balance,
  it takes the balance no other same-day row starts from (the chain end, as in
  `analytics/balances.py`). It never compares `row_index` across imports.
- **Preview `notices`:** a card layout into a bank account (or the reverse), a filename
  last4 that differs from the chosen account, and pending rows this file will flag as
  never posted.
- **Coverage `next_export_from`:** the last covered day minus 7, so late postings are
  caught.

## 4. API surface

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | `{status, version, schema_version}` |
| GET | `/api/accounts` | List accounts (by last4) |
| POST | `/api/accounts` | Create (409 on duplicate last4) |
| PATCH | `/api/accounts/{id}` | Update name, kind, opening balance, archived; for liabilities also subtype, original amount, start date, rate and match key |
| GET | `/api/accounts/{id}/match-preview` | `key` → how many rows that payment match key would link |
| GET / PUT | `/api/accounts/{id}/valuations` | A liability's typed balances; PUT `{as_of, value_cents, note}` |
| DELETE | `/api/accounts/{id}/valuations/{as_of}` | Remove one valuation |
| GET | `/api/loans/{id}` | Loan progress: balance points, % paid off, linked payments, principal/interest parts |
| POST | `/api/imports/preview` | Multipart `files` → per-file preview with token |
| POST | `/api/imports/repreview` | `{token, account_id}` → preview for a chosen account |
| POST | `/api/imports/commit` | `{items: [{token, account_id}]}` → per-item result |
| GET | `/api/imports` | Upload history, newest first |
| GET | `/api/imports/{id}/file` | Download the archived original |
| DELETE | `/api/imports/{id}` | Delete an import and its rows (backup first; 409 while a newer overlapping import exists) |
| GET | `/api/transfers?method=` | Linked transfers with both sides, newest first |
| GET | `/api/transfers/summary` | `{linked, unpaired, before_history}`: counts (nav badge), and per tracked account the unpaired rows that name it (`...8101`) but predate its first row (FEAT-0022) |
| GET | `/api/transfers/unpaired` | Unpaired transfer-like rows with ranked suggestions (rows a transfer rule labelled are left out) |
| GET | `/api/transfers/patterns` | Repeating transfers `{from_account_id, to_account_id, amount_cents, count, last_date, rule_id}`, most frequent first (FEAT-0023) |
| POST | `/api/transfers` | Manual link: `{txn_id, counterpart_id}` or `{txn_id, external_account_id}` |
| DELETE | `/api/transfers/{id}` | Unlink (both rows become manual) |
| POST | `/api/transfers/rematch` | Re-run matching, returns `{created}` |
| PUT | `/api/transactions/{id}/not-transfer` | `{value}`: dismiss or restore a transfer-like row |
| GET | `/api/transactions` | Grid: filters `account_id, start, end, q` (description, note, payee), `status, label_state, category_id, uncategorized, payee_id, tag_id, amount_min, amount_max, normalized_key, transfer`; `sort` (date, amount, description, payee) + `dir`; paging; `totals` over the filtered set (income/spending exclude transfers and pending) |
| PUT | `/api/transactions/{id}/note` | `{note}` (never changes label state) |
| POST | `/api/labels` | Bulk label `{ids, payee_id?, category_id?, add_tag_ids, remove_tag_ids, state?}` → `{before}` |
| POST | `/api/labels/restore` | Undo: `{before}` |
| GET/POST/PATCH/DELETE | `/api/payees`, `/api/tags` | CRUD with usage counts (409 on duplicate name) |
| GET | `/api/categories` | Category groups with their categories (incl. archived) and usage |
| POST/PATCH | `/api/category-groups`, `/api/categories` | Create, rename, move, archive (categories are never deleted) |
| GET | `/api/review/groups` | Unprocessed merchant groups with variants and suggestion (`consistent` when every labelled reviewed row of the key has that label and none is split); rows waiting in Transfers › Unpaired are left out (FEAT-0022) |
| POST | `/api/review/known/apply` | `{keys}`: "Seen before" (FEAT-0022). Per key with a consistent history and unprocessed rows, add a rule `normalized_key equals key` setting that label (after every other rule), then apply → `{rule_ids, changed, skipped}` |
| POST | `/api/review/known/undo` | `{rule_ids}`: delete those rules and re-apply |
| GET | `/api/review/pending` | Pending rows a newer import proved never posted (`pending_unmatched`, not dismissed), with age |
| POST | `/api/review/pending/dismiss`, `/restore`, `/keep` | `{ids}`: soft-dismiss (hidden everywhere, undoable), undo, or keep waiting (clears the flag until the next import) |
| GET | `/api/review/progress` | `total, reviewed, auto, unprocessed, transfers, processed`, overall and per account; `in_groups`: the rows Groups lists (FEAT-0022) |
| GET/POST/PATCH/DELETE | `/api/rules` | Rules in priority order with `match_count`, `last_matched`; create/update take `overwrite_reviewed` and re-apply |
| PUT | `/api/rules/order` | `{ids}`: every rule once, sets priorities 1..n |
| POST | `/api/rules/preview` | Impact of a draft rule (`rule_id` previews an edit) |
| POST | `/api/rules/apply` | Re-run all rules → `{changed}` |
| GET | `/api/rules/suggestions` | Proposed rules, most unprocessed rows first (FEAT-0010) |
| POST | `/api/rules/suggestions/accept` | Create and apply one → `{rule_id, created_payee_id, changed}` |
| POST | `/api/rules/suggestions/undo` | Delete that rule (and the payee it created, if unused) |
| POST/DELETE | `/api/rules/suggestions/dismiss`, `/dismissed` | Hide one for good; bring all back |
| GET/PUT | `/api/bank-categories` | Chase card categories with row counts and the owner's mapping |
| GET | `/api/analytics/summary` | `start, end, account_id` → income, spending, net, savings rate, uncategorized, transfers/pending excluded |
| GET | `/api/analytics/monthly` | Same filters → one entry per calendar month (gaps filled) |
| GET | `/api/analytics/spending` | Same filters + `prev_start, prev_end, top` → group/category/payee tree with previous amounts, top payees + Other, tags |
| GET | `/api/analytics/trend` | Same filters → spending per month per category group |
| GET | `/api/budgets` | `month, account_id` → rows (budget, spent, state), totals, over count, copy preview |
| PUT / DELETE | `/api/budgets/{month}/{category_id}` | Set (`{amount_cents}`) or remove a budget |
| POST | `/api/budgets/{month}/copy-previous` | Copy last month's budgets where none exist → `{copied}` |
| GET | `/api/budgets/history` | `end_month, months, account_id, category_id` → budget vs actual per month |
| GET | `/api/backups` | Backup list (name, created, reason, kind, size), retention, last nightly, NAS folder |
| POST | `/api/backups` | Backup now (verified, copied to the NAS folder, pruned) |
| GET | `/api/backups/{name}` | Download one backup (only names from the list) |
| GET | `/api/export` | Zip: one CSV per table + manifest.json |
| GET | `/api/recurring` | Series with flags, confirmed monthly/annual totals, counts, late count |
| GET | `/api/recurring/{id}` | One series plus its member transactions |
| POST | `/api/recurring/{id}/state` | `{state}`: detected / confirmed / dismissed |
| POST | `/api/recurring/detect` | Re-run detection → `{created, updated, removed}` |
| GET | `/api/analytics/balances` | Same filters → per-account end-of-day series (bank or running sum), opening/start/end/pending, net worth series, external sent/received |

The OpenAPI schema is at `/docs` (Swagger UI) and `/openapi.json`. The frontend client is
generated from it (`scripts/dev.py openapi`).

## 5. Frontend (`frontend/`)

- **Stack:** React 19 + TypeScript (Vite), react-router, openapi-fetch. Vitest for unit
  tests, ESLint (typescript-eslint, react-hooks). ECharts arrives in M4.
- **API client:** `src/api/schema.d.ts` is generated from FastAPI's OpenAPI schema by
  `scripts/dev.py openapi` (`openapi-typescript --default-non-nullable false`). Never edit it
  by hand. `src/api/client.ts` exports the typed `api` client, entity type aliases and
  `errorText()`.
- **Pages:**
  - Imports.
  - Review (`/review`): progress header plus three tabs.
    - **Groups:** merchant groups, the payee, category and tag comboboxes, variants, and
      `Label` / `Label + save as rule`. Keys: J/K, P/C/T, ↵, ⌘↵, ⌘Z. Above them, a
      "Seen before" step (FEAT-0022) lists merchants labelled one way before and labels
      them all with a rule each; unpaired transfers are left to Transfers, with a callout
      saying why they can't pair when their other account's history starts later.
    - **Grid:** URL-backed filters, sort, selection and a bulk bar, inline cell edit, notes,
      and a reconciling footer. Keys: ↑↓, x, ⇧↑↓, ⌘A, P/C/T, N, E, ⌘Z. `/transactions`
      redirects here.
    - **Transfers:** M2.
  - Rules (ordered list, editor with live impact).
  - Settings: Accounts, and Categories & tags.
- **Shared label UI:**
  - `components/Combobox.tsx`: prefix match on both levels, ranked by usage, with a
    `+ Create` row that is never auto-selected.
  - `components/LabelPickers.tsx`.
  - `lib/labelStore.ts`: payees, categories and tags shared by every picker.
  - `components/RuleEditor.tsx`: used by the Save as rule dialog and the Rules page.
- **Layout:** `src/App.tsx` holds the shell (216px nav plus routes). `src/components/Page.tsx`
  is the topbar and content frame, and `src/pages/*Page.tsx` holds one file per route.
- **Styling:** `src/styles/tokens.css` is a copy of `docs/design/tokens.css` (Claude
  Design v0.3, direction 1b). `src/styles/app.css` holds the shell, controls, data grid and
  badges built from those tokens. The theme is `<html data-theme>`, set by `src/lib/theme.ts`
  (system default, persisted choice). Never hard-code colors or sizes that a token carries.
- **Money:** `src/lib/money.ts` follows DESIGN.md §3. Tables use `formatCents` (U+2212 minus,
  explicit `+`, no `$`), hero values use `formatUsd`, and `parseDollarsToCents` accepts both
  forms back.
- **Dev:** `npm --prefix frontend run dev` serves on :5173 and proxies `/api` to :8000.

## 6. Testing

- `backend/tests/`: pytest. Fixtures in `tests/fixtures/` are **synthetic** copies of the
  Chase layouts (with CRLF, trailing commas and pending rows). Real exports never enter git.
- API tests use a temp data dir per test (`settings` fixture) with migrations applied.
- `test_models.py::test_migrations_match_models` fails if a model change lacks a migration.
- The owner also runs an opt-in test against their real exports (`LEDGER_REAL_DATA_DIR`);
  it is kept out of git along with the exports.
- `scripts/dev.py check` runs ruff, ruff format, mypy, pytest and the frontend checks.
