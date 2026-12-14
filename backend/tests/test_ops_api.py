"""Backups and export over HTTP (spec §8, plan M8 rulings 6–7)."""

import csv
import io
import json
import zipfile

from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def test_backup_now_list_and_download(client: TestClient) -> None:
    r = client.post("/api/backups")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["reason"] == "manual" and b["kind"] == "manual" and b["size"] > 0
    [listed] = client.get("/api/backups").json()["backups"]
    assert listed["name"] == b["name"]
    d = client.get(f"/api/backups/{b['name']}")
    assert d.status_code == 200 and d.content[:16] == b"SQLite format 3\x00"
    assert "attachment" in d.headers["content-disposition"]


def test_download_rejects_anything_not_listed(client: TestClient) -> None:
    client.post("/api/backups")
    for name in ("..%2Fledger.db", "ledger.db", r"..\ledger.db", "%2E%2E%2Fledger.db", "x.db"):
        assert client.get(f"/api/backups/{name}").status_code == 404, name


def test_export_zip_has_every_table(client: TestClient) -> None:
    make_account(client, "0001")
    tricky = 'COMMA, "QUOTE" STORE'
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("01/10/2026", tricky.replace('"', '""'), "-5.00", balance="95.00")),
        ),
    )
    commit(client, (p["token"], None))
    [t] = client.get("/api/transactions").json()["items"]
    client.put(f"/api/transactions/{t['id']}/note", json={"note": "line one\nline, two"})
    r = client.get("/api/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    manifest = json.loads(z.read("manifest.json"))
    assert manifest["schema_version"] == client.get("/api/health").json()["schema_version"]
    names = set(z.namelist())
    for table, count in manifest["tables"].items():
        assert f"{table}.csv" in names
        rows = list(csv.DictReader(io.StringIO(z.read(f"{table}.csv").decode("utf-8"))))
        assert len(rows) == count, table
    for table in (
        "accounts",
        "transactions",
        "imports",
        "categories",
        "budgets",
        "recurring_series",
    ):
        assert table in manifest["tables"]
    [row] = list(csv.DictReader(io.StringIO(z.read("transactions.csv").decode("utf-8"))))
    assert row["raw_description"] == tricky and row["note"] == "line one\nline, two"
