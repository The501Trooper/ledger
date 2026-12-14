"""HTTP API for payees, categories, tags, bulk labels, notes, review groups/progress and
the transactions grid filters/totals (M3)."""

import pytest
from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _txns(client: TestClient, **params: object) -> dict:  # type: ignore[type-arg]
    res = client.get("/api/transactions", params=params)
    assert res.status_code == 200, res.text
    return res.json()  # type: ignore[no-any-return]


def _cat_id(client: TestClient, name: str) -> int:
    for g in client.get("/api/categories").json():
        for c in g["categories"]:
            if c["name"] == name:
                return int(c["id"])
    raise AssertionError(name)


@pytest.fixture
def data(client: TestClient) -> dict[str, int]:
    a = make_account(client, "0001")
    s = make_account(client, "0002", kind="savings")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("03/01/2026", "ACME PAYROLL", "1000.00", "ACH_CREDIT", balance="1000.00"),
        bank_line("03/02/2026", "FRESH MART #5001 SPRINGFIELD IL", "-42.10", balance="957.90"),
        bank_line("03/03/2026", "WENDY'S #88 SPRINGFIELD IL", "-9.50", balance="948.40"),
        bank_line(
            "03/04/2026",
            "Online Transfer to SAV ...0002 transaction#: 77 03/04",
            "-100.00",
            "ACCT_XFER",
            balance="848.40",
        ),
        bank_line("03/05/2026", "FRESH MART #5001 SPRINGFIELD IL", "-5.00"),  # pending
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line(
            "03/04/2026",
            "Online Transfer from CHK ...0001 transaction#: 77",
            "100.00",
            "ACCT_XFER",
            balance="100.00",
        ),
    )
    ids = {t["raw_description"]: t["id"] for t in _txns(client)["items"]}
    return {"checking": a, "savings": s, **ids}


def test_categories_are_grouped_and_editable(client: TestClient) -> None:
    groups = client.get("/api/categories").json()
    assert groups[0]["name"] == "Income" and groups[0]["kind"] == "income"
    food = next(g for g in groups if g["name"] == "Food")
    res = client.post("/api/categories", json={"group_id": food["id"], "name": "Coffee"})
    assert res.status_code == 201
    dup = client.post("/api/categories", json={"group_id": food["id"], "name": "coffee"})
    assert dup.status_code == 409
    cid = res.json()["id"]
    assert client.patch(f"/api/categories/{cid}", json={"archived": True}).json()["archived"]
    assert client.post("/api/categories", json={"group_id": 999, "name": "X"}).status_code == 404
    grp = client.post("/api/category-groups", json={"name": "Pets", "kind": "expense"})
    assert grp.status_code == 201
    assert client.post("/api/category-groups", json={"name": "pets"}).status_code == 409
    renamed = client.patch(f"/api/category-groups/{grp.json()['id']}", json={"name": "Animals"})
    assert renamed.json()["name"] == "Animals"


def test_payees_and_tags_crud(client: TestClient) -> None:
    res = client.post("/api/payees", json={"name": "Fresh Mart"})
    assert res.status_code == 201
    pid = res.json()["id"]
    assert client.post("/api/payees", json={"name": "fresh mart"}).status_code == 409
    bad = client.patch(f"/api/payees/{pid}", json={"default_category_id": 9999})
    assert bad.status_code == 404
    ok = client.patch(
        f"/api/payees/{pid}", json={"default_category_id": _cat_id(client, "Groceries")}
    )
    assert ok.json()["default_category_id"] == _cat_id(client, "Groceries")
    tag = client.post("/api/tags", json={"name": "vacation"}).json()
    assert client.patch(f"/api/tags/{tag['id']}", json={"name": "trip"}).json()["name"] == "trip"
    assert [t["name"] for t in client.get("/api/tags").json()] == ["trip"]
    assert client.delete(f"/api/tags/{tag['id']}").status_code == 204
    assert client.delete(f"/api/payees/{pid}").status_code == 204
    assert client.delete(f"/api/payees/{pid}").status_code == 404


def test_bulk_label_restore_and_note(client: TestClient, data: dict[str, int]) -> None:
    king = data["FRESH MART #5001 SPRINGFIELD IL"]
    wendy = data["WENDY'S #88 SPRINGFIELD IL"]
    tag = client.post("/api/tags", json={"name": "food"}).json()["id"]
    payee = client.post("/api/payees", json={"name": "Grocer"}).json()["id"]
    res = client.post(
        "/api/labels",
        json={
            "ids": [king, wendy],
            "payee_id": payee,
            "category_id": _cat_id(client, "Groceries"),
            "add_tag_ids": [tag],
        },
    )
    assert res.status_code == 200, res.text
    before = res.json()["before"]
    assert {b["label_state"] for b in before} == {"unprocessed"}
    rows = {t["id"]: t for t in _txns(client)["items"]}
    assert rows[king]["label_state"] == "reviewed" and rows[king]["tag_ids"] == [tag]
    assert rows[king]["payee_id"] == payee

    # Omitted category stays; explicit null clears it.
    client.post("/api/labels", json={"ids": [king], "payee_id": None})
    rows = {t["id"]: t for t in _txns(client)["items"]}
    assert rows[king]["payee_id"] is None
    assert rows[king]["category_id"] == _cat_id(client, "Groceries")

    assert client.post("/api/labels/restore", json={"before": before}).status_code == 204
    rows = {t["id"]: t for t in _txns(client)["items"]}
    assert (rows[king]["label_state"], rows[king]["tag_ids"], rows[king]["payee_id"]) == (
        "unprocessed",
        [],
        None,
    )

    note = client.put(f"/api/transactions/{king}/note", json={"note": "  cake  "})
    assert note.status_code == 200 and note.json()["note"] == "cake"
    assert client.put("/api/transactions/9999/note", json={"note": "x"}).status_code == 404
    bad = client.post("/api/labels", json={"ids": [king], "category_id": 9999})
    assert bad.status_code == 404


def test_review_groups_and_progress(client: TestClient, data: dict[str, int]) -> None:
    groups = client.get("/api/review/groups").json()
    keys = {g["key"]: g for g in groups}
    assert "ACME PAYROLL" not in keys  # seeded payroll rule labeled it
    assert "ONLINE TRANSFER TO SAV" not in keys  # linked transfer
    king = keys["FRESH MART SPRINGFIELD"]
    assert (king["count"], king["sum_cents"]) == (2, -4710)
    [variant] = king["variants"]
    assert len(variant["ids"]) == 2 and data["FRESH MART #5001 SPRINGFIELD IL"] in variant["ids"]
    p = client.get("/api/review/progress").json()
    assert (p["total"], p["auto"], p["transfers"], p["unprocessed"], p["processed"]) == (
        6,
        1,
        2,
        3,
        3,
    )
    assert [a["account_id"] for a in p["accounts"]] == [data["checking"], data["savings"]]


def test_grid_filters_and_totals(client: TestClient, data: dict[str, int]) -> None:
    all_ = _txns(client)
    t = all_["totals"]
    assert (t["count"], t["pending_count"]) == (6, 1)
    assert t["income_cents"] == 100000
    assert t["spending_cents"] == -(4210 + 950)
    assert t["transfers_cents"] == 10000  # outflow side only
    assert t["net_cents"] == t["income_cents"] + t["spending_cents"]

    assert _txns(client, transfer=True)["total"] == 2
    assert _txns(client, transfer=False)["total"] == 4
    assert _txns(client, label_state="auto")["total"] == 1
    assert _txns(client, uncategorized=True)["total"] == 3  # transfers aren't uncategorized
    assert _txns(client, category_id=_cat_id(client, "Paycheck"))["total"] == 1
    assert _txns(client, normalized_key="FRESH MART SPRINGFIELD")["total"] == 2
    assert _txns(client, amount_min=-5000, amount_max=-1000)["total"] == 1
    combo = _txns(client, account_id=data["checking"], transfer=False, amount_max=0)
    assert combo["total"] == 3 and combo["totals"]["spending_cents"] == -(4210 + 950)

    wendy = data["WENDY'S #88 SPRINGFIELD IL"]
    client.put(f"/api/transactions/{wendy}/note", json={"note": "lunch with Sam"})
    assert [r["id"] for r in _txns(client, q="with sam")["items"]] == [wendy]
    payee = client.post("/api/payees", json={"name": "Wendy's"}).json()["id"]
    client.post("/api/labels", json={"ids": [wendy], "payee_id": payee})
    assert [r["id"] for r in _txns(client, payee_id=payee)["items"]] == [wendy]
    assert _txns(client, q="wendy's")["total"] == 1
    tag = client.post("/api/tags", json={"name": "fast"}).json()["id"]
    client.post("/api/labels", json={"ids": [wendy], "add_tag_ids": [tag]})
    assert [r["id"] for r in _txns(client, tag_id=tag)["items"]] == [wendy]

    by_amount = [r["amount_cents"] for r in _txns(client, sort="amount", dir="asc")["items"]]
    assert by_amount == sorted(by_amount)
    by_desc = [r["raw_description"] for r in _txns(client, sort="description", dir="desc")["items"]]
    assert by_desc == sorted(by_desc, reverse=True)


def _two_steam_rows(client: TestClient) -> list[int]:
    make_account(client, "0007")
    _import(
        client,
        "Chase0007_Activity_a.csv",
        bank_line("01/05/2026", "STEAM GAMES", "-20.00", balance="980.00"),
        bank_line("01/06/2026", "STEAM GAMES", "-5.00", balance="975.00"),
    )
    return [t["id"] for t in _txns(client, normalized_key="STEAM GAMES")["items"]]


def _steam_rule(client: TestClient, **sets: object) -> dict:  # type: ignore[type-arg]
    res = client.post("/api/rules", json={"name": "Steam", "match_value": "STEAM"} | sets)
    assert res.status_code == 201, res.text
    return res.json()  # type: ignore[no-any-return]


def test_delete_category_group_uncategorizes_and_reports(client: TestClient) -> None:
    # FEAT-0017
    ids = _two_steam_rows(client)
    g = client.post("/api/category-groups", json={"name": "Fun", "kind": "expense"}).json()
    games = client.post("/api/categories", json={"group_id": g["id"], "name": "Games"}).json()
    payee = client.post("/api/payees", json={"name": "Steam"}).json()
    client.post(
        "/api/labels", json={"ids": ids, "category_id": games["id"], "payee_id": payee["id"]}
    )
    only_cat = _steam_rule(client, set_category_id=games["id"])
    both = _steam_rule(
        client, name="Steam 2", set_category_id=games["id"], set_payee_id=payee["id"]
    )
    assert (
        client.put(f"/api/budgets/2026-01/{games['id']}", json={"amount_cents": 1000}).status_code
        == 200
    )

    impact = client.get(f"/api/category-groups/{g['id']}/impact").json()
    assert impact == {"categories": 1, "transactions": 2, "rules": 2, "budgets": 1}
    assert client.delete(f"/api/category-groups/{g['id']}").status_code == 204

    rows = {t["id"]: t for t in _txns(client, normalized_key="STEAM GAMES")["items"]}
    assert all(rows[i]["category_id"] is None for i in ids)
    assert all(rows[i]["payee_id"] == payee["id"] for i in ids)
    assert all(rows[i]["label_state"] == "reviewed" for i in ids)  # labelled by hand: kept
    rules = {r["id"]: r for r in client.get("/api/rules").json()}
    assert rules[only_cat["id"]]["enabled"] is False  # nothing left to set
    assert rules[both["id"]]["enabled"] is True and rules[both["id"]]["set_category_id"] is None
    assert client.get("/api/budgets", params={"month": "2026-01"}).json()["budgeted_cents"] == 0
    assert all(x["id"] != g["id"] for x in client.get("/api/categories").json())


def test_delete_unknown_category_group_is_404(client: TestClient) -> None:
    assert client.delete("/api/category-groups/999").status_code == 404
    assert client.get("/api/category-groups/999/impact").status_code == 404


def test_delete_category_group_keeps_manual_labels_of_reviewed_rows(client: TestClient) -> None:
    # FEAT-0017 review: rows were sent to "unprocessed" and re-run through the rules, so a
    # reviewed row with no matching rule lost its payee and tags.
    ids = _two_steam_rows(client)
    g = client.post("/api/category-groups", json={"name": "Fun", "kind": "expense"}).json()
    games = client.post("/api/categories", json={"group_id": g["id"], "name": "Games"}).json()
    payee = client.post("/api/payees", json={"name": "Steam"}).json()
    tag = client.post("/api/tags", json={"name": "kids"}).json()
    client.post(
        "/api/labels",
        json={
            "ids": ids,
            "category_id": games["id"],
            "payee_id": payee["id"],
            "add_tag_ids": [tag["id"]],
        },
    )
    assert client.delete(f"/api/category-groups/{g['id']}").status_code == 204
    rows = {t["id"]: t for t in _txns(client, normalized_key="STEAM GAMES")["items"]}
    for i in ids:
        r = rows[i]
        assert (r["category_id"], r["payee_id"], r["label_state"]) == (
            None,
            payee["id"],
            "reviewed",
        )
        assert r["tag_ids"] == [tag["id"]]
