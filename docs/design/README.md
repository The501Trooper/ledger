# Ledger — design

Output of the Claude Design session for TASK-0003 (milestone D). Frontend work implements against these files.

**Chosen direction: 1b, "dense dev tool".** Flat panels, hairline rules, 12px mono figures and a 216px nav. Type (Barlow Condensed / Barlow) and the steel accent come from the Industry design system. IBM Plex Mono carries every number. Dark (steel on graphite) is the default, and light is also first-class.

| File | What it is |
| --- | --- |
| `DESIGN.md` | Principles, token reference, component rules, chart rules, keyboard map, and a spec for every screen. **Read this first.** |
| `tokens.css` | The CSS variables, both themes, plus `.money`, `.panel`, `.panel-head`, `.panel-foot`, `.panel-title` and `.kbd`. Drop it into `frontend/src/styles/` and set `<html data-theme="dark\|light">`. |
| `ledger-echarts-theme.ts` | ES module: `registerLedgerThemes(echarts)`, `money()`, `compact()`, `uncategorized(t)` decal, and the raw theme tokens `T`. |
| `ledger-echarts-theme.js` | The same as an IIFE (`window.LedgerCharts`), used by the HTML references. |
| `references/Ledger Design System.html` | The design system rendered: tokens, components, charts in both themes. Self-contained, opens offline. |
| `references/Ledger Screens.html` | Dashboard 1b (chosen) and 1a (rejected, kept for contrast), Review › Groups, Save-as-rule dialog, Review › Grid. |
| `references/Ledger Workflow Screens.html` | Imports (staging, preview, coverage, history), Review › Transfers, Review › Pending, Rules (list + editor), Settings. |
| `references/Ledger Analytics Screens.html` | Spending, Cash flow, Balances & net worth, Budgets, Recurring. |

Each reference is self-contained and opens offline. Each one has a Theme tweak (dark/light) when opened in the design tool. In a browser, the theme is fixed to dark.

## Status

All screens in the brief have a mockup and a written spec in `DESIGN.md` §8. Where a mockup and the spec disagree, the spec wins.

The references use generic placeholder merchants and fictional amounts. The numbers reconcile across screens: Dashboard ↔ Budgets ↔ Spending, and Balances ↔ Cash flow. They use a few in-browser chart helpers that are not part of the implementation.
