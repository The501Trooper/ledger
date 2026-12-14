"""FEAT-0013 backend: select-all-filtered ids, secondary sort, reorder impact, group monthly."""

from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, *lines: str) -> None:
    make_account(client, "0001")
    [p] = preview(client, ("Chase0001_Activity_a.csv", bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _cat(client: TestClient, name: str) -> int:
    return next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == name
    )


def test_all_ids_cover_every_filtered_page(client: TestClient) -> None:
    _import(
        client,
        *[
            bank_line(f"03/{d:02d}/2026", f"SHOP {d}", "-1.00", balance=f"{100 - d}.00")
            for d in range(1, 9)
        ],
        bank_line("03/20/2026", "PAYROLL", "50.00", "ACH_CREDIT", "142.00"),
    )
    page = client.get(
        "/api/transactions", params={"q": "SHOP", "limit": 3, "with_ids": True}
    ).json()
    assert len(page["items"]) == 3 and page["total"] == 8
    assert len(page["all_ids"]) == 8
    assert client.get("/api/transactions", params={"limit": 3}).json()["all_ids"] is None


def test_secondary_sort(client: TestClient) -> None:
    _import(
        client,
        bank_line("03/01/2026", "B", "-5.00", balance="95.00"),
        bank_line("03/02/2026", "A", "-5.00", balance="90.00"),
        bank_line("03/03/2026", "C", "-1.00", balance="89.00"),
    )
    items = client.get(
        "/api/transactions",
        params={"sort": "amount", "dir": "asc", "sort2": "description", "dir2": "asc"},
    ).json()["items"]
    assert [t["raw_description"] for t in items] == ["A", "B", "C"]
    items = client.get(
        "/api/transactions",
        params={"sort": "amount", "dir": "asc", "sort2": "description", "dir2": "desc"},
    ).json()["items"]
    assert [t["raw_description"] for t in items] == ["B", "A", "C"]


def test_reorder_reports_how_many_labels_changed(client: TestClient) -> None:
    _import(
        client,
        bank_line("03/02/2026", "FRESH MART #5001", "-42.10", balance="957.90"),
        bank_line("03/03/2026", "FRESH MART FUEL #214", "-30.00", balance="927.90"),
    )

    def rule(name: str, value: str, cat: str) -> int:
        r = client.post(
            "/api/rules",
            json={
                "name": name,
                "match_field": "raw_description",
                "match_op": "contains",
                "match_value": value,
                "set_category_id": _cat(client, cat),
            },
        )
        assert r.status_code == 201, r.text
        return int(r.json()["id"])

    a = rule("King", "FRESH MART", "Groceries")
    b = rule("Fuel", "FRESH MART FUEL", "Gas")
    ids = [r["id"] for r in client.get("/api/rules").json()]
    new = [i for i in ids if i not in (a, b)] + [b, a]
    res = client.put("/api/rules/order", json={"ids": new}).json()
    assert [r["id"] for r in res["rules"]] == new
    assert res["changed"] == 1  # the fuel row moves from King to Fuel
    assert client.put("/api/rules/order", json={"ids": new}).json()["changed"] == 0


def test_group_monthly_series(client: TestClient) -> None:
    _import(
        client,
        bank_line("01/05/2026", "ZED CAFE #1", "-4.00", balance="96.00"),
        bank_line("01/20/2026", "ZED CAFE #2", "-6.00", balance="90.00"),
        bank_line("03/02/2026", "ZED CAFE #3", "-5.00", balance="85.00"),
    )
    g = next(g for g in client.get("/api/review/groups").json() if g["key"].startswith("ZED CAFE"))
    assert g["monthly"] == [
        {"month": "2026-01", "cents": -1000, "count": 2},
        {"month": "2026-02", "cents": 0, "count": 0},
        {"month": "2026-03", "cents": -500, "count": 1},
    ]


def test_all_ids_are_withheld_beyond_the_cap(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # Review: beyond the cap the ids were an arbitrary subset labelled "all", and the cap
    # (20,000) exceeded the bulk-label limit (10,000).
    import ledger.api.transactions as tx
    from ledger.api.schemas import MAX_BULK_IDS

    assert tx.ALL_IDS_CAP == MAX_BULK_IDS  # select-all never exceeds what bulk actions accept
    _import(
        client,
        *[
            bank_line(f"03/{d:02d}/2026", f"SHOP {d}", "-1.00", balance=f"{100 - d}.00")
            for d in range(1, 9)
        ],
    )
    monkeypatch.setattr(tx, "ALL_IDS_CAP", 3)
    page = client.get("/api/transactions", params={"with_ids": True, "limit": 2}).json()
    assert page["total"] == 8
    assert (page["all_ids"], page["all_ids_capped"]) == (None, True)
    monkeypatch.setattr(tx, "ALL_IDS_CAP", 8)
    page = client.get("/api/transactions", params={"with_ids": True, "limit": 2}).json()
    assert (len(page["all_ids"]), page["all_ids_capped"]) == (8, False)
