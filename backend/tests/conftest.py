from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.config import Settings
from ledger.main import create_app
from ledger.migrations import upgrade_to_head


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(data_dir=tmp_path / "data", static_dir=None, backup_nightly=False)
    s.ensure_dirs()
    upgrade_to_head(s.database_url)
    return s


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def session(app: FastAPI) -> Iterator[Session]:
    with app.state.sessionmaker() as s:
        yield s


@pytest.fixture(autouse=True)
def _reset_module_state() -> Iterator[None]:
    """Process-wide state (backup status, recurring stale marks) must not leak between
    tests that each use their own database."""
    from ledger.ops import backup
    from ledger.recurring import service as recurring

    backup.wait_for_mirror()
    backup.STATUS.__init__()  # type: ignore[misc]
    recurring.reset_stale()
    yield
    backup.wait_for_mirror()
