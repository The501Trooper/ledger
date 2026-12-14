"""HTTP API for analytics, and agreement with the Grid totals (M4)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.helpers import add_rows, bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _cat_id(client: TestClient, name: str) -> tuple[int, int]:
    for g in client.get("/api/categories").json():
        for c in g["categories"]:
            if c["name"] == name:
                return int(c["id"]), int(g["id"])
    raise AssertionError(name)


@pytest.fixture
def data(client: TestClient) -> int:
    acct = make_account(client, "0001")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("01/05/2026", "ACME PAYROLL", "1000.00", "ACH_CREDIT", "1000.00"),
        bank_line("01/10/2026", "FRESH MART #1", "-50.00", balance="950.00"),
        bank_line("01/12/2026", "FRESH MART REFUND", "10.00", "MISC_CREDIT", "960.00"),
        bank_line("02/15/2026", "WENDY'S #88", "-9.50", balance="950.50"),
        bank_line("02/16/2026", "SOMETHING PENDING", "-7.00"),
    )
    items = client.get("/api/transactions").json()["items"]
    ids = [t["id"] for t in items if t["raw_description"].startswith("FRESH")]
    groceries, _ = _cat_id(client, "Groceries")
    client.post("/api/labels", json={"ids": ids, "category_id": groceries})
    return acct


def test_summary_and_monthly(client: TestClient, data: int) -> None:
    s = client.get("/api/analytics/summary").json()
    assert (s["income_cents"], s["spending_cents"], s["net_cents"]) == (100000, -4950, 95050)
    assert (s["pending_count"], s["pending_cents"]) == (1, -700)
    months = client.get(
        "/api/analytics/monthly", params={"start": "2026-01-01", "end": "2026-03-31"}
    ).json()
    assert [m["month"] for m in months] == ["2026-01", "2026-02", "2026-03"]
    assert months[0]["savings_rate"] == pytest.approx(96000 / 100000)
    bad = client.get("/api/analytics/summary", params={"start": "2026-02-01", "end": "2026-01-01"})
    assert bad.status_code == 422


def test_spending_and_trend(client: TestClient, data: int) -> None:
    b = client.get(
        "/api/analytics/spending",
        params={
            "start": "2026-02-01",
            "end": "2026-02-28",
            "prev_start": "2026-01-01",
            "prev_end": "2026-01-31",
        },
    ).json()
    assert (b["total_cents"], b["prev_total_cents"]) == (-950, -4000)
    names = [n["name"] for n in b["nodes"]]
    assert names == ["Food", "Uncategorized"] or names == ["Uncategorized", "Food"]
    assert b["nodes"][-1]["name"] == "Uncategorized"
    trend = client.get("/api/analytics/trend").json()
    assert {(t["month"], t["group"], t["amount_cents"]) for t in trend} == {
        ("2026-01", "Food", -4000),
        ("2026-02", "Uncategorized", -950),
    }


def test_grid_totals_agree_with_summary(client: TestClient, data: int) -> None:
    params = {"start": "2026-01-01", "end": "2026-02-28", "account_id": data}
    s = client.get("/api/analytics/summary", params=params).json()
    t = client.get("/api/transactions", params=params).json()["totals"]
    assert (t["income_cents"], t["spending_cents"], t["net_cents"]) == (
        s["income_cents"],
        s["spending_cents"],
        s["net_cents"],
    )
    # The refund is in an expense category, so it nets against spending, not income.
    assert t["income_cents"] == 100000


def test_category_group_filter(client: TestClient, data: int) -> None:
    _, food = _cat_id(client, "Groceries")
    rows = client.get("/api/transactions", params={"category_group_id": food}).json()
    assert rows["total"] == 2 and rows["totals"]["spending_cents"] == -4000


def test_balances_route(client: TestClient, data: int) -> None:
    b = client.get("/api/analytics/balances").json()
    [acct] = b["accounts"]
    assert (acct["account_id"], acct["source"], acct["end_cents"], acct["pending_cents"]) == (
        data,
        "bank",
        95050,
        -700,
    )
    assert acct["points"][-1] == {"date": "2026-02-15", "balance_cents": 95050}
    assert b["net_worth"][-1] == {"date": "2026-02-15", "balance_cents": 95050}
    assert (b["start"], b["end"], b["external"]) == ("2026-01-05", "2026-02-15", [])
    bad = client.get("/api/analytics/balances", params={"start": "2026-02-01", "end": "2026-01-01"})
    assert bad.status_code == 422


def test_grid_totals_skip_liability_rows(client: TestClient, session: Session, data: int) -> None:
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    add_rows(
        session,
        loan,
        [(date(2026, 1, 1), "New loan", -1500000), (date(2026, 1, 5), "Payment", 30000)],
    )
    params = {"start": "2026-01-01", "end": "2026-02-28"}
    before = client.get("/api/transactions", params={**params, "account_id": data}).json()
    res = client.get("/api/transactions", params=params).json()
    # The Grid still lists the loan rows; its totals ignore them.
    assert res["total"] == before["total"] + 2
    t, b = res["totals"], before["totals"]
    assert (t["income_cents"], t["spending_cents"], t["net_cents"]) == (
        b["income_cents"],
        b["spending_cents"],
        b["net_cents"],
    )
    assert t["income_cents"] + t["spending_cents"] == t["net_cents"]
