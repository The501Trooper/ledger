"""Account-group scope (FEAT-0016): crossing transfers count, internal ones don't."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.models import Transaction, Transfer
from tests.helpers import add_rows, bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _xfer(day: str, to_from: str, kind: str, last4: str, ref: str, amount: str, bal: str) -> str:
    return bank_line(
        day,
        f"Online Transfer {to_from} {kind} ...{last4} transaction#: {ref}",
        amount,
        "ACCT_XFER",
        bal,
    )


def _group(client: TestClient, name: str, ids: list[int]) -> int:
    r = client.post("/api/account-groups", json={"name": name, "account_ids": ids})
    assert r.status_code == 201, r.text
    return int(r.json()["id"])


@pytest.fixture
def world(client: TestClient) -> dict[str, int]:
    """Joint = J1 checking 0001 + J2 savings 0002; Pat = C1 checking 0003; Sam = external 8106.

    J1: grocery -50, J1->J2 100 (internal), J1->C1 30 (allowance), J1->Sam 20, C1->J1 5.
    C1: coffee -12.
    """
    j1, j2 = make_account(client, "0001"), make_account(client, "0002", kind="savings")
    c1, mm = make_account(client, "0003"), make_account(client, "8106", kind="external")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line(
            "01/20/2026",
            "Online Transfer from CHK ...0003 transaction#: 3",
            "5.00",
            "ACCT_XFER",
            "805.00",
        ),
        _xfer("01/14/2026", "to", "CHK", "8106", "4 01/14", "-20.00", "800.00"),
        _xfer("01/12/2026", "to", "CHK", "0003", "2 01/12", "-30.00", "820.00"),
        _xfer("01/10/2026", "to", "SAV", "0002", "1 01/10", "-100.00", "850.00"),
        bank_line("01/05/2026", "FRESH MART", "-50.00", balance="950.00"),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        _xfer("01/10/2026", "from", "CHK", "0001", "1", "100.00", "100.00"),
    )
    _import(
        client,
        "Chase0003_Activity_a.csv",
        _xfer("01/20/2026", "to", "CHK", "0001", "3 01/20", "-5.00", "13.00"),
        bank_line("01/15/2026", "COFFEE", "-12.00", balance="18.00"),
        _xfer("01/12/2026", "from", "CHK", "0001", "2", "30.00", "30.00"),
    )
    return {
        "j1": j1,
        "j2": j2,
        "c1": c1,
        "mm": mm,
        "joint": _group(client, "Joint", [j1, j2]),
        "cd": _group(client, "Pat", [c1]),
        "both": _group(client, "Both", [j1, j2, c1]),
    }


def _summary(client: TestClient, **q: object) -> dict:  # type: ignore[type-arg]
    r = client.get("/api/analytics/summary", params=q)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def test_fixture_links_every_transfer(client: TestClient, world: dict[str, int]) -> None:
    assert client.get("/api/transfers/unpaired").json() == []


def test_joint_counts_crossing_transfers(client: TestClient, world: dict[str, int]) -> None:
    s = _summary(client, group_id=world["joint"])
    # spending: grocery -50, allowance -30, to Sam -20; income: +5 from C1
    assert (s["spending_cents"], s["income_cents"]) == (-10000, 500)
    assert (s["moved_out_cents"], s["moved_in_cents"]) == (5000, 500)
    assert s["transfers_count"] == 2  # J1->J2, both sides; internal
    assert s["uncategorized_count"] == 1  # the grocery row; moved rows aren't "uncategorized"


def test_union_invariant(client: TestClient, world: dict[str, int]) -> None:
    j, c, both = (_summary(client, group_id=world[g]) for g in ("joint", "cd", "both"))
    # J<->C transfers: 30 out of J (into C), 5 out of C (into J)
    assert j["spending_cents"] + c["spending_cents"] + 3000 + 500 == both["spending_cents"]
    assert j["income_cents"] + c["income_cents"] - 3000 - 500 == both["income_cents"]
    assert j["net_cents"] + c["net_cents"] == both["net_cents"]


def test_external_member_keeps_transfer_internal(client: TestClient, world: dict[str, int]) -> None:
    g = _group(client, "J+Sam", [world["j1"], world["j2"], world["mm"]])
    s = _summary(client, group_id=g)
    assert s["moved_out_cents"] == 3000  # only the allowance to C1


def test_all_accounts_and_single_account_unchanged(
    client: TestClient, world: dict[str, int]
) -> None:
    s = _summary(client)
    assert (s["moved_in_cents"], s["moved_out_cents"]) == (0, 0)
    assert s["spending_cents"] == -6200  # grocery + coffee; every transfer excluded
    one = _summary(client, account_id=world["j1"])
    assert (one["spending_cents"], one["moved_out_cents"]) == (-5000, 0)


def test_group_and_account_together_is_422(client: TestClient, world: dict[str, int]) -> None:
    r = client.get(
        "/api/analytics/summary", params={"group_id": world["joint"], "account_id": world["j1"]}
    )
    assert r.status_code == 422
    assert client.get("/api/analytics/summary", params={"group_id": 999}).status_code == 404


def test_pending_and_dismissed_never_cross(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    _import(
        client,
        "Chase0001_Activity_b.csv",
        _xfer(
            "01/25/2026", "to", "CHK", "0003", "9 01/25", "-7.00", None
        ),  # pending  # type: ignore[arg-type]
    )
    allowance = session.scalar(
        select(Transaction).where(
            Transaction.account_id == world["j1"], Transaction.amount_cents == -3000
        )
    )
    assert allowance is not None
    allowance.dismissed_at = datetime(2026, 1, 30)
    session.commit()
    assert _summary(client, group_id=world["joint"])["moved_out_cents"] == 2000  # only Sam's 20


def test_monthly_matches_summary_under_group(client: TestClient, world: dict[str, int]) -> None:
    q = {"group_id": world["joint"]}
    months = client.get("/api/analytics/monthly", params=q).json()
    s = _summary(client, **q)
    assert sum(m["spending_cents"] for m in months) == s["spending_cents"]
    assert sum(m["income_cents"] for m in months) == s["income_cents"]
    assert sum(m["transfers_count"] for m in months) == 1  # outflow side of J1->J2 only
    assert sum(m["moved_out_cents"] for m in months) == 5000


def test_spending_has_moved_out_node(client: TestClient, world: dict[str, int]) -> None:
    b = client.get("/api/analytics/spending", params={"group_id": world["joint"]}).json()
    moved = next(n for n in b["nodes"] if n["kind"] == "moved_out")
    assert moved["name"] == "Moved out of Joint" and moved["amount_cents"] == -5000
    kids = {(c["kind"], c["id"], c["amount_cents"]) for c in moved["children"]}
    assert kids == {("account", world["c1"], -3000), ("account", world["mm"], -2000)}
    assert b["total_cents"] == -10000 and b["count"] == 3
    assert [n["kind"] for n in b["nodes"]][-2:] == ["moved_out", "uncategorized"]
    assert {p["name"] for p in b["top_payees"] if p["kind"] == "moved"} == {
        "→ Acct 0003",
        "→ Acct 8106",
    }


def test_spending_moved_out_has_previous_period(client: TestClient, world: dict[str, int]) -> None:
    q = {"group_id": world["joint"], "start": "2026-02-01", "end": "2026-02-28"}
    b = client.get(
        "/api/analytics/spending", params=q | {"prev_start": "2026-01-01", "prev_end": "2026-01-31"}
    ).json()
    moved = next(n for n in b["nodes"] if n["kind"] == "moved_out")
    assert (moved["amount_cents"], moved["prev_cents"]) == (0, -5000)
    assert b["prev_total_cents"] == -10000


def test_trend_has_moved_out_series(client: TestClient, world: dict[str, int]) -> None:
    pts = client.get("/api/analytics/trend", params={"group_id": world["joint"]}).json()
    assert sum(p["amount_cents"] for p in pts if p["kind"] == "moved_out") == -5000
    assert {p["kind"] for p in pts} == {"moved_out", "uncategorized"}
    assert all(p["kind"] != "moved_out" for p in client.get("/api/analytics/trend").json())


def test_balances_follow_the_group(client: TestClient, world: dict[str, int]) -> None:
    b = client.get("/api/analytics/balances", params={"group_id": world["joint"]}).json()
    assert {a["last4"] for a in b["accounts"]} == {"0001", "0002"}
    assert b["net_worth"][-1]["balance_cents"] == 80500 + 10000
    cd = client.get("/api/analytics/balances", params={"group_id": world["cd"]}).json()
    assert [a["last4"] for a in cd["accounts"]] == ["0003"]


def test_recurring_totals_follow_the_group(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    from ledger.recurring import service as recurring

    _import(
        client,
        "Chase0003_Activity_b.csv",
        bank_line("04/03/2026", "STREAMFLIX", "-9.99", balance="-16.97"),
        bank_line("03/03/2026", "STREAMFLIX", "-9.99", balance="-6.98"),
        bank_line("02/03/2026", "STREAMFLIX", "-9.99", balance="3.01"),
    )
    recurring.detect_all(session)
    session.commit()
    [s] = [s for s in client.get("/api/recurring").json()["series"] if s["name"] == "STREAMFLIX"]
    client.post(f"/api/recurring/{s['id']}/state", json={"state": "confirmed"})
    cd = client.get("/api/recurring", params={"group_id": world["cd"]}).json()
    joint = client.get("/api/recurring", params={"group_id": world["joint"]}).json()
    assert cd["confirmed_monthly_cents"] == -999 and joint["confirmed_monthly_cents"] == 0
    assert [x["in_scope"] for x in cd["series"] if x["id"] == s["id"]] == [True]
    assert [x["in_scope"] for x in joint["series"] if x["id"] == s["id"]] == [False]
    assert client.get("/api/recurring", params={"group_id": 999}).status_code == 404


@pytest.mark.parametrize(
    "params,figure",
    [
        ({}, "spending"),
        ({"kind": "spending"}, "spending"),
        ({"kind": "income"}, "income"),
        ({}, "income"),
    ],
)
def test_grid_footer_matches_group_figures(
    client: TestClient, world: dict[str, int], params: dict[str, str], figure: str
) -> None:
    q = {"group_id": world["joint"], "status": "posted", "transfer": "false", **params}
    page = client.get("/api/transactions", params=q)
    assert page.status_code == 200, page.text
    t = page.json()["totals"]
    s = _summary(client, group_id=world["joint"])
    assert t[f"{figure}_cents"] == s[f"{figure}_cents"]
    if not params:
        assert t["count"] == 4  # grocery, allowance, to Sam, from C1; nothing internal
        assert (t["transfers_count"], t["transfers_cents"]) == (0, 0)


def test_grid_moved_to_account(client: TestClient, world: dict[str, int]) -> None:
    q = {"group_id": world["joint"], "moved_to_account_id": world["c1"], "status": "posted"}
    page = client.get("/api/transactions", params=q).json()
    assert sorted(r["amount_cents"] for r in page["items"]) == [-3000, 500]
    assert (
        client.get("/api/transactions", params={"moved_to_account_id": world["c1"]}).status_code
        == 422
    )
    both = {"group_id": world["joint"], "account_id": world["j1"]}
    assert client.get("/api/transactions", params=both).status_code == 422


def test_grid_group_without_filters_leaves_internal_transfers_out(
    client: TestClient, world: dict[str, int]
) -> None:
    t = client.get("/api/transactions", params={"group_id": world["joint"]}).json()["totals"]
    assert t["count"] == 4 and t["spending_cents"] == -10000


def test_grid_only_moved_rows(client: TestClient, world: dict[str, int]) -> None:
    q = {"group_id": world["joint"], "moved": "true", "kind": "spending", "status": "posted"}
    t = client.get("/api/transactions", params=q).json()["totals"]
    assert (t["count"], t["spending_cents"]) == (2, -5000)  # = the "Moved out of Joint" node
    q["moved"] = "false"
    assert (
        client.get("/api/transactions", params=q).json()["totals"]["spending_cents"] == -5000
    )  # grocery
    assert client.get("/api/transactions", params={"moved": "true"}).status_code == 422


def test_label_drills_skip_moved_rows_under_a_group(
    client: TestClient, world: dict[str, int]
) -> None:
    # Review: transfer rows can carry labels (rules label any non-reviewed row), but under
    # a group they count only as money moved, so a category or payee drill must skip them.
    groc = next(
        c["id"]
        for g in client.get("/api/categories").json()
        for c in g["categories"]
        if c["name"] == "Groceries"
    )
    payee = client.post("/api/payees", json={"name": "Shop"}).json()["id"]
    j1 = client.get("/api/transactions", params={"account_id": world["j1"]}).json()["items"]
    client.post(
        "/api/labels", json={"ids": [t["id"] for t in j1], "category_id": groc, "payee_id": payee}
    )
    base = {"group_id": world["joint"], "status": "posted", "kind": "spending"}
    for extra in ({"category_id": groc}, {"payee_id": payee}, {"normalized_key": "FRESH MART"}):
        t = client.get("/api/transactions", params=base | extra).json()["totals"]
        assert t["spending_cents"] == -5000, extra  # the grocery row only
    b = client.get("/api/analytics/spending", params={"group_id": world["joint"]}).json()
    [grp] = [n for n in b["nodes"] if n["kind"] == "group"]
    assert grp["amount_cents"] == -5000
    t = client.get("/api/transactions", params=base | {"category_group_id": grp["id"]}).json()[
        "totals"
    ]
    assert t["spending_cents"] == -5000


def test_group_payment_to_a_non_member_loan_is_moved_out(
    client: TestClient, session: Session
) -> None:
    chk = make_account(client, "0001")
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    [pay] = add_rows(session, chk, [(date(2026, 3, 5), "LOAN PAYMENT", -30000)])
    [credit] = add_rows(session, loan, [(date(2026, 3, 5), "Payment", 30000)])
    session.add(Transfer(from_txn_id=pay, to_txn_id=credit, method="loan"))
    session.commit()
    g = _group(client, "Mine", [chk])
    s = _summary(client, group_id=g)
    assert (s["income_cents"], s["spending_cents"]) == (0, -30000)
    assert (s["moved_out_cents"], s["moved_in_cents"], s["count"]) == (30000, 0, 1)
    assert s["income_cents"] + s["spending_cents"] == s["net_cents"]
