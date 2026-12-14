# Ledger design spec · v0.3 (direction 1b, dense)

Single-user, LAN-only personal finance. Desktop-first (≥1280px), usable down to 768px. Dark is the default theme and light is equally supported. All values below are tokens in `tokens.css`. Never hard-code a hex or px value that a token already carries.

---

## 1. Principles

1. **Numbers are the hero.** Money, dates and counts are IBM Plex Mono with tabular figures, right-aligned and decimal-aligned. Labels are condensed caps so the values get the width.
2. **Totals visibly reconcile.** Every table, list and chart breakdown has a footer that sums exactly what is shown. Breakdowns add up to their parent, and any remainder is named ("Other", "Uncategorized"), never dropped. Tiles that are derived show their formula (stat strip: `A`, `B`, `A + B`).
3. **Uncategorized is always on screen.** It has a fixed neutral color with a diagonal hatch in every chart, and a row in every breakdown. Default filters never hide it.
4. **Transfers are not spending.** Moves between your own accounts use `--transfer` (violet) and the `⇄` glyph, are unsigned, and get their own footer line marked "excl.". Income and spending totals never include them.
5. **Keyboard first.** Every list responds to ↑↓ (and J/K), every form to ⇥, and every action shows its key next to it. Prefer undo (a toast with ⌘Z) over confirming.
6. **Never color alone.** Signs (`−` `+` `⇄`), state glyphs (`○` `◐` `●` `◌`), hatching, direction (income above zero, expense below) and direct labels carry the meaning. Color reinforces it.
7. **Calm.** Flat panels and hairlines, with no decoration. Color is reserved for meaning. Motion is limited to opacity and a 4px translate, and numbers never animate.

## 2. Tokens (summary — `tokens.css` is canonical)

**Themes.** `[data-theme="dark"]` and `[data-theme="light"]` use the same variable names, so components never branch on the theme. Persist the user's choice and default to `prefers-color-scheme`.

**Color roles.**
- Surfaces: `--bg` (app ground) → `--surface-1` (panels, nav) → `--surface-2` (table header, inputs, hover) → `--surface-3` (popovers, dialogs, tooltips). Rules use `--border`, and controls plus table headers use `--border-strong`.
- Text: `--text` / `--text-2` / `--text-3`. All three meet 4.5:1 on `--bg` and `--surface-1` in both themes.
- Accent (steel): `--accent` for links, focus, selected nav and active tab; `--accent-fill` for the primary button; `--accent-subtle` for selected rows and active chips; `--accent-border`.
- Semantic, each with a `-subtle` fill:
  - `--positive`: income, net ≥ 0, reviewed.
  - `--negative`: expense, overspend, error.
  - `--warning`: unprocessed, gaps, late.
  - `--transfer`: own-account moves.
  - `--neutral`: pending, external.
- Categorical: `--chart-1 … --chart-12`, plus `--chart-uncategorized` (a hatch). Assign by rank, so the largest category gets chart-1. With more than 12, fold the rest into "Other" (chart-11). Semantic colors are never reused as categories.

**Type.** `--font-label` Barlow Condensed (titles, column headers, eyebrows), `--font-ui` Barlow (UI text), `--font-num` IBM Plex Mono (all numbers, dates, account suffixes, raw bank descriptions).

| Token | px / lh | Use |
| --- | --- | --- |
| `--text-3xl` | 34 / 38 | hero money |
| `--text-2xl` | 26 / 30 | stat tile values |
| `--text-xl` | 20 / 24 | dialog titles |
| `--text-lg` | 16–18 / 22 | page title in the topbar (condensed 600) |
| `--text-md` | 14 / 20 | dialog body, buttons |
| `--text-base` | 13 / 18 | UI body, nav, inputs |
| `--text-sm` | 12 / 16 | table cells (mono), meta |
| `--text-micro` | 11–12 / 14 | panel titles and column headers (condensed caps), axis labels, kbd hints |

**Spacing.** 4px base: `--space-0…9` = 2 4 6 8 12 16 20 24 32 48. Row height 32 (28 compact), control 28/32, topbar 44, tab/toolbar row 40, panel header 36, nav 216 (52 when collapsed), gutter between panels 12, page padding 16.

**Radii.**
- `xs 2` for bars.
- `sm 3` for chips, inputs, buttons and kbd.
- `md 4` for panels, popovers and tooltips.
- `lg 6` for dialogs.

**Elevation.** `--shadow-1` panel ring, `--shadow-2` popover, `--shadow-3` dialog. In dark, elevation is a lighter surface plus a ring, and shadows only add depth to overlays.

**Motion.** `--dur-instant 60` (hover, row focus), `--dur-fast 120` (menus, combobox), `--dur-base 180` (dialogs, toasts), `--dur-slow 260` (chart enter only). Easing is `--ease-out`. Everything goes to 0 under `prefers-reduced-motion`. Keyboard focus moving through a list never animates.

## 3. Money formatting

Use `money()` from `ledger-echarts-theme.ts`, or the same rules in `frontend/src/lib/money.ts`.

| Kind | Example | Rule |
| --- | --- | --- |
| Expense | `−1,234.56` | U+2212 minus, `--negative` |
| Income / refund | `+4,105.00` | explicit `+`, `--positive` |
| Own transfer | `⇄ 500.00` | unsigned, `--transfer`, excluded from totals |
| Pending | `−14.00` | `--text-3`, never counted in totals |
| Zero | `0.00` | `--text-3` |
| Balance (credit owed) | `−2,794.82` | balances are signed. Liabilities are negative |
| Compact (axes) | `4.3k`, `214k` | ≥1k: 1 decimal. ≥10k: 0 decimals |

- Always 2 decimals in tables and totals.
- `$` only on hero values and tooltips. Tables say `USD` once, in the column header.
- Dates: `10-07` within the current year, `2025-10-07` otherwise. Always mono.
- Accounts: `Checking ··4410`, abbreviated in tables as `CHK ··4410`, `SAV`, `CC`. External accounts get `↗`.
- Deltas: the arrow shows direction, and the color shows whether the change is good for you (spending ▲ = `--negative`). MTD compares to the same day-span of the previous month, and the tile shows that comparison value.

## 4. Layout grammar (direction 1b, dense)

- **Shell.**
  - Nav: 216px on `--surface-1` with a right rule. The topbar (44px, `--surface-1`) holds the page title (18px condensed 600), a mono context line ("Oct 2026 · MTD through 10-07 · day 9 of 31"), the global filters and one primary button.
  - Content: `--bg` with 16px padding, a **12-column grid** and 12px gaps.
- **Panels** (`.panel`): `--surface-1`, 1px `--border`, 4px radius.
  - Header (`.panel-head`, 36px): condensed caps title on the left, and a mono meta (`--text-3`) or a "Page →" link on the right.
  - Footer (`.panel-foot`): the reconciling sum.
  - No shadows. No nested panels: use rules and `--surface-2` bands inside instead.
- **Stat strip.** One panel split into 4 cells by 1px `--border` gaps (grid with `gap:1px; background:var(--border)`).
- **Nav.**
  - Each item is 28px, 13px Barlow. Right-aligned mono meta: a shortcut hint (`G D`) in `--text-3`, or a count (Review `1,314` in warning, Budgets `1 over` in negative, Recurring `2 late` in warning).
  - Active item: `--accent-subtle` fill with a 2px inset accent edge on the left.
  - Section headers are 11px condensed caps `--text-3`.
  - The nav footer shows the last import time and "5 of 5 accounts through 10-07" with a status dot.
- **Tabs.** A 40px row under the topbar. The active tab has a 2px accent underline (inset box-shadow) and a mono count after each label.
- **Workspaces** (Review, Rules, Imports, Settings) go full-bleed under the tabs: master list + detail split, or a single grid. No outer padding.
- **Callout strip.** For one actionable fact (unprocessed count on Dashboard): a full-width 44px row on the semantic `-subtle` fill, value in mono, link on the right.

## 5. Components

**App shell.** Nav plus content. Analytics pages show the global **Account** and **Range** filters in the page header. These filters persist across Spending, Cash flow, Balances and Budgets via URL query params mirrored to localStorage. A control shows a dot when it differs from the default. Below 1100px the nav collapses to a 52px rail (index + count) and the filters fold into "Filters · n".

**Data grid.**
- Header: sticky, `--surface-2`, condensed caps 12px, sort shown as `↓` / `↑` after the label. A column header can be clicked to sort, and ⇧-click adds a secondary sort.
- Row states:
  - hover: `--row-hover`
  - selected: `--row-selected`, checkbox filled with accent
  - focused: 1px inset `--row-focus` ring
  - editing cell: `--surface-3` with a 1px accent inset, combobox below
  - transfer: violet amount and a `⇄ Transfer` category
  - uncategorized: italic `--text-3` with a hatched swatch
  - pending: `--text-2` row, `◌ Pending` dashed badge, amount `--text-3`
- Footer: always visible and sums the filtered set: `n rows · m pending not counted | Income +… | Spending −… | Transfers ⇄ … excl. | Net …`. With a selection, a bulk bar above the table shows `n selected · sum`, then actions with keys, then Clear (esc).
- Keys: ↑↓ row · ←→ cell · ↵ edit · esc cancel · ⇥ commit + next cell · x toggle select · ⇧↑↓ extend · ⌘A select all filtered · P/C/T jump to the payee/category/tags editor · E mark reviewed · ⇧T mark transfer · ⌘Z undo.
- Virtualize past roughly 200 rows. Keep row height fixed so skeleton rows match.

**Filter bar.**
- Search (`/` focuses it), then chips. Each chip has three segments (field · operator · value), each clickable to edit, with `×` to remove.
- `+ Filter` (F) adds a chip. Backspace in an empty search removes the last chip.
- A right-aligned `212 of 2,554` count is always shown.
- A drill-down from a chart arrives as prefilled chips.

**Badges and chips.**
- Label state: `○ Unprocessed` (warning-subtle), `◐ Rule · R12` (accent-subtle, shows the rule id), `● Reviewed` (positive-subtle).
- Kind: `⇄ Transfer`, `◌ Pending` (dashed outline), `= Duplicate`, `↗ External`, `! Warning`.
- Tags: outline only, `#name`. Active filter tags use accent-subtle with `×`.

**Combobox (payee / category / tags).**
- Fuzzy prefix match on both levels (`Food › Groceries`), with the matched part in bold. Ranking is by usage count, shown on the right.
- The last row is always `+ Create "x" in [group ▾]` (⌘↵). It is never auto-selected.
- Footer hints: `↑↓ move · ↵ pick · ⇥ pick + next · esc`.
- Tags use multi mode: ↵ adds a chip and keeps the input open.

**Upload zone.**
- Idle: dashed `--border-strong`, "Drop Chase CSV exports here · or choose files · multiple OK".
- Drag-over: solid accent with accent-subtle fill, "Release to parse n files · nothing is written until you commit".
- Per-file progress shows a 4px bar with the filename in mono.

**Stat tiles.**
- One panel row of 4 cells.
- Each cell: a caps label, a `--text-2xl` mono value with an optional sparkline to its right, and a delta line `▲ 6.2% vs Sep 1–9 · −1,519.30`.

**Budget progress.**
- A 6px track with a 1px tick at today's pace (day/days-in-month).
- Colors: under 85% `--accent`, 85–100% `--warning`, over 100% `--negative`.
- When over, the track rescales to the amount spent. The budget portion is solid, the overage is hatched, and a 1px `--text` line marks the budget.
- Caption: `111% · over` on the left, `−48.20 over` / `435.70 left` on the right.

**Empty, loading and error.**
- Empty states state the fact plus the count ("All 2,554 are reviewed or labeled by a rule"), with one secondary action.
- Loading shows skeleton rows at the real row height, only after 200ms.
- Errors get a 2px inset negative edge, a one-line cause, the raw detail in mono on surface-2, and Retry plus a safe alternative ("Skip line and continue").

**Confirm dialog.**
- Only for actions that can't be undone, or that affect rows not on screen.
- Title as a question with the object named. Body states the counts and what is kept.
- Cancel (esc) on the left, then the destructive button in a `--negative` fill (⌘↵). Destructive is never the default ↵. Dialogs use `--surface-3`, `--shadow-3` and a 6px radius.

**Toasts.**
- Bottom-left, max 3 stacked, `--surface-3` with `--shadow-2`.
- Success closes after 6s and pauses on hover. Errors stay until dismissed and get a negative inset edge.
- Every bulk action offers Undo ⌘Z.

## 6. Charts (ECharts)

Call `registerLedgerThemes(echarts)` once, then `echarts.init(el, 'ledger-dark' | 'ledger-light', { renderer: 'svg' })`. Re-init when the theme changes. Use `animationDuration` 260 on first render only.

- **Axes.**
  - No ticks.
  - Category axis: line in `--chart-axis`.
  - Value axis: no line, 4 split lines in `--chart-grid`, labels mono 11px `--text-3` via `compact()`.
  - Net-worth and balance lines may use `scale: true`. Say so in the panel subtitle.
- **Bars.** Square corners, `barMaxWidth` 28. The current partial month gets the decal hatch at 45% opacity. A dashed `markLine` shows the average when it helps.
- **Stacked bar.** Ordered by size, largest at the bottom. Uncategorized is always on top with the `uncategorized(t)` decal. The legend sits top-left, in stack order, and is clickable to isolate a series.
- **Cash flow.** Income bars above zero (`--positive`), expenses as negative bars (`--negative`), and a net line in `--text` with dots. The tooltip adds savings rate.
- **Line / area.** 1.5–2px stroke, no symbols until hover, area fill at 12% of the line color.
- **Treemap.** Group → category, with `nodeClick: 'zoomToNode'` and a 20px upper label. The breadcrumb is rendered in our own UI above the chart, not ECharts'. Uncategorized is a top-level node with the decal.
- **Sparkline.** 28px tall, 1.25px stroke, last point marked, no axes, `silent`. Color comes from the semantic role.
- **Tooltip.** `--surface-3`, 1px border, 4px radius. Header: the period in mono `--text-3`. Rows: swatch · name · right-aligned mono value. Stacks end with a Total row that equals the bar. Footer: `Click → n transactions` in accent.
- **Drill-down.** Every data mark is `cursor: pointer` with series emphasis on hover. A click navigates to Review › Grid with chips for the clicked dimension (category or group, month, account), plus the global filters. The Grid's filter bar shows a "from Spending" back link.

## 7. Keyboard map (global)

`⌘K` command palette · `G D` Dashboard · `G R` Review · `G I` Imports · `G U` Rules · `G S` Spending · `G C` Cash flow · `G B` Balances · `G G` Budgets · `G E` Recurring · `G ,` Settings · `/` search · `F` add filter · `?` shortcut sheet · `⌘Z` undo.

## 8. Screens

### Dashboard (reference: 1b)
- Topbar: `Dashboard`, a context line, Accounts and Range filters, and `Import  G I` (primary).
- Row 1: stat strip.
  - Income MTD (+ sparkline).
  - Spending MTD (+ sparkline).
  - Net MTD (delta + savings rate).
  - Net worth (+ area sparkline, delta vs end of last month).
- Row 2: callout strip: `○ 1,314 unprocessed transactions · −24,180.33 not yet in a category`, the segmented progress bar, `1,240 / 2,554`, the biggest group, and `Review groups → G R`.
- Row 3 (4 + 4 + 4 columns):
  - **Spending by category · MTD.** Horizontal bars with Uncategorized hatched. The footer reconciles: `6 rows = Spending MTD −1,613.60`.
  - **Budgets · Oct.** Top 5 by % used. Footer: budgeted spend / total budget.
  - **Recurring · next 14 days.** Late first. Each row: date · name · flag badge · amount. Footer: the expected total.
- Row 4 (8 + 4):
  - **Cash flow · 12 months.**
  - **Balances.** Per account: name, type, sparkline, balance. Footer: `Net worth = sum`.

### Review (workspace; reference 1c/1d/1e)
- Header: title, the segmented progress bar, `1,240 / 2,554 processed`, and `● 690 ◐ 550 ○ 1,314`.
- Tabs with counts: Groups · Grid · Transfers · Pending.
- **Groups.**
  - Left list, 560px. Columns: Merchant group (mono, normalized prefix) with a hint line (suggested label in accent, `↗ external · transfer-like` in violet, `recurring pattern`) · Txns · USD · Span. Sort by Total ↓.
  - The list footer reconciles to the unprocessed total: `84 groups = all unprocessed · 1,314 · −24,180.33`.
  - Right detail:
    - Group name, then count · sum · date span · accounts.
    - Payee (P) · Category (C, combobox open) · Tags (T).
    - Buttons: `Label 84 ↵` (primary), `Label + save as rule ⌘↵`, `Mark as transfer ⇧T`, and a suggestion "From 12 reviewed: …".
    - **Description variants** with checkboxes (uncheck to exclude, e.g. `GROCERY MART FUEL #214`) and a footer `Labeling 80 of 84 · 4 left in group`.
    - A monthly bar chart, then the 4 latest transactions.
  - J/K moves between groups.
- **Save as rule (dialog).**
  - When: [field ▾] [op ▾ contains / starts with / regex] [pattern, mono, case-insensitive]. Optional chips: Account, Amount range, Type.
  - Set: Payee · Category · Tags.
  - Impact panel: `Affects 92 transactions · −6,604.18`, with filter pills (All · New label · Already same · Would change). Four mono counters: Unprocessed → ◐ · Reviewed, same label · Reviewed, different (kept) · Earlier rule wins.
  - Preview table with the matched substring highlighted (accent-subtle + underline). Conflicting rows get a warning-subtle fill.
  - Checkbox: "Also overwrite the n reviewed with different labels" (default off).
  - `Save rule · apply to 80 ⌘↵`. The new rule's priority is shown in the header.
- **Grid.**
  - Filter bar.
  - Bulk bar when there is a selection: `3 selected −224.59` · Payee P · Category C · Add tag T · Mark reviewed E · Mark transfer ⇧T · Save as rule… · Clear esc.
  - Columns: ☐ · Date · Account · Description (mono) · Payee · Category · Tags · Note · USD · Label.
  - Reconciling footer.
- **Transfers.**
  - Two-column pairing. Left: unpaired transfer-like rows. Right: suggested counterparts, ranked by |amount| equal, ±3 days and opposite sign, each with a match-confidence reason ("same amount, 1 day, CHK→SAV").
  - Actions: `Link L`, `Not a transfer N`, `Mark external ↗ X`.
  - A linked pairs list with Unlink.
  - The footer shows unpaired count and sum.
- **Pending.**
  - Pending rows older than 5 days that never posted. Columns: date, account, description, amount, age in days (warning > 7).
  - Actions: `Dismiss` (drops it from history, undoable) and `Keep waiting`.
  - Note: pending is never in totals.

### Imports
- **Upload zone** at the top (full width).
- **Preview, one panel per file.**
  - Header: filename (mono) · detected account · date range · row count.
  - Segmented counts as filter pills: New (positive) · Duplicate (neutral, `=`) · Pending → updated (accent) · Transfers matched (violet, `⇄`) · Warnings (negative, `!`).
  - A table of the selected bucket. Warnings show the CSV line number and raw text.
  - Footer: `Commit n new, m updated` (primary) · Discard file.
  - A global `Commit all` with a summary that sums across files.
- **Upload history.** Date · files · new · updated · duplicates · user note. Undo import is offered for the latest one.
- **Coverage timeline.** One row per tracked account, months on the x-axis (24 months). Filled segments show covered date ranges in `--accent`, gaps hatched in `--warning` with the gap dates on hover, and the last date as a mono label on the right. External accounts are not shown.

### Rules
- Ordered list as dense rows: drag handle `⋮⋮` · priority # (mono) · match summary (`description starts with "GROCERY MART #"` + chips) · → sets (payee · category swatch · tags) · matches (count) · last matched date · enabled toggle.
- Drag to reorder, or ⌥↑↓. On drop, a toast says "R12 moved above R7 · 3 transactions change label · Undo".
- **Editor** in a right split pane: the same form as Save as rule, plus a live preview table and an impact panel. Regex mode validates as you type and shows the error inline in mono.
- Rule labels never overwrite ● Reviewed rows unless explicitly allowed.

### Spending
- Filters: global Account and Range.
- **Breakdown panel**: treemap on the left, table on the right. Group → category → payee rows expand with ←→. Columns: name · this period · % of total · vs previous period (delta) · txns. The footer equals total spending, and Uncategorized is a row.
- **Monthly stacked trend** (12 months, by group).
- **Top payees** (top 15 plus "Other n" row, sum reconciles).
- **Month vs month table.** Rows are categories, columns are the selected month, the previous month, Δ and Δ%. Sorted by |Δ|.

### Cash flow
- Diverging bars (income above zero, expenses below) with a net line, plus a savings rate line on a 0–100% secondary axis.
- The table below is per month: Income · Expenses · Net · Savings rate · Transfers out (excl.).
- The stat strip shows totals for the range.

### Balances & net worth
- Net-worth area chart, wide.
- Per-account balance lines with a legend you can click to isolate an account.
- Account table: name · type · opening balance · current · Δ range · sparkline. The footer is net worth = sum.
- Credit card balances are negative.

### Budgets
- Month picker with ← → plus `Copy last month` (secondary, shows "copies 14 budgets · 2,070.00").
- Grouped list (group → category). Each row: progress bar, spent / budget (inline-editable, ↵ to save), left/over, and an unbudgeted-spend flag.
- Footer: total budgeted · total spent · unbudgeted spend · Uncategorized spend (always listed).

### Recurring
- Table: payee · cadence (weekly / monthly / annual, detected) · typical amount · annual cost · last date · next expected · flags (`▲ price change`, `! missed`, `late n d`) · state (Detected / Confirmed / Dismissed).
- Actions: Confirm (Y), Dismiss (N).
- Totals: monthly equivalent and annual cost for confirmed items only.
- Detected but unconfirmed items are listed first.

### Settings
- **Accounts.** Name · last 4 · type (checking, savings, credit, external) · opening balance (date + amount) · Tracked/External toggle · first/last data date. External accounts list where they appeared as transfer targets.
- **Categories.** Two-level tree (group → category), drag to reorder or reparent, color assignment from the palette (auto by rank, overridable), and usage counts. Delete requires reassigning or uncategorizing (the dialog shows the count).
- **Tags.** Name · usage count · rename · merge.
- **Appearance.** Theme (System / Dark / Light) and density (32 / 28 rows).
