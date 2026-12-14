"""Account groups CRUD (FEAT-0016)."""

from fastapi.testclient import TestClient

from tests.helpers import make_account


def test_group_crud_and_single_default(client: TestClient) -> None:
    a, b = make_account(client, "0001"), make_account(client, "0002", kind="savings")
    r = client.post(
        "/api/account-groups", json={"name": "Joint", "account_ids": [b, a], "is_default": True}
    )
    assert r.status_code == 201, r.text
    j = r.json()
    m = client.post("/api/account-groups", json={"name": "Mine", "account_ids": [b]}).json()
    assert j["account_ids"] == sorted([a, b]) and j["is_default"] and not m["is_default"]
    client.patch(f"/api/account-groups/{m['id']}", json={"is_default": True})
    groups = {g["name"]: g for g in client.get("/api/account-groups").json()}
    assert groups["Mine"]["is_default"] and not groups["Joint"]["is_default"]
    assert [g["name"] for g in client.get("/api/account-groups").json()] == ["Joint", "Mine"]
    # names: blank is 422, a case-insensitive duplicate is 409 (as for payees and categories)
    assert (
        client.post("/api/account-groups", json={"name": "  ", "account_ids": []}).status_code
        == 422
    )
    assert (
        client.post("/api/account-groups", json={"name": " joint ", "account_ids": []}).status_code
        == 409
    )
    assert (
        client.post("/api/account-groups", json={"name": "X", "account_ids": [999]}).status_code
        == 404
    )
    up = client.patch(
        f"/api/account-groups/{j['id']}", json={"name": "Household", "account_ids": [a]}
    )
    assert up.json()["account_ids"] == [a] and up.json()["name"] == "Household"
    assert client.get(f"/api/account-groups/{j['id']}/impact").json() == {"budgets": 0}
    assert client.delete(f"/api/account-groups/{j['id']}").status_code == 204
    assert [g["name"] for g in client.get("/api/account-groups").json()] == ["Mine"]
    assert client.delete(f"/api/account-groups/{j['id']}").status_code == 404
    assert client.patch("/api/account-groups/999", json={"name": "Y"}).status_code == 404


def test_unsetting_default(client: TestClient) -> None:
    g = client.post(
        "/api/account-groups", json={"name": "J", "account_ids": [], "is_default": True}
    ).json()
    client.patch(f"/api/account-groups/{g['id']}", json={"is_default": False})
    assert not client.get("/api/account-groups").json()[0]["is_default"]
