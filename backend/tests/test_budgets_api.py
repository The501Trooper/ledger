"""HTTP API for budgets (plan M6)."""

from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _cat(client: TestClient, name: str) -> int:
    for g in client.get("/api/categories").json():
        for c in g["categories"]:
            if c["name"] == name:
                return int(c["id"])
    raise AssertionError(name)


def _setup(client: TestClient) -> int:
    make_account(client, "0001")
    [p] = preview(
        client,
        (
            "Chase0001_Activity_a.csv",
            bank_csv(bank_line("01/10/2026", "FRESH MART #1", "-50.00", balance="950.00")),
        ),
    )
    commit(client, (p["token"], None))
    g = _cat(client, "Groceries")
    [t] = client.get("/api/transactions").json()["items"]
    client.post("/api/labels", json={"ids": [t["id"]], "category_id": g})
    return g


def test_budget_crud_and_month(client: TestClient) -> None:
    g = _setup(client)
    r = client.put(f"/api/budgets/2026-01/{g}", json={"amount_cents": 4000})
    assert r.status_code == 200, r.text
    m = client.get("/api/budgets", params={"month": "2026-01"}).json()
    [row] = m["rows"]
    assert (row["category"], row["budget_cents"], row["spent_cents"], row["state"]) == (
        "Groceries",
        4000,
        5000,
        "over",
    )
    assert (m["over_count"], m["total_spent_cents"]) == (1, 5000)
    assert client.delete(f"/api/budgets/2026-01/{g}").status_code == 204
    assert client.delete(f"/api/budgets/2026-01/{g}").status_code == 404
    assert (
        client.get("/api/budgets", params={"month": "2026-01"}).json()["rows"][0]["state"]
        == "unbudgeted"
    )


def test_budget_validation(client: TestClient) -> None:
    g = _setup(client)
    assert client.get("/api/budgets", params={"month": "2026-1"}).status_code == 422
    assert client.put(f"/api/budgets/2026-13/{g}", json={"amount_cents": 1}).status_code == 422
    assert client.put(f"/api/budgets/2026-01/{g}", json={"amount_cents": -1}).status_code == 422
    pay = _cat(client, "Paycheck")
    r = client.put(f"/api/budgets/2026-01/{pay}", json={"amount_cents": 1})
    assert r.status_code == 422 and "income" in r.json()["detail"]


def test_copy_previous_and_history(client: TestClient) -> None:
    g = _setup(client)
    client.put(f"/api/budgets/2025-12/{g}", json={"amount_cents": 6000})
    m = client.get("/api/budgets", params={"month": "2026-01"}).json()
    assert (m["copy_count"], m["copy_cents"]) == (1, 6000)
    assert client.post("/api/budgets/2026-01/copy-previous").json() == {"copied": 1}
    assert client.post("/api/budgets/2026-01/copy-previous").json() == {"copied": 0}
    h = client.get("/api/budgets/history", params={"end_month": "2026-01", "months": 2}).json()
    assert h == [
        {"month": "2025-12", "budget_cents": 6000, "spent_cents": 0},
        {"month": "2026-01", "budget_cents": 6000, "spent_cents": 5000},
    ]
    one = client.get(
        "/api/budgets/history", params={"end_month": "2026-01", "months": 1, "category_id": g}
    ).json()
    assert one == [{"month": "2026-01", "budget_cents": 6000, "spent_cents": 5000}]
