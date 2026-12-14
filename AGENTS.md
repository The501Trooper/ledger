# AGENTS.md: Ledger

Ledger is a personal, LAN-only finance app. It imports Chase CSV exports into a permanent
history, lets the owner label transactions (payee, category, tags, notes), and provides
charts, budgets and recurring-charge tracking. One user, no auth, one Docker container.

**Read first:** `docs/ARCHITECTURE.md`, then the issue you are working on in `docs/issues/`.
If `AGENTS.local.md` exists, read it too: the owner's machine-specific notes (not in git).
The original design spec and milestone plans (`docs/superpowers/`) exist only in the
owner's checkout; issues still cite them by section.

## Layout
- `backend/ledger/`: FastAPI app. `importers/` (pure CSV parsers), `ingest/` (planner = pure
  dedupe/reconcile logic; service = persistence), `api/` (thin HTTP layer), `ops/` (backups).
- `backend/alembic/`: migrations. Every schema change needs a migration; the drift test fails
  otherwise.
- `frontend/src/`: React + TS. `api/schema.d.ts` is generated; never edit it.
- `docs/`: architecture, data model, import formats, ADRs, roadmap, issues.
- `data/` (gitignored): `ledger.db`, `uploads/` archive, `staging/`, `backups/`.

## Commands (no `make` on this host)
```
python -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -e "backend[dev]"
npm --prefix frontend install
backend/.venv/Scripts/python scripts/dev.py check     # lint + types + all tests
backend/.venv/Scripts/python scripts/dev.py serve     # API on :8000 (dev DB in ./data-dev; ./data is the live DB)
npm --prefix frontend run dev                         # UI on :5173, proxies /api to :8000
backend/.venv/Scripts/python scripts/dev.py openapi   # after any API change
backend/.venv/Scripts/python scripts/dev.py issues    # after touching docs/issues
docker compose up -d --build                          # production-like, http://localhost:3050
```

## Invariants (do not break)
1. Money is integer cents. Dates are ISO dates.
2. Raw bank columns on `transactions` are immutable after insert, except pending
   reconciliation in `ingest/` (spec §5 step 5).
3. Rules never modify `reviewed` transactions and never write `note` (from M3).
4. Transfers are excluded from income and expense in every analytic (from M2).
5. Real bank exports never enter git. Tests use synthetic fixtures in `backend/tests/fixtures/`.
6. Import is never blocked on labeling. Unmatched rows are simply `unprocessed`.

## Definition of done
- `scripts/dev.py check` passes.
- Docs touched by the change are updated (ARCHITECTURE, DATA_MODEL, IMPORT_FORMATS, README, OPERATIONS).
- The issue file's `status`/`updated` is updated, `scripts/dev.py issues` is re-run, and
  `docs/ROADMAP.md` reflects the milestone state.
- `CHANGELOG.md` has an entry under `## [Unreleased]`.
- The commit message references the issue ID (e.g. `feat(import): … (TASK-0002)`).

## Tracking work
New bug/feature/task/chore: copy `docs/issues/_TEMPLATE.md` to `<TYPE>-<next NNNN>.md`
(TYPE ∈ BUG, FEAT, TASK, CHORE; numbering is per type) and fill in the frontmatter. Then run
`scripts/dev.py issues`. Significant design decisions get an ADR in `docs/DECISIONS/`.

## Never commit
Real bank exports, `.env`, `data/`, and anything that names the owner's accounts, hosts or
paths. Tests and docs use invented account numbers (e.g. 8101) and synthetic fixtures.
