# Roadmap

Source: spec §12. Status: ☐ not started · ◐ in progress · ☑ done. Issues: see `docs/issues/INDEX.md`.

| # | Milestone | Status | Issue | Exit criteria |
|---|---|---|---|---|
| M0 | Foundations | ☑ | TASK-0001 | `docker compose up` serves the UI at :3050; `scripts/dev.py check` green |
| M1 | Import & history | ☑ | TASK-0002 | All 5 real exports import; re-import creates 0 new rows; counts match files |
| D | UI design (Claude Design) | ◐ | TASK-0003 | Tokens + screen references in `docs/design/` (☑ v0.3); shell restyled (☑ M1 pages; later screens per milestone) |
| M2 | Transfers | ☑ | FEAT-0001 | ID pairs + card payments auto-link; unpaired listed |
| M3 | Labeling & rules | ☑ | FEAT-0002 | Backlog clearable by groups; new imports auto-label |
| M4 | Core analytics | ☑ | FEAT-0003 | Totals reconcile with raw sums excluding transfers |
| M5 | Balances & net worth | ☑ | FEAT-0004 | Bank balances match Chase's balance column |
| M6 | Budgets | ☑ | FEAT-0005 | Budget vs actual matches the Spending view |
| M7 | Recurring | ☑ | FEAT-0006 | Known subscriptions detected from real data |
| M8 | Ops hardening | ☑ | CHORE-0001 | Restore from backup tested |

Each milestone got its own plan (kept in the owner's notes, not in this repo).

After M8, work is tracked as backlog issues. Loan tracking (FEAT-0018, FEAT-0019) is done; asset accounts are FEAT-0020. The app icon set (FEAT-0021) is done. Rule suggestions (FEAT-0010) the Groups "Seen before" step (FEAT-0022) and transfer rules (FEAT-0023) are done.
