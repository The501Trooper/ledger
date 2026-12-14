"""Backups (spec §8, plan M8 rulings 1–5)."""

import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine

from ledger.config import Settings
from ledger.migrations import current_revision, head_revision, migrate, upgrade_to_head
from ledger.ops.backup import backup, backup_now, list_backups, prune, verify
from ledger.ops.nightly import due


def _engine(s: Settings):  # type: ignore[no-untyped-def]
    return create_engine(s.database_url)


def test_backup_is_a_consistent_verified_copy(settings: Settings) -> None:
    eng = _engine(settings)
    with eng.begin() as c:
        c.exec_driver_sql(
            "INSERT INTO accounts (last4, name, kind, is_tracked, opening_balance_cents,"
            " archived) VALUES ('0001', 'A', 'checking', 1, 0, 0)"
        )
    path = backup_now(eng, settings.backups_dir, "Manual!")
    assert path.name.endswith("-manual.db") and verify(path)
    db = sqlite3.connect(path)
    assert db.execute("select count(*) from accounts").fetchone() == (1,)
    db.close()
    [info] = list_backups(settings.backups_dir)
    assert (info.name, info.reason, info.kind, info.size) == (
        path.name,
        "manual",
        "manual",
        path.stat().st_size,
    )


def test_verify_rejects_a_damaged_file(tmp_path: Path) -> None:
    bad = tmp_path / "ledger-20260101-000000-000000-manual.db"
    bad.write_bytes(b"not a database" * 100)
    assert not verify(bad)


def _touch(d: Path, when: datetime, reason: str) -> Path:
    p = d / f"ledger-{when:%Y%m%d-%H%M%S}-000000-{reason}.db"
    p.write_bytes(b"x")
    return p


def test_prune_keeps_n_per_class_and_safety_copies_for_90_days(tmp_path: Path) -> None:
    now = datetime(2026, 10, 9, 12, 0)
    nightly = [_touch(tmp_path, now - timedelta(days=i), "nightly") for i in range(5)]
    manual = [_touch(tmp_path, now - timedelta(days=i, hours=1), "manual") for i in range(3)]
    fresh = _touch(tmp_path, now - timedelta(days=89), "pre-migrate-0004-to-0005")
    old = _touch(tmp_path, now - timedelta(days=91), "pre-delete-import-7")
    other = tmp_path / "notes.txt"
    other.write_text("keep me")
    deleted = prune(tmp_path, keep=2, now=now)
    assert sorted(p.name for p in deleted) == sorted(p.name for p in [*nightly[2:], manual[2], old])
    assert fresh.exists() and other.exists() and nightly[0].exists() and manual[1].exists()


def test_backup_copies_to_the_nas_folder_and_prunes_there(
    settings: Settings, tmp_path: Path
) -> None:
    nas = tmp_path / "nas"
    nas.mkdir()
    settings.backup_copy_dir = nas
    settings.backup_keep = 1
    eng = _engine(settings)
    first = backup(settings, eng, "manual")
    time.sleep(0.01)
    second = backup(settings, eng, "manual")
    import ledger.ops.backup as backup_mod

    backup_mod.wait_for_mirror()
    assert [p.name for p in nas.iterdir()] == [second.name]
    assert [b.name for b in list_backups(settings.backups_dir)] == [second.name]
    assert not first.exists()


def test_migrate_backs_up_only_when_behind_head(tmp_path: Path) -> None:
    s = Settings(data_dir=tmp_path / "d", static_dir=None)
    s.ensure_dirs()
    migrate(s)  # a new database: nothing to back up
    assert list_backups(s.backups_dir) == []
    eng = _engine(s)
    assert current_revision(eng) == head_revision()
    migrate(s)  # at head: no backup
    assert list_backups(s.backups_dir) == []
    from alembic import command

    from ledger.migrations import alembic_config

    command.downgrade(alembic_config(s.database_url), "-1")
    behind = current_revision(eng)
    migrate(s)
    [b] = list_backups(s.backups_dir)
    assert b.reason == f"pre-migrate-{behind}-to-{head_revision()}" and b.kind == "safety"
    assert current_revision(eng) == head_revision()


def test_nightly_due() -> None:
    hour = 3
    d = datetime(2026, 10, 9)
    assert not due(d.replace(hour=2, minute=59), hour, None)  # before the hour
    assert due(d.replace(hour=3), hour, None)  # first run
    assert due(d.replace(hour=14), hour, d - timedelta(hours=1))  # catch-up after sleep
    assert not due(d.replace(hour=14), hour, d.replace(hour=3, minute=1))  # once a day
    assert not due(d.replace(hour=2), hour, d - timedelta(days=1, hours=-1))  # yesterday's ran


def test_upgrade_to_head_unchanged(settings: Settings) -> None:
    # The conftest path (no backup) still works for a fresh test database.
    upgrade_to_head(settings.database_url)
    assert os.path.exists(settings.db_path)


def test_app_lifespan_runs_the_nightly_catch_up(settings: Settings) -> None:
    from fastapi.testclient import TestClient

    from ledger.main import create_app

    settings.backup_nightly = True
    settings.backup_hour = 0  # always past: a missing nightly is caught up at startup
    with TestClient(create_app(settings)):
        for _ in range(50):
            if any(b.kind == "nightly" for b in list_backups(settings.backups_dir)):
                break
            time.sleep(0.05)
    assert [b.kind for b in list_backups(settings.backups_dir)] == ["nightly"]


def test_failed_backup_leaves_nothing_that_looks_like_a_backup(settings: Settings) -> None:
    # Review: an interrupted VACUUM INTO left a 0-byte file with a valid name, which
    # verify() accepted and the nightly job counted as done.
    import pytest
    from sqlalchemy import event
    from sqlalchemy.exc import OperationalError

    eng = _engine(settings)

    @event.listens_for(eng, "connect")
    def _interrupt(dbapi_conn, _rec):  # type: ignore[no-untyped-def]
        steps = [0]

        def handler() -> int:  # interrupt partway through the copy, after it has begun
            steps[0] += 1
            return int(steps[0] > 20)

        dbapi_conn.set_progress_handler(handler, 100)

    with pytest.raises(OperationalError):  # interrupted
        backup_now(eng, settings.backups_dir, "nightly")
    assert list_backups(settings.backups_dir) == []
    assert list(settings.backups_dir.iterdir()) == []


def test_verify_rejects_an_empty_or_foreign_database(tmp_path: Path) -> None:
    empty = tmp_path / "ledger-20260101-000000-000000-manual.db"
    empty.write_bytes(b"")
    assert not verify(empty)
    other = tmp_path / "ledger-20260101-000000-000001-manual.db"
    db = sqlite3.connect(other)
    db.execute("create table t (x)")
    db.commit()
    db.close()
    assert not verify(other)  # a valid SQLite file, but not a Ledger database


def test_failing_migration_backs_up_once_not_on_every_restart(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Review: a crash loop (restart: unless-stopped) made a full backup per start.
    import pytest
    from alembic import command

    import ledger.migrations as migrations

    s = Settings(data_dir=tmp_path / "d", static_dir=None)
    s.ensure_dirs()
    migrate(s)
    command.downgrade(migrations.alembic_config(s.database_url), "-1")

    def boom(url: str) -> None:
        raise RuntimeError("migration failed")

    monkeypatch.setattr(migrations, "upgrade_to_head", boom)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            migrate(s)
    assert len(list_backups(s.backups_dir)) == 1


def test_settings_reject_values_that_would_stop_nightly_backups() -> None:
    import pytest
    from pydantic import ValidationError

    for bad in ({"backup_hour": 24}, {"backup_hour": -1}, {"backup_keep": 0}):
        with pytest.raises(ValidationError):
            Settings(**bad)  # type: ignore[arg-type]


def test_failed_nightly_is_recorded_and_cleared(settings: Settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # BUG-0009: a backup that failed every time only logged; the page showed nothing.
    import ledger.ops.backup as backup_mod
    import ledger.ops.nightly as nightly

    eng = _engine(settings)
    settings.backup_hour = 0

    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise OSError("disk full")

    monkeypatch.setattr(nightly, "backup", boom)
    wait = nightly.run_once(settings, eng)
    assert backup_mod.STATUS.last_error is not None and "disk full" in backup_mod.STATUS.last_error
    assert wait == nightly.BACKOFF_S  # back off instead of retrying every 10 minutes
    monkeypatch.undo()
    assert nightly.run_once(settings, eng) == nightly.CHECK_EVERY_S
    assert backup_mod.STATUS.last_error is None


def test_nas_catches_up_on_backups_made_while_it_was_away(
    settings: Settings, tmp_path: Path
) -> None:
    # BUG-0009: backups made while the NAS was unreachable were never copied.
    import ledger.ops.backup as backup_mod

    away = tmp_path / "nas-file"
    away.write_text("not a folder")  # mkdir under it fails, like an unreachable share
    settings.backup_copy_dir = away / "ledger"
    eng = _engine(settings)
    first = backup(settings, eng, "manual")
    backup_mod.wait_for_mirror()
    assert backup_mod.STATUS.mirror_error is not None
    nas = tmp_path / "nas"
    nas.mkdir()
    settings.backup_copy_dir = nas
    time.sleep(0.01)
    second = backup(settings, eng, "manual")
    backup_mod.wait_for_mirror()
    assert sorted(p.name for p in nas.iterdir()) == sorted([first.name, second.name])
    assert backup_mod.STATUS.mirror_error is None


def test_mirror_sync_survives_a_file_pruned_mid_sync(
    settings: Settings, tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    # Review: a local file pruned while the sync listed it aborted the whole sync.
    import ledger.ops.backup as backup_mod

    eng = _engine(settings)
    old = backup_now(eng, settings.backups_dir, "manual")
    time.sleep(0.01)
    new = backup_now(eng, settings.backups_dir, "manual")
    nas = tmp_path / "nas"
    settings.backup_copy_dir = nas
    real_copy = backup_mod.shutil.copy2

    def copy(src, dst):  # type: ignore[no-untyped-def]
        if Path(src).name == old.name:
            raise FileNotFoundError(src)  # pruned locally meanwhile
        return real_copy(src, dst)

    monkeypatch.setattr(backup_mod.shutil, "copy2", copy)
    backup_mod.sync_mirror(settings)
    assert [p.name for p in nas.iterdir()] == [new.name]
    assert backup_mod.STATUS.mirror_error is None


def test_mirror_sync_sweeps_stale_partials(settings: Settings, tmp_path: Path) -> None:
    import ledger.ops.backup as backup_mod

    nas = tmp_path / "nas"
    nas.mkdir()
    (nas / ".partial-ledger-20200101-000000-000000-manual.db").write_bytes(b"x")
    settings.backup_copy_dir = nas
    backup_mod.sync_mirror(settings)
    assert not list(nas.glob(".partial-*"))


def test_a_not_due_tick_keeps_the_failure_banner(settings: Settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Review: any successful check (even "not due") cleared the last error.
    import ledger.ops.backup as backup_mod
    import ledger.ops.nightly as nightly

    backup_mod.STATUS.last_error = "OSError: disk full"
    monkeypatch.setattr(nightly, "due", lambda *a: False)
    nightly.run_once(settings, _engine(settings))
    assert backup_mod.STATUS.last_error == "OSError: disk full"
