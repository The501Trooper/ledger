"""HTTP API for rules: CRUD, order, preview (impact), apply (M3)."""

import pytest
from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _cat_id(client: TestClient, name: str) -> int:
    for g in client.get("/api/categories").json():
        for c in g["categories"]:
            if c["name"] == name:
                return int(c["id"])
    raise AssertionError(name)


def _rows(client: TestClient) -> dict[str, dict]:  # type: ignore[type-arg]
    items = client.get("/api/transactions", params={"limit": 500}).json()["items"]
    return {t["raw_description"]: t for t in items}


@pytest.fixture
def rows(client: TestClient) -> None:
    make_account(client, "0001")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/02/2026", "FRESH MART #5001 SPRINGFIELD IL", "-42.10", balance="957.90"),
        bank_line("03/03/2026", "FRESH MART FUEL #214 SPRINGFIELD IL", "-30.00", balance="927.90"),
        bank_line("03/04/2026", "WENDY'S #88 SPRINGFIELD IL", "-9.50", balance="918.40"),
    )


def _rule(client: TestClient, **kw: object) -> dict:  # type: ignore[type-arg]
    body = {"name": "Fresh", "match_value": "FRESH MART"} | kw
    res = client.post("/api/rules", json=body)
    assert res.status_code == 201, res.text
    return res.json()  # type: ignore[no-any-return]


def test_create_rule_applies_and_lists_with_counts(client: TestClient, rows: None) -> None:
    rule = _rule(client, set_category_id=_cat_id(client, "Groceries"))
    assert rule["priority"] == 5  # after the 4 seeded rules
    got = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]
    assert (got["label_state"], got["rule_id"]) == ("auto", rule["id"])
    listed = {r["name"]: r for r in client.get("/api/rules").json()}
    assert listed["Fresh"]["match_count"] == 2
    assert listed["Fresh"]["last_matched"] == "2026-03-03"
    assert [r["priority"] for r in client.get("/api/rules").json()] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"match_op": "regex", "match_value": "(oops", "set_category_id": 1}, 422),
        ({"match_value": "", "set_category_id": 1}, 422),
        ({"match_value": "FRESH"}, 422),  # no action
        ({"match_value": "FRESH", "set_category_id": 9999}, 404),
        ({"match_value": "FRESH", "set_payee_id": 9999}, 404),
        ({"match_value": "FRESH", "add_tag_ids": [9999]}, 404),
        ({"match_value": "FRESH", "set_category_id": 1, "account_id": 9999}, 404),
    ],
)
def test_create_rule_validation(client: TestClient, body: dict, status: int) -> None:  # type: ignore[type-arg]
    res = client.post("/api/rules", json={"name": "x"} | body)
    assert res.status_code == status, res.text


def test_update_rule_relabels_and_delete_reverts(client: TestClient, rows: None) -> None:
    rule = _rule(client, set_category_id=_cat_id(client, "Groceries"))
    res = client.patch(f"/api/rules/{rule['id']}", json={"match_value": "FRESH MART FUEL"})
    assert res.status_code == 200, res.text
    got = _rows(client)
    assert got["FRESH MART #5001 SPRINGFIELD IL"]["label_state"] == "unprocessed"
    assert got["FRESH MART FUEL #214 SPRINGFIELD IL"]["rule_id"] == rule["id"]
    assert (
        client.patch(
            f"/api/rules/{rule['id']}", json={"match_op": "regex", "match_value": "["}
        ).status_code
        == 422
    )
    assert client.delete(f"/api/rules/{rule['id']}").status_code == 204
    assert _rows(client)["FRESH MART FUEL #214 SPRINGFIELD IL"]["label_state"] == "unprocessed"
    assert client.delete(f"/api/rules/{rule['id']}").status_code == 404


def test_overwrite_reviewed_only_when_asked(client: TestClient, rows: None) -> None:
    king = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]["id"]
    client.post("/api/labels", json={"ids": [king], "category_id": _cat_id(client, "Dining")})
    rule = _rule(client, set_category_id=_cat_id(client, "Groceries"))
    assert _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]["category_id"] == _cat_id(
        client, "Dining"
    )
    client.patch(f"/api/rules/{rule['id']}", json={"overwrite_reviewed": True})
    got = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]
    assert (got["category_id"], got["label_state"]) == (_cat_id(client, "Groceries"), "auto")


def test_reorder_changes_winner(client: TestClient, rows: None) -> None:
    a = _rule(client, name="Fresh", set_category_id=_cat_id(client, "Groceries"))
    b = _rule(
        client, name="Fuel", match_value="FRESH MART FUEL", set_category_id=_cat_id(client, "Gas")
    )
    assert _rows(client)["FRESH MART FUEL #214 SPRINGFIELD IL"]["rule_id"] == a["id"]
    ids = [r["id"] for r in client.get("/api/rules").json()]
    new = [*ids[:-2], b["id"], a["id"]]
    assert client.put("/api/rules/order", json={"ids": new}).status_code == 200
    assert [r["id"] for r in client.get("/api/rules").json()] == new
    assert _rows(client)["FRESH MART FUEL #214 SPRINGFIELD IL"]["rule_id"] == b["id"]
    assert client.put("/api/rules/order", json={"ids": new[:-1]}).status_code == 422


def test_preview_reports_impact_and_spans(client: TestClient, rows: None) -> None:
    res = client.post(
        "/api/rules/preview",
        json={
            "match_field": "raw_description",
            "match_op": "contains",
            "match_value": "mart",
            "set_category_id": _cat_id(client, "Groceries"),
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["count"], body["sum_cents"], body["new_label"]) == (2, -7210, 2)
    first = body["sample"][0]
    assert first["field_text"][first["span"][0] : first["span"][1]] == "MART"
    bad = client.post("/api/rules/preview", json={"match_op": "regex", "match_value": "("})
    assert bad.status_code == 422 and "Invalid regex" in bad.json()["detail"]


def test_apply_all(client: TestClient, rows: None) -> None:
    assert client.post("/api/rules/apply").json() == {"changed": 0}


def test_deleted_tag_is_removed_from_rules(client: TestClient, rows: None) -> None:
    tag = client.post("/api/tags", json={"name": "food"}).json()["id"]
    rule = _rule(client, add_tag_ids=[tag])
    assert client.delete(f"/api/tags/{tag}").status_code == 204
    got = next(r for r in client.get("/api/rules").json() if r["id"] == rule["id"])
    assert got["add_tag_ids"] == []
    res = client.patch(f"/api/rules/{rule['id']}", json={"enabled": False})
    assert res.status_code == 200, res.text


def test_rule_left_without_action_stops_labeling(client: TestClient, rows: None) -> None:
    payee = client.post("/api/payees", json={"name": "Fresh"}).json()["id"]
    rule = _rule(client, set_payee_id=payee)
    assert _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]["label_state"] == "auto"
    assert client.delete(f"/api/payees/{payee}").status_code == 204
    king = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]
    assert (king["label_state"], king["rule_id"]) == ("unprocessed", None)
    res = client.patch(f"/api/rules/{rule['id']}", json={"enabled": False})
    assert res.status_code == 200, res.text
    still_invalid = client.patch(f"/api/rules/{rule['id']}", json={"match_value": "FRESH"})
    assert still_invalid.status_code == 422


def test_overwrite_only_where_this_rule_wins(client: TestClient, rows: None) -> None:
    _rule(client, name="Broad", match_value="FRESH", set_category_id=_cat_id(client, "Groceries"))
    king = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]["id"]
    client.post("/api/labels", json={"ids": [king], "category_id": _cat_id(client, "Dining")})
    body = {"match_value": "FRESH MART", "set_category_id": _cat_id(client, "Shopping")}
    impact = client.post("/api/rules/preview", json=body).json()
    assert impact["reviewed_different"] == 0  # the earlier "FRESH" rule wins this row
    _rule(client, name="Narrow", overwrite_reviewed=True, **body)
    got = _rows(client)["FRESH MART #5001 SPRINGFIELD IL"]
    assert (got["label_state"], got["category_id"]) == ("reviewed", _cat_id(client, "Dining"))
