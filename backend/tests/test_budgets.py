"""Budgets (spec §7, plan M6). Actual = the Spending view's figure for the category."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.analytics import budgets
from ledger.analytics import service as analytics
from ledger.analytics.budgets import BudgetError
from ledger.analytics.service import Filters
from ledger.labels import service as labels
from ledger.models import Category, Transaction
from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _cat(session: Session, name: str) -> int:
    cid = session.scalar(select(Category.id).where(Category.name == name))
    assert cid is not None
    return cid


@pytest.fixture
def data(client: TestClient, session: Session) -> dict[str, int]:
    acct = make_account(client, "0001")
    other = make_account(client, "0003")
    make_account(client, "0002", kind="savings")
    for name, lines in (
        (
            "Chase0001_Activity_a.csv",
            [
                bank_line("01/05/2026", "ACME PAYROLL", "1000.00", "ACH_CREDIT", "1000.00"),
                bank_line("01/10/2026", "FRESH MART #1", "-50.00", balance="950.00"),
                bank_line("01/12/2026", "FRESH MART REFUND", "10.00", "MISC_CREDIT", "960.00"),
                bank_line("01/15/2026", "STEAM", "-20.00", balance="940.00"),
                bank_line("01/16/2026", "MYSTERY SHOP", "-9.00", balance="931.00"),
                bank_line(
                    "01/20/2026",
                    "Online Transfer to SAV ...0002 transaction#: 77 01/20",
                    "-100.00",
                    "ACCT_XFER",
                    "831.00",
                ),
                bank_line("02/03/2026", "FRESH MART #2", "-30.00", balance="801.00"),
            ],
        ),
        (
            "Chase0003_Activity_a.csv",
            [bank_line("01/11/2026", "FRESH MART #9", "-5.00", balance="95.00")],
        ),
        (
            "Chase0002_Activity_a.csv",
            [
                bank_line(
                    "01/20/2026",
                    "Online Transfer from CHK ...0001 transaction#: 77",
                    "100.00",
                    "ACCT_XFER",
                    "100.00",
                )
            ],
        ),
    ):
        [p] = preview(client, (name, bank_csv(*lines)))
        [r] = commit(client, (p["token"], None))
        assert r["ok"], r
    rows = {t.raw_description: t.id for t in session.scalars(select(Transaction))}
    groceries = _cat(session, "Groceries")
    labels.label(
        session,
        [rows[k] for k in rows if k.startswith("FRESH")],
        category_id=groceries,
    )
    labels.label(session, [rows["STEAM"]], category_id=_cat(session, "Entertainment"))
    session.commit()
    return {"acct": acct, "other": other, "groceries": groceries}


def test_actuals_match_spending_view_for_a_past_month(
    session: Session, data: dict[str, int]
) -> None:
    budgets.set_budget(session, data["groceries"], "2026-01", 6000)
    m = budgets.budget_month(session, "2026-01")
    tree = analytics.spending(session, Filters(date(2026, 1, 1), date(2026, 1, 31)))
    nodes = {c.id: c for g in tree.nodes for c in g.children if c.kind == "category"}
    for row in m.rows:
        assert row.spent_cents == -nodes[row.category_id].amount_cents
    by = {r.category_id: r for r in m.rows}
    # The refund nets against Groceries; the transfer counts nowhere.
    assert by[data["groceries"]].spent_cents == 5000 - 1000 + 500
    uncat = next(g for g in tree.nodes if g.kind == "uncategorized")
    assert m.uncategorized_cents == -uncat.amount_cents == 900
    assert m.total_spent_cents == -tree.total_cents


def test_listing_budgeted_and_unbudgeted_with_spend(session: Session, data: dict[str, int]) -> None:
    budgets.set_budget(session, data["groceries"], "2026-01", 6000)
    budgets.set_budget(session, _cat(session, "Dining"), "2026-01", 0)
    m = budgets.budget_month(session, "2026-01")
    states = {r.category: (r.budget_cents, r.state) for r in m.rows}
    assert states == {
        "Groceries": (6000, "under"),  # 4,500 of 6,000
        "Dining": (0, "under"),
        "Entertainment": (None, "unbudgeted"),
    }
    assert m.budgeted_cents == 6000
    assert m.budgeted_spent_cents == 4500
    assert m.unbudgeted_cents == 2000
    assert m.budgeted_spent_cents + m.unbudgeted_cents + m.uncategorized_cents == (
        m.total_spent_cents
    )
    # Untouched categories (no budget, no spend) are omitted.
    assert "Gas" not in states


def test_states_and_over_count(session: Session, data: dict[str, int]) -> None:
    g = data["groceries"]
    for amount, state in ((4500, "warn"), (5294, "warn"), (5295, "under"), (4499, "over")):
        budgets.set_budget(session, g, "2026-01", amount)
        assert budgets.budget_month(session, "2026-01").rows[0].state == state, amount
    assert budgets.budget_month(session, "2026-01").over_count == 1
    budgets.set_budget(session, _cat(session, "Dining"), "2026-01", 0)
    assert budgets.budget_month(session, "2026-01").over_count == 1  # 0 spent of 0: fine


def test_set_budget_validation(session: Session, data: dict[str, int]) -> None:
    with pytest.raises(BudgetError, match="income"):
        budgets.set_budget(session, _cat(session, "Paycheck"), "2026-01", 100)
    with pytest.raises(BudgetError, match="negative"):
        budgets.set_budget(session, data["groceries"], "2026-01", -1)
    with pytest.raises(BudgetError, match="month"):
        budgets.set_budget(session, data["groceries"], "2026-13", 100)
    with pytest.raises(BudgetError, match="category"):
        budgets.set_budget(session, 99999, "2026-01", 100)
    budgets.set_budget(session, data["groceries"], "2026-01", 100)
    budgets.set_budget(session, data["groceries"], "2026-01", 200)  # upsert
    assert budgets.budget_month(session, "2026-01").budgeted_cents == 200
    assert budgets.delete_budget(session, data["groceries"], "2026-01")
    assert not budgets.delete_budget(session, data["groceries"], "2026-01")


def test_copy_previous_never_overwrites(session: Session, data: dict[str, int]) -> None:
    g, d = data["groceries"], _cat(session, "Dining")
    budgets.set_budget(session, g, "2025-12", 6000)
    budgets.set_budget(session, d, "2025-12", 2500)
    budgets.set_budget(session, g, "2026-01", 7000)
    m = budgets.budget_month(session, "2026-01")
    assert (m.copy_count, m.copy_cents) == (1, 2500)
    assert budgets.copy_previous(session, "2026-01") == 1
    assert budgets.copy_previous(session, "2026-01") == 0
    m = budgets.budget_month(session, "2026-01")
    assert {r.category: r.budget_cents for r in m.rows if r.budget_cents is not None} == {
        "Groceries": 7000,
        "Dining": 2500,
    }
    assert (m.copy_count, m.copy_cents) == (0, 0)
    # Across a year boundary.
    assert budgets.prev_month("2026-01") == "2025-12"


def test_account_filter_narrows_actuals_not_budgets(session: Session, data: dict[str, int]) -> None:
    budgets.set_budget(session, data["groceries"], "2026-01", 6000)
    m = budgets.budget_month(session, "2026-01", account_id=data["other"])
    [row] = [r for r in m.rows if r.budget_cents is not None]
    assert (row.budget_cents, row.spent_cents) == (6000, 500)


def test_archived_or_moved_category_keeps_its_budget(
    session: Session, data: dict[str, int]
) -> None:
    g = data["groceries"]
    budgets.set_budget(session, g, "2026-01", 6000)
    cat = session.get(Category, g)
    assert cat is not None
    cat.archived = True
    moved_to = session.scalar(select(Category.group_id).where(Category.name == "Entertainment"))
    assert moved_to is not None and moved_to != cat.group_id
    cat.group_id = moved_to
    session.commit()
    [row] = [r for r in budgets.budget_month(session, "2026-01").rows if r.category_id == g]
    assert (row.budget_cents, row.spent_cents, row.archived) == (6000, 4500, True)


def test_history(session: Session, data: dict[str, int]) -> None:
    g = data["groceries"]
    budgets.set_budget(session, g, "2026-01", 6000)
    budgets.set_budget(session, g, "2026-02", 2000)
    h = budgets.history(session, "2026-03", months=3)
    assert [(p.month, p.budget_cents, p.spent_cents) for p in h] == [
        ("2026-01", 6000, 4500),
        ("2026-02", 2000, 3000),
        ("2026-03", 0, 0),
    ]
    # Overall: only categories budgeted that month count as spent (Entertainment doesn't).
    one = budgets.history(session, "2026-01", months=1, category_id=_cat(session, "Entertainment"))
    assert [(p.month, p.budget_cents, p.spent_cents) for p in one] == [("2026-01", 0, 2000)]


def test_copy_skips_archived_and_income_categories(session: Session, data: dict[str, int]) -> None:
    # Review: copied budgets must not roll forward into categories that can't take one.
    g, d = data["groceries"], _cat(session, "Dining")
    budgets.set_budget(session, g, "2025-12", 6000)
    budgets.set_budget(session, d, "2025-12", 2500)
    dining = session.get(Category, d)
    assert dining is not None
    dining.archived = True
    income_group = session.scalar(select(Category.group_id).where(Category.name == "Paycheck"))
    groceries = session.get(Category, g)
    assert groceries is not None and income_group is not None
    groceries.group_id = income_group
    session.commit()
    assert (budgets.budget_month(session, "2026-01").copy_count) == 0
    assert budgets.copy_previous(session, "2026-01") == 0
