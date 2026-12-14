"""The README restore procedure, end to end (spec §8, M8 exit criterion)."""

import shutil

from fastapi.testclient import TestClient

from ledger.config import Settings
from ledger.main import create_app
from ledger.migrations import migrate
from tests.helpers import make_account


def test_restore_procedure_from_readme(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as c:
        make_account(c, "0001")
        name = c.post("/api/backups").json()["name"]
        make_account(c, "0002")  # made after the backup: must be gone after restore
        assert len(c.get("/api/accounts").json()) == 2
    app.state.engine.dispose()  # 1. docker compose down

    data = settings.data_dir
    aside = data / "before-restore"  # 2. move the database and its WAL files aside
    aside.mkdir()
    for f in data.glob("ledger.db*"):
        shutil.move(f, aside / f.name)
    shutil.copy(data / "backups" / name, data / "ledger.db")  # 3. copy the backup in

    migrate(settings)  # 4. docker compose up -d (serve.py migrates first)
    with TestClient(create_app(settings)) as c:
        h = c.get("/api/health").json()
        assert h["status"] == "ok" and h["schema_version"]
        assert [a["last4"] for a in c.get("/api/accounts").json()] == ["0001"]  # 5. check
    assert (aside / "ledger.db").exists()
