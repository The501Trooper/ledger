"""Loan progress endpoint (FEAT-0018)."""

from fastapi.testclient import TestClient

from tests.helpers import FIX, bank_csv, bank_line, commit, make_account, preview

LOAN_HTM = "Loan_History_Synthetic.htm"
KEY = "example cu transfer"


def _liability(client: TestClient, name: str = "Car loan", key: str | None = KEY) -> int:
    res = client.post("/api/accounts", json={"last4": None, "name": name, "kind": "liability"})
    assert res.status_code == 201, res.text
    acct = int(res.json()["id"])
    if key:
        res = client.patch(f"/api/accounts/{acct}", json={"payment_match_key": key})
        assert res.status_code == 200, res.text
    return acct


def _valuation(client: TestClient, acct: int, as_of: str, cents: int) -> None:
    res = client.put(
        f"/api/accounts/{acct}/valuations", json={"as_of": as_of, "value_cents": cents}
    )
    assert res.status_code == 200, res.text


def _pay(day: str, amount: str = "-300.00", bal: str = "900.00") -> str:
    return bank_line(day, f"EXAMPLE CU TRANSFER {day[:5]}", amount, "ACH_DEBIT", bal)


def _import_chase(client: TestClient, *lines: str) -> None:
    [p] = preview(client, ("Chase0001_Activity_a.csv", bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _import_loan(client: TestClient, acct: int) -> None:
    [p] = preview(client, (LOAN_HTM, (FIX / LOAN_HTM).read_bytes()))
    [r] = commit(client, (p["token"], acct))
    assert r["ok"], r


def _get(client: TestClient, acct: int) -> dict:  # type: ignore[type-arg]
    res = client.get(f"/api/loans/{acct}")
    assert res.status_code == 200, res.text
    return res.json()  # type: ignore[no-any-return]


def test_progress_valuation_only(client: TestClient) -> None:
    make_account(client, "0001")
    loan = _liability(client, "Student loan")
    client.patch(f"/api/accounts/{loan}", json={"original_amount_cents": 2000000})
    _valuation(client, loan, "2026-01-01", -1200000)
    _import_chase(client, _pay("03/05/2026"), _pay("04/05/2026", bal="500.00"))
    d = _get(client, loan)
    assert d["current_cents"] == -1200000 and d["current_as_of"] == "2026-01-01"
    assert d["original_cents"] == 2000000
    assert d["paid_off_pct"] == 0.4
    assert d["parts"] is None
    assert d["linked"] == {
        "total_cents": 60000,
        "count": 2,
        "first_date": "2026-03-05",
        "last_date": "2026-04-05",
    }
    assert [(p["date"], p["amount_cents"], p["from_account_id"]) for p in d["payments"]] == [
        ("2026-04-05", 30000, d["payments"][0]["from_account_id"]),
        ("2026-03-05", 30000, d["payments"][1]["from_account_id"]),
    ]
    assert all(p["method"] == "loan" and p["from_account_id"] for p in d["payments"])


def test_progress_with_import(client: TestClient) -> None:
    chk = make_account(client, "0001")
    loan = _liability(client)
    _import_chase(client, _pay("08/14/2025", bal="500.00"), _pay("06/17/2025", bal="800.00"))
    _import_loan(client, loan)
    d = _get(client, loan)
    assert d["parts"] == {"principal_cents": 155105, "interest_cents": 17395, "fees_cents": 0}
    assert d["current_cents"] == -1344895
    assert d["linked"]["count"] == 2 and d["linked"]["total_cents"] == 60000
    pays = d["payments"]
    assert len(pays) == 6  # six payments; the "New loan" row is negative
    assert [p["date"] for p in pays] == sorted((p["date"] for p in pays), reverse=True)
    paired = {p["date"]: p for p in pays if p["from_account_id"] is not None}
    assert set(paired) == {"2025-08-15", "2025-06-16"}
    assert all(p["from_account_id"] == chk and p["method"] == "loan" for p in paired.values())
    assert paired["2025-08-15"]["principal_cents"] == 26340
    assert paired["2025-08-15"]["interest_cents"] == 3660
    unpaired = [p for p in pays if p["from_account_id"] is None]
    assert len(unpaired) == 4 and all(p["method"] is None for p in unpaired)


def test_progress_no_original(client: TestClient) -> None:
    loan = _liability(client, key=None)
    _valuation(client, loan, "2026-01-01", -500000)
    d = _get(client, loan)
    assert d["paid_off_pct"] is None and d["original_cents"] is None
    assert d["current_cents"] == -500000
    assert d["linked"] == {"total_cents": 0, "count": 0, "first_date": None, "last_date": None}
    assert d["payments"] == []


def test_progress_empty_loan(client: TestClient) -> None:
    d = _get(client, _liability(client, key=None))
    assert d["points"] == [] and d["current_cents"] is None and d["current_as_of"] is None


def test_progress_404_for_checking(client: TestClient) -> None:
    chk = make_account(client, "0001")
    assert client.get(f"/api/loans/{chk}").status_code == 404
    assert client.get("/api/loans/9999").status_code == 404


def test_paid_off_on(client: TestClient) -> None:
    loan = _liability(client, key=None)
    _valuation(client, loan, "2026-01-01", -100000)
    assert _get(client, loan)["paid_off_on"] is None
    _valuation(client, loan, "2026-03-01", 0)
    d = _get(client, loan)
    assert d["paid_off_on"] == "2026-03-01"
