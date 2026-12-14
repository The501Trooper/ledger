"""Analytics aggregates (spec §7). Counted rows = posted and not in a transfer."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.analytics import service
from ledger.analytics.service import Filters
from ledger.labels import service as labels
from ledger.models import Category, Payee, Tag, Transaction
from tests.helpers import add_rows, bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None
    return cid


@pytest.fixture
def data(client: TestClient, session: Session) -> dict[str, int]:
    acct = make_account(client, "0001")
    make_account(client, "0002", kind="savings")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_line("01/05/2026", "ACME PAYROLL", "1000.00", "ACH_CREDIT", "1000.00"),
        bank_line("01/10/2026", "FRESH MART #1", "-50.00", balance="950.00"),
        bank_line("01/12/2026", "FRESH MART REFUND", "10.00", "MISC_CREDIT", "960.00"),
        bank_line("01/15/2026", "WENDY'S #88", "-9.50", balance="950.50"),
        bank_line("01/16/2026", "VENMO CASHBACK", "5.00", "MISC_CREDIT", "955.50"),
        bank_line(
            "01/20/2026",
            "Online Transfer to SAV ...0002 transaction#: 77 01/20",
            "-100.00",
            "ACCT_XFER",
            "855.50",
        ),
        bank_line("03/03/2026", "STEAM PURCHASE", "-20.00", balance="835.50"),
        bank_line("03/04/2026", "PAYROLL CORRECTION", "-30.00", "ACH_DEBIT", "805.50"),
        bank_line("03/05/2026", "SOMETHING PENDING", "-7.00"),  # pending
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_line(
            "01/20/2026",
            "Online Transfer from CHK ...0001 transaction#: 77",
            "100.00",
            "ACCT_XFER",
            "100.00",
        ),
    )
    rows = {t.raw_description: t.id for t in session.scalars(select(Transaction))}
    steam = Payee(name="Steam")
    fun = Tag(name="fun")
    session.add_all([steam, fun])
    session.flush()
    groceries = _cat(session, "Groceries")
    labels.label(session, [rows["FRESH MART #1"], rows["FRESH MART REFUND"]], category_id=groceries)
    labels.label(
        session,
        [rows["STEAM PURCHASE"]],
        payee_id=steam.id,
        category_id=_cat(session, "Entertainment"),
        add_tag_ids=[fun.id],
    )
    labels.label(session, [rows["PAYROLL CORRECTION"]], category_id=_cat(session, "Paycheck"))
    session.commit()
    return {"acct": acct, "steam": steam.id, "fun": fun.id, **rows}


def test_summary_classifies_by_category_kind_and_reconciles(
    session: Session, data: dict[str, int]
) -> None:
    s = service.summary(session, Filters())
    assert s.income_cents == 100000 + 500 - 3000  # paycheck, uncategorized +, correction
    assert s.spending_cents == -5000 + 1000 - 950 - 2000  # refund nets against Groceries
    assert s.net_cents == s.income_cents + s.spending_cents == 90550
    raw = sum(
        t.amount_cents
        for t in session.scalars(select(Transaction))
        if t.status == "posted" and "Transfer" not in t.raw_description
    )
    assert s.net_cents == raw
    assert (s.count, s.uncategorized_count, s.uncategorized_cents) == (7, 2, -450)
    assert (s.transfers_count, s.transfers_out_cents) == (2, 10000)
    assert (s.pending_count, s.pending_cents) == (1, -700)


def test_summary_filters_by_account_and_dates(session: Session, data: dict[str, int]) -> None:
    jan = service.summary(session, Filters(date(2026, 1, 1), date(2026, 1, 31), data["acct"]))
    assert (jan.income_cents, jan.spending_cents) == (100500, -4950)
    other = service.summary(session, Filters(account_id=data["acct"] + 1))
    assert (other.count, other.net_cents, other.transfers_count) == (0, 0, 1)


def test_monthly_fills_gaps_and_sums_to_summary(session: Session, data: dict[str, int]) -> None:
    months = service.monthly(session, Filters(date(2026, 1, 1), date(2026, 4, 30)))
    assert [m.month for m in months] == ["2026-01", "2026-02", "2026-03", "2026-04"]
    jan, feb, mar, apr = months
    assert (feb.count, feb.net_cents, feb.savings_rate) == (0, 0, None)
    assert jan.savings_rate == pytest.approx((100500 - 4950) / 100500)
    assert mar.savings_rate is None  # income is negative this month
    assert jan.transfers_out_cents == 10000
    total = service.summary(session, Filters(date(2026, 1, 1), date(2026, 4, 30)))
    assert sum(m.income_cents for m in months) == total.income_cents
    assert sum(m.spending_cents for m in months) == total.spending_cents
    assert apr.count == 0


def test_monthly_without_range_spans_counted_rows(session: Session, data: dict[str, int]) -> None:
    assert [m.month for m in service.monthly(session, Filters())] == [
        "2026-01",
        "2026-02",
        "2026-03",
    ]


def test_spending_tree_reconciles(session: Session, data: dict[str, int]) -> None:
    b = service.spending(session, Filters())
    assert b.total_cents == -6950
    assert sum(n.amount_cents for n in b.nodes) == b.total_cents
    for n in b.nodes:
        assert sum(c.amount_cents for c in n.children) == n.amount_cents
        for c in n.children:
            if c.children:  # Uncategorized is two levels: merchants sit directly under it
                assert sum(p.amount_cents for p in c.children) == c.amount_cents
    by = {n.name: n for n in b.nodes}
    assert set(by) == {"Food", "Entertainment", "Uncategorized"}
    assert by["Uncategorized"].kind == "uncategorized" and by["Uncategorized"].amount_cents == -950
    [groceries] = by["Food"].children
    assert (groceries.name, groceries.amount_cents, groceries.count) == ("Groceries", -4000, 2)
    assert {(p.name, p.kind) for p in groceries.children} == {
        ("FRESH MART", "merchant"),
        ("FRESH MART REFUND", "merchant"),
    }
    [ent] = by["Entertainment"].children
    assert [(p.name, p.kind, p.id) for p in ent.children] == [("Steam", "payee", data["steam"])]
    # Largest spending first; Uncategorized always last.
    assert [n.name for n in b.nodes] == ["Food", "Entertainment", "Uncategorized"]


def test_spending_previous_period_and_top_payees(session: Session, data: dict[str, int]) -> None:
    b = service.spending(
        session,
        Filters(date(2026, 3, 1), date(2026, 3, 31)),
        prev=Filters(date(2026, 1, 1), date(2026, 1, 31)),
        top=1,
    )
    assert (b.total_cents, b.prev_total_cents) == (-2000, -4950)
    by = {n.name: n for n in b.nodes}
    assert by["Food"].amount_cents == 0 and by["Food"].prev_cents == -4000  # shown for Δ
    assert by["Entertainment"].prev_cents == 0
    assert [(p.name, p.amount_cents) for p in b.top_payees] == [("Steam", -2000)]
    assert (b.other_cents, b.other_count) == (0, 0)
    everything = service.spending(session, Filters(), top=1)
    assert [p.name for p in everything.top_payees] == ["FRESH MART"]
    assert everything.other_cents + sum(p.amount_cents for p in everything.top_payees) == -6950
    assert everything.other_count == 3
    assert [(t.name, t.amount_cents) for t in everything.tags] == [("fun", -2000)]


def test_trend_by_group_per_month(session: Session, data: dict[str, int]) -> None:
    rows = service.trend(session, Filters())
    assert {(r.month, r.group, r.amount_cents) for r in rows} == {
        ("2026-01", "Food", -4000),
        ("2026-01", "Uncategorized", -950),
        ("2026-03", "Entertainment", -2000),
    }


def test_drill_queries_match_clicked_figures(
    client: TestClient, session: Session, data: dict[str, int]
) -> None:
    """Review finding: a drill-down Grid must show exactly the rows behind the figure."""
    b = service.spending(session, Filters())
    by = {n.name: n for n in b.nodes}

    def grid(**params: object) -> dict:  # type: ignore[type-arg]
        base = {"transfer": False, "status": "posted", "kind": "spending"}
        return client.get("/api/transactions", params=base | params).json()  # type: ignore[no-any-return]

    unc = grid(uncategorized=True)
    assert (unc["total"], unc["totals"]["net_cents"]) == (
        by["Uncategorized"].count,
        by["Uncategorized"].amount_cents,
    )
    [groceries] = by["Food"].children
    merchant = next(p for p in groceries.children if p.name == "FRESH MART")
    m = grid(category_id=groceries.id, normalized_key="FRESH MART", no_payee=True)
    assert (m["total"], m["totals"]["net_cents"]) == (merchant.count, merchant.amount_cents)
    tag = grid(tag_id=data["fun"])
    assert tag["totals"]["net_cents"] == b.tags[0].amount_cents
    income = client.get(
        "/api/transactions", params={"transfer": False, "status": "posted", "kind": "income"}
    ).json()
    assert income["totals"]["net_cents"] == service.summary(session, Filters()).income_cents


def test_spending_and_trend_aggregate_in_sql(
    session: Session, data: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUG-0005: spending loaded every counted row into Python (twice with a previous
    # period); it now groups in SQL, with the same figures.
    expected = service.spending(session, Filters(), prev=Filters(date(2000, 1, 1)))
    expected_trend = service.trend(session, Filters())

    def no_rows(*a, **kw):  # type: ignore[no-untyped-def]
        raise AssertionError("loaded every counted row")

    monkeypatch.setattr(service, "_counted", no_rows)
    assert service.spending(session, Filters(), prev=Filters(date(2000, 1, 1))) == expected
    assert service.trend(session, Filters()) == expected_trend


def test_monthly_with_only_a_start_and_no_rows_runs_to_today(session: Session) -> None:
    today = date.today()
    start = date(today.year, today.month, 1)
    months = service.monthly(session, Filters(start=start))
    assert [m.month for m in months] == [service.month_key(today)]


def _row_by_row(session: Session, f: Filters) -> dict[str, object]:
    """The pre-BUG-0005 way: every counted spending row summed in Python."""
    from collections import defaultdict

    from ledger.models import TransactionTag

    rows = [
        r
        for r in service._counted(session, f)
        if r.kind == "spending" and r.moved_account_id is None  # moved: own node
    ]
    by_leaf: dict[tuple[object, ...], list[int]] = defaultdict(lambda: [0, 0])
    trend: dict[tuple[str, object], int] = defaultdict(int)
    for r in rows:
        grp = r.group_id if r.category_id is not None else None
        leaf = ("payee", r.payee_id) if r.payee_id is not None else ("merchant", r.normalized_key)
        by_leaf[(grp, r.category_id, leaf)][0] += r.amount_cents
        by_leaf[(grp, r.category_id, leaf)][1] += 1
        trend[(service.month_key(r.posted_date), grp)] += r.amount_cents
    ids = {r.id: r.amount_cents for r in rows}
    tags: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for tag_id, txn_id in session.execute(
        select(TransactionTag.tag_id, TransactionTag.transaction_id)
    ):
        if txn_id in ids:
            tags[tag_id][0] += ids[txn_id]
            tags[tag_id][1] += 1
    return {
        "total": sum(ids.values()),
        "count": len(ids),
        "leaves": {k: tuple(v) for k, v in by_leaf.items()},
        "tags": {k: tuple(v) for k, v in tags.items()},
        "trend": dict(trend),
    }


def _from_sql(session: Session, f: Filters) -> dict[str, object]:
    b = service.spending(session, f)
    leaves: dict[tuple[object, ...], tuple[int, int]] = {}
    moved = [g for g in b.nodes if g.kind == "moved_out"]
    for g in b.nodes:
        if g.kind == "moved_out":
            continue
        grp = g.id if g.kind == "group" else None
        for c in g.children:
            cat, kids = (c.id, c.children) if c.kind == "category" else (None, [c])
            for leaf in kids:
                key = leaf.id if leaf.kind == "payee" else leaf.name
                leaves[(grp, cat, (leaf.kind, key))] = (leaf.amount_cents, leaf.count)
    trend: dict[tuple[str, object], int] = {}
    for t in service.trend(session, f):
        if t.kind == "moved_out":
            continue
        trend[(t.month, t.group_id)] = trend.get((t.month, t.group_id), 0) + t.amount_cents
    return {
        "total": b.total_cents - sum(g.amount_cents for g in moved),
        "count": b.count - sum(g.count for g in moved),
        "leaves": leaves,
        "tags": {t.id: (t.amount_cents, t.count) for t in b.tags},
        "trend": trend,
    }


def test_sql_spending_matches_a_row_by_row_sum(
    client: TestClient, session: Session, data: dict[str, int]
) -> None:
    # Review of BUG-0005: compare the GROUP BY figures with an independent row-by-row
    # oracle, including a dismissed row and the account and date filters.
    _import(
        client,
        "Chase0001_Activity_b.csv",
        bank_line("03/06/2026", "STEAM PURCHASE 2", "-4.00", balance="801.50"),
        bank_line("03/07/2026", "TO BE DISMISSED", "-3.00", balance="798.50"),
    )
    rows = {t.raw_description: t for t in session.scalars(select(Transaction))}
    labels.label(
        session, [rows["STEAM PURCHASE 2"].id], payee_id=data["steam"], add_tag_ids=[data["fun"]]
    )
    from datetime import datetime

    rows["TO BE DISMISSED"].dismissed_at = datetime(2026, 3, 8)
    session.commit()
    for f in (
        Filters(),
        Filters(account_id=data["acct"]),
        Filters(date(2026, 3, 1), date(2026, 3, 31)),
        Filters(date(2026, 1, 1), date(2026, 1, 31), data["acct"]),
        Filters(members=frozenset({data["acct"]}), group_name="Checking"),  # FEAT-0016
    ):
        assert _from_sql(session, f) == _row_by_row(session, f), f


def test_monthly_with_only_a_start_always_runs_to_today(
    session: Session, data: dict[str, int]
) -> None:
    # BUG-0015: with rows it stopped at the last row's month, without rows at today.
    today = date.today()
    months = service.monthly(session, Filters(start=date(2026, 1, 1)))
    assert months[-1].month == service.month_key(max(today, date(2026, 3, 31)))


def test_liability_rows_not_counted_and_spending_reconciles(
    client: TestClient, session: Session
) -> None:
    chk = make_account(client, "0001")
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    add_rows(session, chk, [(date(2026, 3, 2), "GROCERY", -5000)])
    add_rows(
        session,
        loan,
        [
            (date(2026, 3, 1), "New loan", -1500000),
            (date(2026, 3, 5), "Payment", 30000),
        ],
    )
    s = service.summary(session, Filters())
    assert (s.income_cents, s.spending_cents, s.count) == (0, -5000, 1)
    assert s.income_cents + s.spending_cents == s.net_cents == -5000
    assert (s.transfers_count, s.pending_count) == (0, 0)
    assert [m.net_cents for m in service.monthly(session, Filters())] == [-5000]
