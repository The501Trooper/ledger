# Ledger

**A self-hosted personal finance app for Chase bank exports.** Drop in the CSV files
you download from Chase, and Ledger keeps a permanent, de-duplicated history. It helps
you label every transaction and shows you where the money goes. It runs in one Docker
container on your own network, with no accounts, no cloud and no subscription.

![Dashboard](docs/screenshots/dashboard.png)

> Screenshots show invented demo data (see [Try it with demo data](#try-it-with-demo-data)).

## Features

- **Import that never double-counts.** Re-uploading overlapping exports adds only the new
  rows. Pending charges are reconciled when they post. Original files are archived.
- **Fast labelling.** Review groups unlabelled transactions by merchant, so one decision
  labels dozens of rows. Rules label future imports automatically. Rule suggestions
  come from your history, a built-in list of common merchants, and Chase's own
  categories. A "Seen before" step catches merchants you've already sorted.
- **Transfers handled properly.** Moves between your own accounts are paired, including
  card autopays, and kept out of income and spending. Repeating transfers, like a monthly
  allowance, can be given a label of their own.
- **Analytics.** Dashboard, spending breakdown (treemap, by month, by payee), cash flow
  and savings rate, comparisons against the previous period or a year earlier.
- **Budgets** per category and month, with history.
- **Recurring charges** detected automatically: subscriptions, bills, paychecks, and
  missed or changed amounts.
- **Balances and net worth** per account, plus a **cash-flow forecast** of the lowest
  point ahead.
- **Account groups** (e.g. *Joint* vs. personal accounts) scope every report. Money
  crossing the group's boundary counts as income or spending.
- **Split transactions**, tags, notes, and a keyboard-driven grid for bulk edits.
- **Loans:** liability accounts with principal/interest history and payments linked from
  checking.
- **Safe by default:** nightly verified backups, a backup before every upgrade, an
  optional NAS copy, and a full CSV export, so your data is never locked in.

## Screenshots

| | |
|---|---|
| **Spending:** breakdown by group, category and payee | **Review › Groups:** label a whole merchant at once |
| ![Spending](docs/screenshots/spending.png) | ![Review groups](docs/screenshots/review-groups.png) |
| **Grid:** every transaction, filter and bulk edit | **Transfers:** paired automatically, label repeating ones |
| ![Grid](docs/screenshots/review-grid.png) | ![Transfers](docs/screenshots/review-transfers.png) |
| **Budgets:** per category and month | **Balances:** per account and net worth |
| ![Budgets](docs/screenshots/budgets.png) | ![Balances](docs/screenshots/balances.png) |

## Quick start

You need [Docker](https://docs.docker.com/get-docker/) with Compose.

```sh
git clone https://github.com/The501Trooper/ledger.git
cd ledger
cp .env.example .env          # Windows: copy .env.example .env
docker compose up -d --build
```

Open `http://localhost:3050` (or `http://<server-ip>:3050` from another device). To use
a different port, set `LEDGER_PORT` in `.env`.

### Getting your data in

1. In Chase online banking, open an account's activity and choose **Download account
   activity** → **CSV**. Do this for each checking, savings and credit card account.
   Files are named like `Chase1234_Activity_20261214.csv`, where 1234 is the last four
   digits Ledger uses to match the account.
2. In Ledger, go to **Imports** and drop all the files in at once. For a new account,
   click **Create ··1234** on its file, then **Commit**.
3. Go to **Review › Groups** and label your merchants. Accept rule suggestions so the next
   import labels itself.

Import again whenever you like. Overlapping date ranges are fine.

### Try it with demo data

`scripts/demo_data.py` writes two years of invented exports for a made-up household
(checking, savings and a credit card). It only needs Python 3:

```sh
python scripts/demo_data.py demo-exports
```

Then drop the three files from `demo-exports/` into **Imports**. To load them into an
**empty** instance in one step, including rules and budgets, add
`--seed http://localhost:3050` (this needs the `httpx` package).

## Configuration

Set these in `.env`:

| Variable | Default | What it does |
|---|---|---|
| `LEDGER_PORT` | `3050` | Port the web UI is published on |
| `TZ` | `UTC` | Timezone for dates and the nightly backup |
| `BACKUP_HOUR` | `3` | Hour (local time) of the nightly backup |
| `BACKUP_KEEP` | `30` | Nightly and manual backups to keep |
| `COMPOSE_FILE`, `NAS_USER`, `NAS_PASSWORD`, `NAS_BACKUP_SHARE` | unset | Optional copy of every backup to a NAS share. See [Operations](docs/OPERATIONS.md) |

All data lives in `./data`: the SQLite database, the original uploaded files and the
backups.

## Upgrading, backups and restore

```sh
git pull
docker compose up -d --build   # migrations run on start, after an automatic backup
```

Backups run nightly and before every upgrade. You can also make one, download one or
export everything as CSV from **Settings › Data & backups**. The NAS copy and the
step-by-step restore are in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Security and privacy

- **No login.** Ledger is built for a trusted home network. **Don't expose it to the
  internet.** If you need remote access, put it behind a VPN (e.g. WireGuard or
  Tailscale) or an authenticating reverse proxy.
- Your data never leaves your machine: there's no telemetry and no external API. The
  only outside request is the UI's web fonts from Google Fonts.
- Bank exports and the database are in `./data`, which is excluded from git.

## Limitations

- Bank formats: **Chase** checking/savings and credit card CSVs, plus a credit-union
  style saved HTML loan history. Other banks need a new parser in
  `backend/ledger/importers/` (OFX is on the roadmap).
- Single user, US dollars, one household.
- Built for one family's needs and shared as-is, with no promise of support.

## Development

Stack: **FastAPI**, **SQLAlchemy/Alembic** and **SQLite** on the backend; **React**,
**TypeScript**, **Vite** and **ECharts** on the frontend. One container serves both.

```sh
python -m venv backend/.venv
backend/.venv/bin/pip install -e "backend[dev]"   # Windows: backend\.venv\Scripts\pip
npm --prefix frontend install
backend/.venv/bin/python scripts/dev.py check     # lint, types and all tests
backend/.venv/bin/python scripts/dev.py serve     # API on :8000 with a dev database
npm --prefix frontend run dev                     # UI on :5173
```

Start with [AGENTS.md](AGENTS.md) (conventions and invariants) and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The data model, import formats, design
decisions and the issue tracker are all in [docs/](docs/).

## License

[MIT](LICENSE)
