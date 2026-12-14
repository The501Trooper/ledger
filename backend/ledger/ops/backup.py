"""Backups (spec §8, plan M8 rulings 1–4).

Every backup is a `VACUUM INTO` copy (consistent while the app runs) that must pass
`PRAGMA integrity_check`. Names are `ledger-YYYYMMDD-HHMMSS-ffffff-<reason>.db`.
Retention: nightly and manual copies keep `keep` each; `pre-*` safety copies (taken before
a migration or an import delete) are kept 90 days. A second copy goes to the NAS folder
when one is configured, with the same retention.
"""

import logging
import os
import re
import shutil
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine

from ledger.config import Settings

log = logging.getLogger("ledger.backup")
NAME = re.compile(r"^ledger-(\d{8}-\d{6})-(\d{6})-([a-z0-9-]+)\.db$")
SAFETY_DAYS = 90


class BackupError(RuntimeError):
    pass


@dataclass
class Status:
    """What the Data page shows besides the files (BUG-0009)."""

    last_error: str | None = None  # the last backup attempt failed with this
    last_error_at: datetime | None = None
    mirror_error: str | None = None  # the last NAS copy failed with this
    failures: int = field(default=0)  # consecutive nightly failures


STATUS = Status()
_mirror_lock = threading.Lock()
_mirror_thread: threading.Thread | None = None
_mirror_state = threading.Lock()
_mirror_dirty = False


@dataclass(frozen=True)
class BackupInfo:
    name: str
    path: Path
    created: datetime
    reason: str
    kind: str  # nightly | manual | safety
    size: int


def kind_of(reason: str) -> str:
    return reason if reason in ("nightly", "manual") else "safety"


def verify(path: Path) -> bool:
    """True when the file is a Ledger database (it has `alembic_version`) that passes its
    integrity check. An empty file opens as an empty database, so it fails here."""
    try:
        db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.DatabaseError:
        return False
    try:  # `with connect()` only commits; close explicitly so Windows can delete the file
        ours = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
        ).fetchone()
        return ours is not None and db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    except sqlite3.DatabaseError:
        return False
    finally:
        db.close()


def backup_now(engine: Engine, backups_dir: Path, reason: str) -> Path:
    """Write a verified, consistent copy of the live DB."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safe = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-") or "manual"
    target = backups_dir / f"ledger-{stamp}-{safe}.db"
    # Write under a name list_backups ignores; only a verified copy gets the real name, so
    # an interrupted or failed backup never looks like one (nor counts as tonight's).
    partial = backups_dir / f".partial-{target.name}"
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM INTO ?", (str(partial),))
        if not verify(partial):
            raise BackupError(f"Backup {target.name} failed its integrity check")
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    log.info("backup written", extra={"file": target.name, "bytes": target.stat().st_size})
    return target


def list_backups(directory: Path) -> list[BackupInfo]:
    """Backups in `directory`, newest first. Other files are ignored."""
    out: list[BackupInfo] = []
    if not directory.is_dir():
        return out
    for p in directory.iterdir():
        m = NAME.match(p.name)
        if m is None or not p.is_file():
            continue
        created = datetime.strptime(m[1] + m[2], "%Y%m%d-%H%M%S%f")
        out.append(BackupInfo(p.name, p, created, m[3], kind_of(m[3]), p.stat().st_size))
    return sorted(out, key=lambda b: b.created, reverse=True)


def prune(directory: Path, keep: int, now: datetime | None = None) -> list[Path]:
    now = now or datetime.now()
    deleted: list[Path] = []
    seen: dict[str, int] = {}
    for b in list_backups(directory):
        if b.kind == "safety":
            drop = now - b.created > timedelta(days=SAFETY_DAYS)
        else:
            seen[b.kind] = seen.get(b.kind, 0) + 1
            drop = seen[b.kind] > keep
        if drop:
            b.path.unlink(missing_ok=True)
            deleted.append(b.path)
    if deleted:
        log.info("backups pruned", extra={"dir": str(directory), "count": len(deleted)})
    return deleted


def sync_mirror(settings: Settings) -> None:
    """Copy every local backup the NAS folder lacks (so copies missed while it was away
    catch up), verified under a partial name, then apply retention there (BUG-0009).
    One file failing (pruned locally meanwhile, unreadable) never blocks the others."""
    mirror = settings.backup_mirror
    if mirror is None:
        return
    with _mirror_lock:
        try:
            mirror.mkdir(parents=True, exist_ok=True)
            for stale in mirror.glob(".partial-*"):  # left by an interrupted copy
                stale.unlink(missing_ok=True)
            have = {b.name for b in list_backups(mirror)}
        except OSError as e:  # the NAS being away must not fail the local backup
            STATUS.mirror_error = str(e)
            log.warning("backup copy failed", extra={"dir": str(mirror), "error": str(e)})
            return
        failed: str | None = None
        for b in reversed(list_backups(settings.backups_dir)):  # oldest first
            if b.name in have:
                continue
            partial = mirror / f".partial-{b.name}"
            try:  # a truncated copy never gets a backup name
                shutil.copy2(b.path, partial)
                if partial.stat().st_size != b.size or not verify(partial):
                    raise OSError(f"{b.name}: copy did not verify")
                os.replace(partial, mirror / b.name)
            except FileNotFoundError:
                continue  # pruned locally since the listing: nothing to copy
            except OSError as e:
                failed = str(e)
                log.warning("backup copy failed", extra={"file": b.name, "error": failed})
            finally:
                partial.unlink(missing_ok=True)
        try:
            prune(mirror, settings.backup_keep)
        except OSError as e:
            failed = failed or str(e)
        STATUS.mirror_error = failed


def _mirror_worker(settings: Settings) -> None:
    global _mirror_dirty
    while True:
        with _mirror_state:
            if not _mirror_dirty:
                return
            _mirror_dirty = False
        sync_mirror(settings)


def start_mirror_sync(settings: Settings) -> None:
    """Copy to the NAS in the background: a slow share must not stall Backup now, an
    import delete or startup (BUG-0009). One worker; more requests just mark it dirty."""
    global _mirror_thread, _mirror_dirty
    if settings.backup_mirror is None:
        return
    with _mirror_state:
        _mirror_dirty = True
        if _mirror_thread is not None and _mirror_thread.is_alive():
            return
        _mirror_thread = threading.Thread(target=_mirror_worker, args=(settings,), daemon=True)
        _mirror_thread.start()


def wait_for_mirror(timeout: float = 30) -> None:
    if _mirror_thread is not None:
        _mirror_thread.join(timeout)


def backup(settings: Settings, engine: Engine, reason: str) -> Path:
    """Back up, apply retention, then copy to the NAS folder in the background."""
    path = backup_now(engine, settings.backups_dir, reason)
    try:  # the backup itself succeeded; a file that can't be pruned now goes next time
        prune(settings.backups_dir, settings.backup_keep)
    except OSError as e:
        log.warning("backup prune failed", extra={"error": str(e)})
    start_mirror_sync(settings)  # after the prune: never copy what is about to go
    return path
