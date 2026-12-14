"""Monthly budgets per expense category (spec §7, plan M6), per scope: All accounts or an
account group, which can also budget money moved out of it (FEAT-0016).

A category's actual ("spent") for a month is exactly the Spending view's figure: counted
rows (posted, not a transfer) classified as spending, in that category, negated so that
spending is positive. A refund in the category reduces it.
"""

import calendar
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ledger.analytics.scope import GroupScope
from ledger.analytics.service import Filters, _counted
from ledger.models import Account, AccountGroup, AccountGroupMember, Budget, Category, CategoryGroup

WARN_AT = 0.85
# The conflict target of uq_budgets_scope_target_month (FEAT-0016).
BUDGET_KEY: list[Any] = [
    text("coalesce(group_id, 0)"),
    text("coalesce(category_id, 0)"),
    text("coalesce(moved_to_account_id, 0)"),
    "month",
]
_MONTH = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")  # used with fullmatch (BUG-0007)


class BudgetError(ValueError):
    pass


class BudgetNotFound(BudgetError):
    pass


def parse_month(month: str) -> tuple[int, int]:
    m = _MONTH.fullmatch(month)
    if m is None or int(m[1]) < 1:
        raise BudgetError(f"Bad month {month!r}; expected YYYY-MM")
    return int(m[1]), int(m[2])


def month_bounds(month: str) -> tuple[date, date]:
    y, m = parse_month(month)
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def shift_month(month: str, n: int) -> str:
    y, m = parse_month(month)
    i = y * 12 + m - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def prev_month(month: str) -> str:
    return shift_month(month, -1)


@dataclass(frozen=True)
class Spent:
    """Spent cents (positive) for a month: per category (None = Uncategorized), and per
    account money was moved out to (account groups only, FEAT-0016)."""

    categories: dict[int | None, int]
    moved: dict[int, int]
    moved_names: dict[int, str]


def actuals(
    session: Session, month: str, account_id: int | None = None, group: GroupScope | None = None
) -> Spent:
    start, end = month_bounds(month)
    cats: dict[int | None, int] = defaultdict(int)
    moved: dict[int, int] = defaultdict(int)
    names: dict[int, str] = {}
    for r in _counted(session, _filters(start, end, account_id, group)):
        if r.kind != "spending":
            continue
        if r.moved_account_id is not None:
            moved[r.moved_account_id] -= r.amount_cents
            names[r.moved_account_id] = r.moved_account_name or "?"
        else:
            cats[r.category_id] -= r.amount_cents
    return Spent(dict(cats), dict(moved), names)


def _filters(start: date, end: date, account_id: int | None, group: GroupScope | None) -> Filters:
    if group is None:
        return Filters(start, end, account_id)
    return Filters(start, end, None, group.members, group.name)


def state(spent_cents: int, budget_cents: int | None) -> str:
    if budget_cents is None:
        # Only real spending is "unbudgeted"; a refund-only category isn't (BUG-0007).
        return "unbudgeted" if spent_cents > 0 else "under"
    if spent_cents > budget_cents:
        return "over"
    if budget_cents > 0 and spent_cents >= WARN_AT * budget_cents:
        return "warn"
    return "under"


@dataclass(frozen=True)
class BudgetRow:
    category_id: int
    category: str
    group_id: int
    group: str
    archived: bool
    budget_cents: int | None
    spent_cents: int
    state: str


@dataclass(frozen=True)
class MovedBudgetRow:
    """Money moved out of the group to one account (an allowance), FEAT-0016."""

    account_id: int
    account: str
    budget_cents: int | None
    spent_cents: int
    state: str


@dataclass
class BudgetMonth:
    month: str
    rows: list[BudgetRow] = field(default_factory=list)
    moved: list[MovedBudgetRow] = field(default_factory=list)
    budgeted_cents: int = 0  # Σ budgets
    budgeted_spent_cents: int = 0  # spent in budgeted lines
    unbudgeted_cents: int = 0  # spent in lines without a budget
    uncategorized_cents: int = 0
    total_spent_cents: int = 0  # = the three above = −Spending total
    over_count: int = 0
    copy_count: int = 0  # what "Copy last month" would add
    copy_cents: int = 0


def _scope_cond(group_id: int | None) -> ColumnElement[bool]:
    return Budget.group_id.is_(None) if group_id is None else Budget.group_id == group_id


def _budgets(session: Session, month: str, group_id: int | None = None) -> dict[int, int]:
    """Category budgets for the month in one scope."""
    return {
        c: v
        for c, v in session.execute(
            select(Budget.category_id, Budget.amount_cents).where(
                Budget.month == month, _scope_cond(group_id), Budget.category_id.is_not(None)
            )
        )
        if c is not None
    }


def _moved_budgets(session: Session, month: str, group_id: int | None) -> dict[int, int]:
    if group_id is None:
        return {}
    return {
        a: v
        for a, v in session.execute(
            select(Budget.moved_to_account_id, Budget.amount_cents).where(
                Budget.month == month,
                _scope_cond(group_id),
                Budget.moved_to_account_id.is_not(None),
            )
        )
        if a is not None
    }


def budget_month(
    session: Session, month: str, account_id: int | None = None, group: GroupScope | None = None
) -> BudgetMonth:
    parse_month(month)
    gid = group.id if group is not None else None
    spent = actuals(session, month, account_id, group)
    have = _budgets(session, month, gid)
    out = BudgetMonth(month)
    wanted = set(have) | {c for c, v in spent.categories.items() if c is not None and v != 0}
    cats = session.execute(
        select(Category, CategoryGroup)
        .join(CategoryGroup, CategoryGroup.id == Category.group_id)
        .where(Category.id.in_(wanted))
        .order_by(CategoryGroup.sort, CategoryGroup.name, Category.sort, Category.name)
    )
    for c, g in cats:
        b = have.get(c.id)
        s = spent.categories.get(c.id, 0)
        row = BudgetRow(c.id, c.name, g.id, g.name, c.archived, b, s, state(s, b))
        out.rows.append(row)
        _tally(out, b, s, row.state)

    moved_have = _moved_budgets(session, month, gid)
    names = dict(spent.moved_names)
    missing = set(moved_have) - set(names)
    if missing:
        names |= dict(
            session.execute(select(Account.id, Account.name).where(Account.id.in_(missing))).all()
        )
    for acct in sorted(
        set(moved_have) | {a for a, v in spent.moved.items() if v != 0},
        key=lambda a: (names.get(a, ""), a),
    ):
        b = moved_have.get(acct)
        s = spent.moved.get(acct, 0)
        mrow = MovedBudgetRow(acct, names.get(acct, "?"), b, s, state(s, b))
        out.moved.append(mrow)
        _tally(out, b, s, mrow.state)

    out.uncategorized_cents = spent.categories.get(None, 0)
    out.total_spent_cents = sum(spent.categories.values()) + sum(spent.moved.values())
    copy = _copyable(session, month, have, gid)
    copy_moved = _copyable_moved(session, month, moved_have, gid)
    out.copy_count = len(copy) + len(copy_moved)
    out.copy_cents = sum(copy.values()) + sum(copy_moved.values())
    return out


def _tally(out: BudgetMonth, budget: int | None, spent: int, row_state: str) -> None:
    if budget is None:
        out.unbudgeted_cents += spent
    else:
        out.budgeted_cents += budget
        out.budgeted_spent_cents += spent
        out.over_count += row_state == "over"


def _upsert(session: Session, values: dict[str, Any]) -> None:
    # Upsert, so two saves at once can't collide on the unique (scope, target, month) key.
    session.execute(
        sqlite_insert(Budget)
        .values(**values)
        .on_conflict_do_update(
            index_elements=BUDGET_KEY, set_={"amount_cents": values["amount_cents"]}
        )
    )
    session.commit()


def _check_amount(month: str, amount_cents: int) -> None:
    parse_month(month)
    if amount_cents < 0:
        raise BudgetError("A budget can't be negative")


def _check_group(session: Session, group_id: int | None) -> None:
    if group_id is not None and session.get(AccountGroup, group_id) is None:
        raise BudgetNotFound("Unknown account group")


def set_budget(
    session: Session, category_id: int, month: str, amount_cents: int, group_id: int | None = None
) -> Budget:
    _check_amount(month, amount_cents)
    _check_group(session, group_id)
    row = session.execute(
        select(Category, CategoryGroup)
        .join(CategoryGroup, CategoryGroup.id == Category.group_id)
        .where(Category.id == category_id)
    ).first()
    if row is None:
        raise BudgetNotFound("Unknown category")
    if row[1].kind != "expense":
        raise BudgetError("Budgets are for expense categories; this one is income")
    _upsert(
        session,
        {
            "category_id": category_id,
            "month": month,
            "amount_cents": amount_cents,
            "group_id": group_id,
        },
    )
    b = _find(session, month, group_id, category_id=category_id)
    assert b is not None
    session.refresh(b)
    return b


def set_moved_budget(
    session: Session, account_id: int, month: str, amount_cents: int, group_id: int
) -> Budget:
    """A budget for money moved out of the group to one account (FEAT-0016)."""
    _check_amount(month, amount_cents)
    _check_group(session, group_id)
    if session.get(Account, account_id) is None:
        raise BudgetNotFound("Unknown account")
    member = session.get(AccountGroupMember, (group_id, account_id))
    if member is not None:
        raise BudgetError("That account is in the group; money moved to it never leaves")
    _upsert(
        session,
        {
            "moved_to_account_id": account_id,
            "month": month,
            "amount_cents": amount_cents,
            "group_id": group_id,
        },
    )
    b = _find(session, month, group_id, moved_to_account_id=account_id)
    assert b is not None
    session.refresh(b)
    return b


def _find(
    session: Session,
    month: str,
    group_id: int | None,
    *,
    category_id: int | None = None,
    moved_to_account_id: int | None = None,
) -> Budget | None:
    target = (
        Budget.category_id == category_id
        if category_id is not None
        else Budget.moved_to_account_id == moved_to_account_id
    )
    return session.scalar(
        select(Budget).where(Budget.month == month, _scope_cond(group_id), target)
    )


def delete_budget(
    session: Session, category_id: int, month: str, group_id: int | None = None
) -> bool:
    parse_month(month)
    return _delete(session, _find(session, month, group_id, category_id=category_id))


def delete_moved_budget(session: Session, account_id: int, month: str, group_id: int) -> bool:
    parse_month(month)
    return _delete(session, _find(session, month, group_id, moved_to_account_id=account_id))


def _delete(session: Session, b: Budget | None) -> bool:
    if b is None:
        return False
    session.delete(b)
    session.commit()
    return True


def copy_previous(session: Session, month: str, group_id: int | None = None) -> int:
    """Copy last month's budgets into lines with none this month, within one scope.
    Never overwrites."""
    _check_group(session, group_id)
    rows: list[dict[str, Any]] = [
        {"category_id": c, "amount_cents": v}
        for c, v in _copyable(session, month, _budgets(session, month, group_id), group_id).items()
    ] + [
        {"moved_to_account_id": a, "amount_cents": v}
        for a, v in _copyable_moved(
            session, month, _moved_budgets(session, month, group_id), group_id
        ).items()
    ]
    added = 0
    for values in rows:
        # A concurrent copy may have added it meanwhile; never overwrite (BUG-0007).
        res = session.execute(
            sqlite_insert(Budget)
            .values(month=month, group_id=group_id, **values)
            .on_conflict_do_nothing(index_elements=BUDGET_KEY)
        )
        added += res.rowcount or 0  # type: ignore[attr-defined]
    session.commit()
    return added


def _copyable(
    session: Session, month: str, have: dict[int, int], group_id: int | None = None
) -> dict[int, int]:
    """Last month's budgets for categories with none this month that can still take one:
    not archived, in an expense group."""
    prev = _budgets(session, prev_month(month), group_id)
    ok = set(
        session.scalars(
            select(Category.id)
            .join(CategoryGroup, CategoryGroup.id == Category.group_id)
            .where(
                Category.id.in_(list(prev)),
                Category.archived.is_(False),
                CategoryGroup.kind == "expense",
            )
        )
    )
    return {c: v for c, v in prev.items() if c not in have and c in ok}


def _copyable_moved(
    session: Session, month: str, have: dict[int, int], group_id: int | None
) -> dict[int, int]:
    prev = _moved_budgets(session, prev_month(month), group_id)
    return {a: v for a, v in prev.items() if a not in have}


@dataclass(frozen=True)
class HistoryPoint:
    month: str
    budget_cents: int
    spent_cents: int


def history(
    session: Session,
    end_month: str,
    months: int = 12,
    account_id: int | None = None,
    category_id: int | None = None,
    group: GroupScope | None = None,
) -> list[HistoryPoint]:
    """Budget vs actual per month. Overall: Σ budgets vs spending in the lines budgeted
    that month (categories, and under a group money moved out). For one category: its
    budget (0 if none) vs its spending."""
    first = shift_month(end_month, -(months - 1))
    start, _ = month_bounds(first)
    _, end = month_bounds(end_month)
    gid = group.id if group is not None else None
    Key = tuple[str, str, int | None]
    spent: dict[Key, int] = defaultdict(int)
    for r in _counted(session, _filters(start, end, account_id, group)):
        if r.kind == "spending":
            m = r.posted_date.strftime("%Y-%m")
            k: Key = ("m", m, r.moved_account_id) if r.moved_account_id else ("c", m, r.category_id)
            spent[k] -= r.amount_cents
    q = select(
        Budget.month, Budget.category_id, Budget.moved_to_account_id, Budget.amount_cents
    ).where(Budget.month >= first, Budget.month <= end_month, _scope_cond(gid))
    if category_id is not None:
        q = q.where(Budget.category_id == category_id)
    budgeted: dict[str, dict[tuple[str, int], int]] = defaultdict(dict)
    for m, c, a, v in session.execute(q):
        if c is not None:
            budgeted[m][("c", c)] = v
        elif a is not None:
            budgeted[m][("m", a)] = v
    out = []
    for i in range(months):
        m = shift_month(first, i)
        if category_id is not None:
            out.append(
                HistoryPoint(
                    m, budgeted[m].get(("c", category_id), 0), spent.get(("c", m, category_id), 0)
                )
            )
        else:
            b = budgeted[m]
            out.append(
                HistoryPoint(m, sum(b.values()), sum(spent.get((t, m, i_), 0) for t, i_ in b))
            )
    return out
