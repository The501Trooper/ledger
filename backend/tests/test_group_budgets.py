"""Budgets per account group, with budgets for money moved out (FEAT-0016)."""

from fastapi.testclient import TestClient

from tests.test_group_scope import world  # noqa: F401  (fixture)


def _cat_id(client: TestClient, name: str) -> int:
    for g in client.get("/api/categories").json():
        for c in g["categories"]:
            if c["name"] == name:
                return int(c["id"])
    raise AssertionError(name)


def _month(client: TestClient, month: str, **q: object) -> dict:  # type: ignore[type-arg]
    r = client.get("/api/budgets", params={"month": month, **q})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def _label_groceries(client: TestClient) -> int:
    groc = _cat_id(client, "Groceries")
    ids = [
        t["id"]
        for key in ("FRESH MART", "COFFEE")
        for t in client.get("/api/transactions", params={"normalized_key": key}).json()["items"]
    ]
    assert len(ids) == 2
    client.post("/api/labels", json={"ids": ids, "category_id": groc})
    return groc


def test_budgets_are_per_scope(client: TestClient, world: dict[str, int]) -> None:  # noqa: F811
    groc = _label_groceries(client)
    j = world["joint"]
    assert (
        client.put(
            f"/api/budgets/2026-01/{groc}", params={"group_id": j}, json={"amount_cents": 6000}
        ).status_code
        == 200
    )
    assert (
        client.put(f"/api/budgets/2026-01/{groc}", json={"amount_cents": 7000}).status_code == 200
    )
    joint, all_ = _month(client, "2026-01", group_id=j), _month(client, "2026-01")
    [jr] = [r for r in joint["rows"] if r["category_id"] == groc]
    [ar] = [r for r in all_["rows"] if r["category_id"] == groc]
    assert (jr["budget_cents"], jr["spent_cents"]) == (6000, 5000)  # Joint's grocery only
    assert (ar["budget_cents"], ar["spent_cents"]) == (7000, 6200)  # grocery + C1's coffee
    cd = _month(client, "2026-01", group_id=world["cd"])
    assert [r["budget_cents"] for r in cd["rows"] if r["category_id"] == groc] == [None]


def test_moved_out_budget_lines(client: TestClient, world: dict[str, int]) -> None:  # noqa: F811
    groc = _label_groceries(client)
    j, c1, mm = world["joint"], world["c1"], world["mm"]
    client.put(f"/api/budgets/2026-01/{groc}", params={"group_id": j}, json={"amount_cents": 6000})
    r = client.put(
        f"/api/budgets/2026-01/moved/{c1}", params={"group_id": j}, json={"amount_cents": 2500}
    )
    assert r.status_code == 200, r.text
    assert (
        client.put(f"/api/budgets/2026-01/moved/{c1}", json={"amount_cents": 1}).status_code == 422
    )
    assert (
        client.put(
            "/api/budgets/2026-01/moved/999", params={"group_id": j}, json={"amount_cents": 1}
        ).status_code
        == 404
    )
    m = _month(client, "2026-01", group_id=j)
    moved = {x["account_id"]: (x["budget_cents"], x["spent_cents"], x["state"]) for x in m["moved"]}
    assert moved == {c1: (2500, 3000, "over"), mm: (None, 2000, "unbudgeted")}
    assert m["over_count"] == 1
    assert m["total_spent_cents"] == 10000  # = −Joint's spending, moved money included
    assert m["uncategorized_cents"] == 0
    assert (m["budgeted_cents"], m["budgeted_spent_cents"], m["unbudgeted_cents"]) == (
        8500,
        8000,
        2000,
    )
    assert (
        client.delete(f"/api/budgets/2026-01/moved/{c1}", params={"group_id": j}).status_code == 204
    )
    assert {
        x["account_id"]: x["budget_cents"] for x in _month(client, "2026-01", group_id=j)["moved"]
    }[c1] is None


def test_copy_stays_in_scope_and_group_delete_removes_budgets(
    client: TestClient,
    world: dict[str, int],  # noqa: F811
) -> None:
    groc = _label_groceries(client)
    j, c1 = world["joint"], world["c1"]
    client.put(f"/api/budgets/2026-01/{groc}", params={"group_id": j}, json={"amount_cents": 6000})
    client.put(
        f"/api/budgets/2026-01/moved/{c1}", params={"group_id": j}, json={"amount_cents": 2500}
    )
    client.put(f"/api/budgets/2026-01/{groc}", json={"amount_cents": 7000})
    assert _month(client, "2026-02", group_id=j)["copy_count"] == 2
    r = client.post("/api/budgets/2026-02/copy-previous", params={"group_id": j})
    assert r.json() == {"copied": 2}
    assert _month(client, "2026-02", group_id=j)["budgeted_cents"] == 8500
    assert _month(client, "2026-02")["budgeted_cents"] == 0  # All accounts untouched
    assert client.get(f"/api/account-groups/{j}/impact").json() == {"budgets": 4}
    assert client.delete(f"/api/account-groups/{j}").status_code == 204
    assert _month(client, "2026-01")["budgeted_cents"] == 7000


def test_history_per_group(client: TestClient, world: dict[str, int]) -> None:  # noqa: F811
    groc = _label_groceries(client)
    j, c1 = world["joint"], world["c1"]
    client.put(f"/api/budgets/2026-01/{groc}", params={"group_id": j}, json={"amount_cents": 6000})
    client.put(
        f"/api/budgets/2026-01/moved/{c1}", params={"group_id": j}, json={"amount_cents": 2500}
    )
    h = client.get(
        "/api/budgets/history", params={"end_month": "2026-01", "months": 1, "group_id": j}
    ).json()
    assert h == [{"month": "2026-01", "budget_cents": 8500, "spent_cents": 8000}]


def test_budgets_unknown_group_is_404(client: TestClient) -> None:
    assert (
        client.get("/api/budgets", params={"month": "2026-01", "group_id": 999}).status_code == 404
    )


def test_moved_budget_to_a_member_is_rejected(client: TestClient, world: dict[str, int]) -> None:  # noqa: F811
    # Review: money moved to a member account never leaves the group, so it can't be budgeted.
    r = client.put(
        f"/api/budgets/2026-01/moved/{world['j2']}",
        params={"group_id": world["joint"]},
        json={"amount_cents": 1},
    )
    assert r.status_code == 422
