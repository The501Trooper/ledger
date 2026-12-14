from datetime import datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine

from ledger.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def upgrade_to_head(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()


def migrate(settings: Settings) -> None:
    """Upgrade to head, backing up first when an existing database is behind (spec §8)."""
    if settings.db_path.exists():
        engine = create_engine(settings.database_url)
        try:
            current, head = current_revision(engine), head_revision()
            if current != head:
                from ledger.ops.backup import backup, list_backups

                reason = f"pre-migrate-{current or 'none'}-to-{head}"
                # A failing migration restarts the container in a loop; one copy of
                # this exact step per day is enough (it would otherwise fill the disk).
                since = datetime.now() - timedelta(days=1)
                if not any(
                    b.reason == reason and b.created > since
                    for b in list_backups(settings.backups_dir)
                ):
                    backup(settings, engine, reason)
        finally:
            engine.dispose()
    upgrade_to_head(settings.database_url)
