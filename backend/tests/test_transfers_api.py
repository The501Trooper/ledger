from fastapi.testclient import TestClient

from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _setup(client: TestClient) -> dict[str, int]:
    ids = {
        "chk": make_account(client, "0001"),
        "sav": make_account(client, "0002", kind="savings"),
        "ext": make_account(client, "8106", kind="external"),
    }
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "03/05/2026",
            "Online Transfer to CHK ...8106 transaction#: 9 03/05",
            "-20.00",
            "ACCT_XFER",
            balance="880.00",
        ),
        bank_line("03/04/2026", "CASH MOVE", "-30.00", "MISC_DEBIT", balance="900.00"),
        bank_line(
            "03/02/2026",
            "Online Transfer to SAV ...0002 transaction#: 111 03/02",
            "-50.00",
            "ACCT_XFER",
            balance="930.00",
        ),
        bank_line(
            "03/01/2026",
            "Online Transfer to SAV ...0002 transaction#: 222 03/01",
            "-70.00",
            "ACCT_XFER",
            balance="980.00",
        ),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line("03/04/2026", "CASH IN", "30.00", "MISC_CREDIT", balance="80.00"),
        bank_line(
            "03/02/2026",
            "Online Transfer from CHK ...0001 transaction#: 111",
            "50.00",
            "ACCT_XFER",
            balance="50.00",
        ),
    )
    return ids


def test_list_transfers_with_sides(client: TestClient) -> None:
    _setup(client)
    transfers = client.get("/api/transfers").json()
    assert sorted(t["method"] for t in transfers) == ["external", "txn_id"]
    pair = next(t for t in transfers if t["method"] == "txn_id")
    assert pair["from_txn"]["amount_cents"] == -5000 and pair["to_txn"]["amount_cents"] == 5000
    assert pair["bank_ref"] == "111"
    ext = next(t for t in transfers if t["method"] == "external")
    assert ext["to_txn"] is None and ext["external_account_id"] is not None
    assert client.get("/api/transfers", params={"method": "external"}).json() == [ext]


def test_unpaired_with_suggestions(client: TestClient) -> None:
    _setup(client)
    unpaired = client.get("/api/transfers/unpaired").json()
    assert [u["txn"]["amount_cents"] for u in unpaired] == [-7000]
    assert unpaired[0]["suggestions"] == []


def test_manual_link_unlink_and_errors(client: TestClient) -> None:
    _setup(client)
    txns = {t["raw_description"]: t for t in client.get("/api/transactions").json()["items"]}
    out_, in_ = txns["CASH MOVE"], txns["CASH IN"]
    assert out_["transfer_id"] is None and out_["not_transfer"] is False
    res = client.post("/api/transfers", json={"txn_id": out_["id"], "counterpart_id": in_["id"]})
    assert res.status_code == 201 and res.json()["method"] == "manual"
    tid = res.json()["id"]
    again = client.post("/api/transfers", json={"txn_id": out_["id"], "counterpart_id": in_["id"]})
    assert again.status_code == 400 and "already" in again.json()["detail"]
    listed = {t["raw_description"]: t for t in client.get("/api/transactions").json()["items"]}
    assert listed["CASH MOVE"]["transfer_id"] == tid
    assert listed["CASH MOVE"]["transfer_method"] == "manual"
    assert client.delete(f"/api/transfers/{tid}").status_code == 204
    assert client.delete(f"/api/transfers/{tid}").status_code == 404
    assert (
        client.post(
            "/api/transfers", json={"txn_id": 99999, "counterpart_id": in_["id"]}
        ).status_code
        == 404
    )


def test_link_to_external_and_not_transfer(client: TestClient) -> None:
    ids = _setup(client)
    lone = client.get("/api/transfers/unpaired").json()[0]["txn"]
    res = client.post(
        "/api/transfers", json={"txn_id": lone["id"], "external_account_id": ids["ext"]}
    )
    assert res.status_code == 201 and res.json()["external_account_id"] == ids["ext"]
    assert client.get("/api/transfers/unpaired").json() == []
    client.delete(f"/api/transfers/{res.json()['id']}")
    res = client.put(f"/api/transactions/{lone['id']}/not-transfer", json={"value": True})
    assert res.status_code == 200 and res.json()["not_transfer"] is True
    assert client.get("/api/transfers/unpaired").json() == []
    assert (
        client.put("/api/transactions/99999/not-transfer", json={"value": True}).status_code == 404
    )


def test_manual_link_to_liability(client: TestClient) -> None:
    ids = _setup(client)
    loan = client.post("/api/accounts", json={"name": "Car loan", "kind": "liability"}).json()
    lone = client.get("/api/transfers/unpaired").json()[0]["txn"]
    bad = client.post(
        "/api/transfers", json={"txn_id": lone["id"], "external_account_id": ids["sav"]}
    )
    assert bad.status_code == 400 and bad.json()["detail"] == "Choose an external or loan account"
    res = client.post(
        "/api/transfers", json={"txn_id": lone["id"], "external_account_id": loan["id"]}
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert (body["external_account_id"], body["method"]) == (loan["id"], "manual")
    assert client.get("/api/transfers/unpaired").json() == []


def test_rematch_endpoint(client: TestClient) -> None:
    _setup(client)
    assert client.post("/api/transfers/rematch").json() == {"created": 0}


def test_summary_counts(client: TestClient) -> None:
    ids = _setup(client)
    # the unpaired 03/01 row names savings ...0002, whose first row is 03/02 (FEAT-0022)
    assert client.get("/api/transfers/summary").json() == {
        "linked": 2,
        "unpaired": 1,
        "before_history": [{"account_id": ids["sav"], "first_date": "2026-03-02", "count": 1}],
    }
