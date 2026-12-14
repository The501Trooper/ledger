---
id: CHORE-0001
type: chore
title: "M8 Backups, export, restore, NAS copy"
status: done
priority: p2
milestone: M8
created: 2026-10-09
updated: 2026-10-09
links: []
---

## Context
See spec `docs/superpowers/specs/2026-10-09-ledger-design.md` §8.

## Acceptance criteria
- [x] Restore from backup tested
  - Automated: `tests/test_restore.py`.
  - Drill, 2026-10-09: the M8 image ran as a scratch container on port 3051 with a
    copy of the live data, using the restore procedure (now in docs/OPERATIONS.md).
    - **Backup now, then restore:** the account added after the backup was gone. 2,554
      transactions, 7 accounts and an all-time net of −610.71 matched the baseline.
    - **Restoring the schema-0004 backup taken before M7:** the backup
      `pre-migrate-0004-to-0005` was written, the database migrated to 0005, and
      2,554 transactions and 34 recurring series came back.
    - **Export zip:** 15 tables, schema 0005.
    - **Bug found and fixed:** the first drill run crashed at startup. A log field named
      `created` clashed with a LogRecord attribute. The regression test is
      `test_info_log_lines_build_at_info_level`.

## Notes / log
- 2026-10-09: created
- 2026-10-09: done on branch m8-ops; plan docs/superpowers/plans/2026-10-09-m8-ops.md
