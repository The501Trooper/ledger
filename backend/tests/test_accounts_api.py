from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.models import Import, Transaction
from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def test_create_list_update(client: TestClient) -> None:
    res = client.post("/api/accounts", json={"last4": "8101", "name": "Main", "kind": "checking"})
    assert res.status_code == 201
    acct = res.json()
    assert acct["is_tracked"] is True
    assert acct["opening_balance_cents"] == 0
    client.post("/api/accounts", json={"last4": "8106", "name": "Ext", "kind": "external"})
    listed = client.get("/api/accounts").json()
    assert [a["last4"] for a in listed] == ["8101", "8106"]
    assert listed[1]["is_tracked"] is False
    res = client.patch(
        f"/api/accounts/{acct['id']}", json={"name": "Primary", "opening_balance_cents": 12345}
    )
    assert res.json()["name"] == "Primary"
    assert res.json()["opening_balance_cents"] == 12345
    res = client.patch(f"/api/accounts/{acct['id']}", json={"kind": "external"})
    assert res.json()["is_tracked"] is False


def test_duplicate_last4_conflict(client: TestClient) -> None:
    body = {"last4": "8101", "name": "Main", "kind": "checking"}
    client.post("/api/accounts", json=body)
    assert client.post("/api/accounts", json=body).status_code == 409


def test_validation(client: TestClient) -> None:
    assert (
        client.post(
            "/api/accounts", json={"last4": "37", "name": "x", "kind": "checking"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/accounts", json={"last4": "8101", "name": "x", "kind": "brokerage"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/accounts", json={"last4": "8101", "name": "", "kind": "checking"}
        ).status_code
        == 422
    )


def test_patch_missing_is_404(client: TestClient) -> None:
    assert client.patch("/api/accounts/999", json={"name": "x"}).status_code == 404


def test_patch_null_required_field_is_422(client: TestClient) -> None:
    acct = client.post("/api/accounts", json={"last4": "8101", "name": "Main", "kind": "checking"})
    assert (
        client.patch(f"/api/accounts/{acct.json()['id']}", json={"name": None}).status_code == 422
    )


def _import(client: TestClient, name: str, data: bytes) -> None:
    [p] = preview(client, (name, data))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


# --- loan accounts (FEAT-0018) ----------------------------------------------------------


def _liability(client: TestClient, **extra: object) -> dict:  # type: ignore[type-arg]
    res = client.post("/api/accounts", json={"name": "Home loan", "kind": "liability", **extra})
    assert res.status_code == 201, res.text
    return res.json()  # type: ignore[no-any-return]


def test_create_liability_without_last4(client: TestClient) -> None:
    acct = _liability(client, subtype="mortgage")
    assert acct["last4"] is None
    assert acct["subtype"] == "mortgage"
    _liability(client)  # a second one: nulls don't collide
    assert len(client.get("/api/accounts").json()) == 2


def test_checking_still_requires_last4(client: TestClient) -> None:
    res = client.post("/api/accounts", json={"name": "Main", "kind": "checking"})
    assert res.status_code == 422


def test_loan_fields_rejected_on_checking(client: TestClient) -> None:
    acct = client.post(
        "/api/accounts", json={"last4": "8101", "name": "Main", "kind": "checking"}
    ).json()
    res = client.patch(f"/api/accounts/{acct['id']}", json={"interest_rate_bps": 649})
    assert res.status_code == 422
    assert res.json()["detail"] == "Loan details are only for liability accounts"
    loan = _liability(client)
    res = client.patch(
        f"/api/accounts/{loan['id']}",
        json={
            "interest_rate_bps": 649,
            "original_amount_cents": 1000000,
            "opened_on": "2025-01-01",
        },
    )
    assert res.status_code == 200
    assert res.json()["interest_rate_bps"] == 649
    assert (
        client.patch(f"/api/accounts/{loan['id']}", json={"interest_rate_bps": 10001}).status_code
        == 422
    )
    assert (
        client.patch(f"/api/accounts/{loan['id']}", json={"original_amount_cents": 0}).status_code
        == 422
    )
    cleared = client.patch(f"/api/accounts/{loan['id']}", json={"interest_rate_bps": None})
    assert cleared.status_code == 200 and cleared.json()["interest_rate_bps"] is None


def test_match_key_normalized_and_rematch_links(client: TestClient) -> None:
    chk = make_account(client, "0001")
    loan = _liability(client)
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_csv(
            bank_line("03/05/2026", "EXAMPLE CU TRANSFER 0305", "-300.00", "ACH_DEBIT", "100.00")
        ),
    )
    res = client.patch(
        f"/api/accounts/{loan['id']}", json={"payment_match_key": " example  cu transfer"}
    )
    assert res.json()["payment_match_key"] == "EXAMPLE CU TRANSFER"
    assert chk
    assert client.get("/api/transfers", params={"method": "loan"}).json() != []


def test_match_key_too_short_is_422(client: TestClient) -> None:
    loan = _liability(client)
    assert (
        client.patch(f"/api/accounts/{loan['id']}", json={"payment_match_key": "ab"}).status_code
        == 422
    )


def test_match_preview_counts(client: TestClient) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_csv(
            bank_line("03/05/2026", "EXAMPLE CU TRANSFER 0305", "-300.00", "ACH_DEBIT", "900.00"),
            bank_line("04/05/2026", "EXAMPLE CU TRANSFER 0405", "-300.00", "ACH_DEBIT", "500.00"),
            bank_line("04/06/2026", "EXAMPLE CU TRANSFER 0405", "-10.00", "ACH_DEBIT", "490.00"),
            bank_line("04/07/2026", "EXAMPLE CU REFUND", "20.00", "ACH_CREDIT", "510.00"),
            bank_line("04/08/2026", "OTHER STORE", "-5.00", "ACH_DEBIT", "505.00"),
        ),
    )
    res = client.get(f"/api/accounts/{loan['id']}/match-preview", params={"key": "example  cu"})
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 3
    assert len(body["samples"]) == 2  # distinct raw descriptions
    assert (
        client.get(f"/api/accounts/{loan['id']}/match-preview", params={"key": "nomatch"}).json()[
            "count"
        ]
        == 0
    )


def test_valuation_crud(client: TestClient) -> None:
    loan = _liability(client)
    url = f"/api/accounts/{loan['id']}/valuations"
    assert client.put(url, json={"as_of": "2026-02-01", "value_cents": -90000}).status_code == 200
    client.put(url, json={"as_of": "2026-01-01", "value_cents": -100000, "note": "statement"})
    client.put(url, json={"as_of": "2026-02-01", "value_cents": -85000})  # upsert
    got = client.get(url).json()
    assert got == [
        {"as_of": "2026-01-01", "value_cents": -100000, "note": "statement"},
        {"as_of": "2026-02-01", "value_cents": -85000, "note": None},
    ]
    assert client.delete(f"{url}/2026-01-01").status_code == 204
    assert [v["as_of"] for v in client.get(url).json()] == ["2026-02-01"]


def test_valuation_on_checking_422(client: TestClient) -> None:
    chk = make_account(client, "0001")
    url = f"/api/accounts/{chk}/valuations"
    res = client.put(url, json={"as_of": "2026-02-01", "value_cents": -1})
    assert res.status_code == 422
    assert res.json()["detail"] == "Values can only be entered for liability accounts"
    assert client.get(url).status_code == 422


def test_one_normalizer_for_stored_key_and_preview(client: TestClient) -> None:
    make_account(client, "0001")
    loan = _liability(client)
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_csv(
            bank_line("03/05/2026", "ACME LOAN 0305 CA", "-10.00", "ACH_DEBIT", "90.00"),
            bank_line("04/05/2026", "ACME LOAN 0405 CA", "-10.00", "ACH_DEBIT", "80.00"),
        ),
    )
    raw = " acme  loan 0305 ca"
    preview_ = client.get(f"/api/accounts/{loan['id']}/match-preview", params={"key": raw}).json()
    stored = client.patch(f"/api/accounts/{loan['id']}", json={"payment_match_key": raw}).json()
    key = stored["payment_match_key"]
    assert key == "ACME LOAN"
    again = client.get(f"/api/accounts/{loan['id']}/match-preview", params={"key": key}).json()
    assert preview_["count"] == again["count"] == 2
    assert (
        client.patch(
            f"/api/accounts/{loan['id']}", json={"payment_match_key": "a 0305"}
        ).status_code
        == 422
    )


def test_imports_and_pending_list_for_account_without_last4(
    client: TestClient, session: Session
) -> None:
    loan = _liability(client)
    imp = Import(
        account_id=loan["id"],
        original_filename="loan.html",
        stored_path="x",
        sha256="0" * 64,
        parser="test",
    )
    session.add(imp)
    session.flush()
    session.add(
        Transaction(
            account_id=loan["id"],
            import_id=imp.id,
            posted_date=date(2026, 3, 5),
            raw_description="LOAN PENDING",
            amount_cents=100,
            dedupe_key="k",
            normalized_key="LOAN PENDING",
            status="pending",
        )
    )
    session.commit()
    res = client.get("/api/imports")
    assert res.status_code == 200
    assert res.json()[0]["account_last4"] is None
    pend = client.get("/api/review/pending")
    assert pend.status_code == 200, pend.text


def test_match_preview_counts_only_rows_the_matcher_would_link(
    client: TestClient, session: Session
) -> None:
    from ledger.models import Account, TransactionSplit, TransferExternalRejection
    from ledger.transfers import service as transfers
    from tests.helpers import add_rows

    chk = make_account(client, "0001")
    loan = _liability(client)["id"]
    boat = _liability(client, name="Boat loan")["id"]
    d = date(2026, 3, 5)
    free, dismissed, manual, rejected, split, both, mine = add_rows(
        session,
        chk,
        [
            (d, "EXAMPLE CU TRANSFER A", -30000),
            (d, "EXAMPLE CU TRANSFER B", -30000),
            (d, "EXAMPLE CU TRANSFER C", -30000),
            (d, "EXAMPLE CU TRANSFER D", -30000),
            (d, "EXAMPLE CU TRANSFER E", -30000),
            (d, "EXAMPLE CU TRANSFER BOAT", -30000),
            (d, "EXAMPLE CU TRANSFER G", -30000),
        ],
    )
    rows = {t.id: t for t in session.query(Transaction)}
    rows[dismissed].not_transfer = True
    rows[manual].transfer_manual = True
    session.add(TransferExternalRejection(txn_id=rejected, account_id=loan))
    session.add_all(
        [
            TransactionSplit(transaction_id=split, amount_cents=-10000),
            TransactionSplit(transaction_id=split, amount_cents=-20000),
        ]
    )
    boat_acct = session.get(Account, boat)
    assert boat_acct is not None
    boat_acct.payment_match_key = "EXAMPLE CU TRANSFER BOAT"  # no rematch
    session.commit()
    transfers.link(session, mine, None, loan)  # already this loan's: still counts
    session.commit()
    body = client.get(
        f"/api/accounts/{loan}/match-preview", params={"key": "example cu transfer"}
    ).json()
    assert body["count"] == 2
    assert body["samples"] == ["EXAMPLE CU TRANSFER A", "EXAMPLE CU TRANSFER G"]
    assert free and both
