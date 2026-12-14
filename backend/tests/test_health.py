from pathlib import Path

from fastapi.testclient import TestClient

from ledger.config import Settings
from ledger.main import create_app


def test_health_ok(client: TestClient) -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert "schema_version" in body
    assert body["version"] == "0.1.0"


def test_unknown_api_path_is_404(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404


def test_spa_fallback_and_static_files(tmp_path: Path, settings: Settings) -> None:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>index</html>", encoding="utf-8")
    (static / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    app = create_app(settings.model_copy(update={"static_dir": static}))
    with TestClient(app) as c:
        assert "index" in c.get("/imports").text
        assert c.get("/favicon.svg").text == "<svg/>"
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/api/nope").status_code == 404
        assert "index" in c.get("/..%2F..%2Fpyproject.toml").text
