# Ledger

Personal, LAN-only finance app: upload Chase CSV exports, keep the full history, label and
analyze spending. Loans (a lender's saved transaction page, or typed balances) are tracked
with a progress page. See `AGENTS.md` for development and `docs/` for design.

Built for one household's Chase accounts; it is shared as-is, with no support promised. MIT licensed (see `LICENSE`).

## Run
```
copy .env.example .env      # set LEDGER_PORT if 3050 is taken
docker compose up -d --build
```
Open `http://<host>:<LEDGER_PORT>`.

## Upgrade
`git pull` then `docker compose up -d --build`. Migrations run automatically on start.

## Backup and restore
Everything lives in `./data`: `ledger.db`, `uploads/` (original CSVs) and `backups/`.

### Backups
- **Automatic copies.** All of them are consistent copies made with `VACUUM INTO` and
  pass `PRAGMA integrity_check`:
  - **Nightly** at `BACKUP_HOUR` (default 03:00, local `TZ`). If the app was down at
    that hour, it catches up on the next start.
  - **Before every migration** (an upgrade).
  - **Before an import is deleted.**
- **Manual:** Settings › Data & backups › **Backup now**. The same page lists and
  downloads backups and makes an **export zip** (one CSV per table plus
  `manifest.json`), so the data is never locked in.
- **Retention:** `BACKUP_KEEP` (default 30) nightly copies and as many manual ones.
  Safety copies (`pre-migrate-…`, `pre-delete-import-…`) are kept 90 days. Only one
  pre-migration copy is made per day for the same upgrade, so a failing upgrade that
  restarts in a loop can't fill the disk.
- **File names:** `ledger-YYYYMMDD-HHMMSS-ffffff-<reason>.db`.
- **NAS copy** (opt-in). Every backup is also written to `/backup` when that is mounted,
  with the same retention. Docker Desktop on Windows can't mount a mapped drive such as
  `B:`, so pick one of these:
  1. **CIFS volume** (`compose.nas.yaml`; the app verifies each copy, catches up after an
     outage, prunes, and shows errors on Settings › Data & backups).
     - In `.env`, set `COMPOSE_FILE=compose.yaml;compose.nas.yaml` (`;` on Windows, `:`
       elsewhere), `NAS_USER`, `NAS_PASSWORD` and `NAS_BACKUP_SHARE`
       (e.g. `//nas.local/backups/ledger`).
     - The folder must already exist on the NAS.
     - Run `docker compose up -d`. Without `COMPOSE_FILE` the app runs without the copy,
       so a wrong password can't stop it starting.
     - Volume options are fixed when the volume is created. After changing the password
       or the folder, run `docker compose down` and `docker volume rm ledger_nas-backup`
       first.
  2. **Scheduled copy on the host** (no credentials in Docker). Add a daily task, for
     with Windows Task Scheduler, that runs:
     `robocopy <repo>\data\backups \\<nas>\<share>\ledger ledger-*.db /XO /R:2 /W:30`
     - Use the UNC path, not `B:`: a task that runs while you're logged off can't see
       mapped drives.
     - robocopy doesn't prune, so this folder keeps every copy; tidy it by hand now and
       then.

### Restore
Restore from any `data/backups/ledger-*.db` file, or from a downloaded or NAS copy.
1. `docker compose down`
2. Move the current database aside. Move the `-wal`/`-shm` files too, or SQLite would
   replay them onto the restored file:
   `mkdir data\before-restore-2026-10-09` (use today's date, so an earlier restore's
   folder is never in the way), then
   `move data\ledger.db* data\before-restore-2026-10-09\`
3. Copy the backup in as `data\ledger.db`:
   `copy data\backups\ledger-20261009-030000-000000-nightly.db data\ledger.db`
4. `docker compose up -d`. A backup from an older version is migrated forward on start,
   after its own pre-migration backup.
5. Check it:
   - `curl.exe http://localhost:3050/api/health` shows `"status":"ok"` and the schema
     version. Use `curl.exe`, because in Windows PowerShell `curl` is a different
     command.
   - The Grid row count matches what you expect.
   - Once you're happy, delete the `data\before-restore-…` folder.

`tests/test_restore.py` exercises this procedure. A drill with the real image was run
before M8 shipped; see `docs/issues/CHORE-0001.md`.
