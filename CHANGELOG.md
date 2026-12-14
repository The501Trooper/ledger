# Changelog

All notable changes to this project. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]
### Added
- **README for new users** with screenshots (`docs/screenshots/`, invented data), and
  `scripts/demo_data.py`, which writes two years of made-up Chase exports and can seed an
  empty instance. Upgrade, backup, NAS and restore details moved to `docs/OPERATIONS.md`.
- **Transfer rules** (FEAT-0023, migration 0014): a rule can match transfers by the accounts
  they move money between ("From Checking to Pat - Checking, $100 → Allowance"). It labels
  both sides of each pair, and older unpaired rows that name the other account
  (`...8101`). Review › Transfers lists repeating transfers by accounts and amount with
  **Label…**, which opens the rule editor prefilled; the rule editor has From/To fields.
  Labelled unpaired rows leave the Unpaired queue. Reports are unchanged.
- **Review › Groups shows only what is left to sort** (FEAT-0022). A "Seen before" step
  lists merchants you have labelled one way before whose new rows came in unprocessed. One
  button labels them the same way and adds a rule per merchant, so later imports sort them
  on their own (Undo or Ctrl+Z removes the rules). A merchant labelled without a category
  starts unticked. Transfers that wait in Transfers › Unpaired no longer appear in Groups;
  a callout links there and says how many predate the other account's history. The Groups
  badges count only what Groups lists.
- **Rule suggestions** (FEAT-0010, migration 0013): Rules › Suggestions proposes rules that
  label many unprocessed rows at once, ranked by rows. They come from your own labels,
  merchants sharing a name, Chase's card categories (map each once, on the same page) and
  a starter list of common merchants. Accept creates and applies the rule (Undo or Ctrl+Z
  removes it, and any payee it created), Edit opens the rule editor, Dismiss hides one for
  good. Review › Groups shows a group's suggested rule with Accept, and after you label
  two or more rows by hand the toast offers "Make a rule for this merchant".

- **App icon** (FEAT-0021): favicon (SVG + ICO), Apple touch icon and a web manifest with
  standard and maskable icons, so tabs, bookmarks and home-screen shortcuts show the Ledger icon.
- **Loan tracking** (FEAT-0018, FEAT-0019, migration 0012, ADR 0007):
  - Settings › Accounts can add a loan (a `liability` account) with its original amount,
    start date, rate and a payment match key. The key shows how many rows it would link
    (rows the matcher skips, such as "not a transfer", split, hand-linked, unlinked from
    this loan or fitting a second loan's key, are not counted); saving it links every
    checking payment that starts with it. Student loans with no file take typed balances
    (valuations).
  - Import a credit union's saved "Print Transactions" page (`.htm`) into a loan. Each payment
    keeps its principal and interest split, and the balance comes from the file.
  - A loan page (`/loans/:id`, `GET /api/loans/{id}`) shows the balance coming down,
    percent paid off, linked payments and the principal/interest split. Balances and net
    worth include loan balances.
  - Rows on a loan are never income or spending and are not in budgets, recurring, Grid
    totals or review progress; interest shows on the loan page only.
  - A checking payment to a loan stays a recurring charge and in the cash forecast once
    it is linked (it is still not spending).
- **Split transactions** (FEAT-0007, migration 0011):
  - In Review › Grid, press S (or "Split…" in the category cell) to divide a charge into
    parts with their own amount, category and note.
  - Spending, Budgets, Cash flow and the Dashboard count each part. Drill-downs show only
    the matching parts in the footer.
  - Unsplit returns the charge to one category, and Ctrl+Z undoes a split.
- **Cash-flow forecast** (FEAT-0009, migration 0010):
  - Balances › Forecast projects the selected group's cash for 30/60/90 days. It shows the
    lowest point, expected and worst case, a best-to-worst band, items you can untick,
    planned one-offs and a warning level. The Dashboard gets a "Lowest in 60 days" tile.
  - Recurring now detects income, including semi-monthly pay.
  - Any series can be edited (an exact amount or a range, cadence, next date) and reset,
    and items can be added by hand.
- **Show accounts as** (sidebar): Name (default), Number or both, a shared setting. Pickers
  always show name and number; tight columns show the rest on hover.
- **Comparison choice** (BUG-0005): Dashboard and Spending compare with the previous period
  or the same period a year earlier, picked in the filter bar and remembered.
- **Import reminder**: the Dashboard flags tracked accounts with no new data for over 10
  days and links to Imports.
- **Account groups** (FEAT-0016, migration 0008):
  - Named sets of accounts (e.g. Joint, Pat, Sam), managed in Settings › Accounts, with
    one default.
  - Dashboard, Spending, Cash flow, Balances / net worth, Budgets and the recurring
    totals follow the selected group.
  - Money moved out of or into the group counts: spending "Moved out of Joint → Pat -
    Checking", or income. Transfers inside the group stay excluded.
  - Budgets belong to a group and can budget money moved out (allowances).
  - Every figure drills to a Grid whose footer matches it.
- **Delete a category group** (FEAT-0017): its rows become Uncategorized and go back to
  Review, keeping payee, tags and notes. Rules lose the category (one left with nothing
  to set is turned off) and its budgets are removed. The confirm shows every count.
- Keyboard and Grid extras (FEAT-0013):
  - **Keyboard:** Ctrl/⌘ K command palette (pages, Backup now, Export, Re-detect
    recurring, theme), G-key navigation (G D, G R, G I, G U, G S, G C, G B, G G, G E,
    G ,) and a ? shortcut sheet.
  - **Grid:** Ctrl+A selects every row matching the filters across pages, and ⇧-click on
    a column header adds a secondary sort.
  - **Rules:** drag to reorder, with a toast saying how many transactions change label,
    and Undo.
  - **Review › Groups:** the detail shows a monthly bar chart.
- **Imports** (FEAT-0011):
  - The preview warns when a file's layout or last4 doesn't match the chosen account,
    and about pending rows it will flag as never posted.
  - Batch totals say "up to" when files overlap.
  - Coverage suggests where the next export should start.
- Review › Pending (FEAT-0012):
  - Pending charges that a newer import proved never posted, with their age.
  - **Dismiss** hides a charge everywhere and can be undone. The charge comes back if
    it posts later.
  - **Keep waiting** hides it until the next import that still doesn't confirm it.
- Operations (CHORE-0001):
  - **Backups:** nightly backups (with catch-up), backups before every migration and
    before an import delete, and Backup now. All are verified copies with retention
    (`BACKUP_KEEP`) and an opt-in NAS copy.
  - **Settings › Data & backups:** the backup list with downloads, and an export zip of
    every table.
  - **Logs:** JSON lines on stdout.
  - **Restore:** documented in the README and tested end to end.
- Recurring charges (FEAT-0006):
  - Detection of weekly, biweekly, monthly, quarterly and annual series, after each
    import and at startup.
  - **Recurring** page: confirm (Y) or dismiss (N), price change / late / missed / ended
    flags, charges per series, and confirmed monthly and annual totals.
  - Dismissed series never come back.
  - Dashboard: Recurring · next 14 days. Nav: "n late".
- Budgets (FEAT-0005):
  - **Budgets** page: a monthly amount per category, progress bars with today's pace,
    over-budget flags, unbudgeted spending flagged, Copy last month (never overwrites),
    and 12-month budget vs actual.
  - Actuals are the Spending view's figures (refunds reduce them; transfers excluded).
  - Dashboard Budgets panel (top 5 by % used) and "n over" in the nav.
- Balances & net worth (FEAT-0004):
  - **Balances** page: net-worth chart, balance by account, and an account table
    (opening, current, change over the range, trend, pending) whose footer is net worth.
  - Bank balances are Chase's own end-of-day figures; cards are opening balance plus
    running sum (set the signed opening balance in Accounts; owed is negative).
  - External accounts show money sent and received, outside net worth.
  - Dashboard: Net worth tile (change since the end of last month) and a Balances panel.
- Analytics (FEAT-0003):
  - **Dashboard:** month-to-date stat strip with sparklines and deltas, unprocessed
    callout, spending by group, top payees, 12-month cash flow.
  - **Spending:** treemap, plus a group › category › payee table against the previous
    period, monthly trend, top payees, tags.
  - **Cash flow:** income vs spending bars with net and savings rate, monthly table.
  - Global Account and Range filters.
  - Every figure drills down to the matching rows in Review › Grid.
  - Totals always reconcile with the raw sums, excluding transfers and pending rows.
- Labeling and rules (FEAT-0002):
  - Labels: payees, categories (18 seeded starters, archivable), tags and notes.
  - Rules engine: first match by priority, over the merchant key or the raw
    description, with contains / starts with / equals / regex and account, type and
    amount conditions. Live impact preview. Rules re-apply on import, on any rule
    change and at startup. Seeded rules for payroll, interest and bank fees.
  - Review workspace: a progress header plus three tabs.
    - **Groups:** label a merchant group, exclude variants, "Label + save as rule".
    - **Grid:** filters, sort, multi-select bulk edit, notes, undo, and a reconciling
      footer.
    - **Transfers.**
  - Rules page, and Categories & tags settings. `/transactions` now opens Review › Grid.
- Transfers between own accounts (FEAT-0001): automatic matching on every import (shared
  `transaction#`, card payments incl. autopay, amount/date fallback, one-sided external),
  Review › Transfers page (unpaired + suggestions, link, unlink, not a transfer, mark
  external), transfer badges in Transactions, `transfers_matched` in import history.
- Repo docs, ADRs, issue tracking system and `scripts/dev.py` task runner (TASK-0001).
- Chase bank (checking/savings) and card CSV import: count-based dedupe, pending → posted
  reconciliation (exact and fuzzy, 7-day window), balance-continuity warnings (TASK-0002).
- Import preview/commit, upload history with original-file download, per-account coverage
  and gaps, delete import with automatic pre-delete backup (TASK-0002).
- Accounts (checking, savings, credit, external) and a filterable transactions list (TASK-0002).
- React UI styled with the Claude Design v0.3 tokens (dense, dark/light) (TASK-0001, TASK-0003).
- Docker packaging: single container, host port via `LEDGER_PORT` (default 3050) (TASK-0001).
### Fixed
- **Forecast** (BUG-0017): the everyday-spending band moves the expected line only. It
  averages over the days with data when there are fewer than 90. A single account's
  forecast includes its own scheduled transfers and leaves out group/All planned items.
  A recurring series' range drops prices from before its latest price change. The
  recurring Delete confirmation disarms when you click elsewhere.
- **Split transactions** (BUG-0018): a bulk category label skips split rows and says how
  many, instead of refusing the batch. Category usage counts include parts. Tag totals
  count a split charge by its lines, so a split refund lowers spending.
- **Minors round 5 (BUG-0015, BUG-0016):** an unlinked transfer to an external account is
  remembered (migration 0009). Suggestions put a pair you unlinked last and say so. An
  open-ended monthly range runs to today. Account groups can be reordered, and a failed
  groups load is flagged. The Grid's Transfer filter is locked while a group decides.
- **Minors round 4 (BUG-0003, BUG-0005, BUG-0014):**
  - **Transfers:** a pair you unlink is remembered (migration 0007), so deleting an
    import never re-links it. A card autopay prefers a card it names, and one that fits
    several cards is left for Review › Transfers.
  - **Spending:** sums run in SQL. The treemap zooms into a group with its own
    breadcrumb, and a refund-netted category takes no room.
  - **Dashboard:** 12-month averages count only months with data; the page rolls over
    at midnight. The Net tile, and Cash flow's Income, Spending and Net, open the Grid.
  - **Charts** aren't re-set when nothing in them changed.
  - **Recurring:** every reader refreshes after relabelling, with no double re-detect.
  - **Review › Pending:** restoring from Recently dismissed keeps an unrelated Undo.
- **Backend minors batch:**
  - **Spending:** no longer fails on very long histories (SQL variable limit).
  - **Undo:** works after the payee or category was deleted, and re-applies rules.
  - **Names:** blank names are rejected.
  - **Imports:** a deleted import frees its transfer partners to auto-link again.
    Upload names are made safe, and a failed archive copy leaves nothing behind. Files
    for external accounts are a preview error, and error text is short.
  - **Budgets:** months are validated exactly, the amount is capped, Copy and set can't
    collide, and refund-only categories aren't flagged.
  - **Review › Pending:** actions check row state; rule match counts ignore dismissed
    rows.
  - **Balances:** one-sided ranges are clamped, and the pending figure leaves out
    never-posted charges.
  - **Export and backups:** the export is one consistent snapshot, a prune error no
    longer fails a backup, and the logs have no colour codes.
  - **Recurring:** a pending charge isn't "late", and the billing day uses the later day
    on ties.
- **Imports** (BUG-0001):
  - Overlapping files committed at the same moment no longer insert their overlap twice.
  - A failed duplicate commit no longer deletes the other import's archived file.
  - One bad file no longer fails a whole batch.
  - Odd upload names (`..`) are handled.
- **Balance-gap warnings** (BUG-0002): no longer falsely raised when a day's rows come
  from two imports.
- `scripts/dev.py openapi` no longer opens the live `data/` database; it builds the
  schema on a throwaway folder.
- The Grid footer splits income and spending by category kind, like the analytics pages
  (refunds net against spending), and counts each transfer once (FEAT-0003).
- Merchant keys for descriptions that start with a domain (e.g. `STEAMGAMES.COM … WA`
  was keyed as `WA`). Stored keys are recomputed automatically on startup (FEAT-0002).
