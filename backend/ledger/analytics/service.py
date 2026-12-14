"""Read-only analytics aggregates (spec §7). Callers never commit.

Counted rows are posted and not a side of a transfer (invariant 3). Each counted row is
income or spending (plan ruling 1):
- category in an `income` group  -> income
- category in an `expense` group -> spending (so a refund nets against its category)
- uncategorized                  -> by sign
Rows on a liability account (a loan) are never counted: not income, not spending, not in
budgets, recurring or the Grid totals. Interest shows on the loan page only.
Hence income + spending = net = the raw sum of counted rows, on every screen.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import ColumnElement, and_, case, func, not_, or_, select
from sqlalchemy.orm import Session, aliased

from ledger.analytics.lines import lines_select
from ledger.analytics.scope import crossing_select
from ledger.models import (
    Account,
    Category,
    CategoryGroup,
    Payee,
    Tag,
    Transaction,
    TransactionTag,
    Transfer,
)

UNCATEGORIZED = "Uncategorized"
MOVED_OUT = "moved_out"


@dataclass(frozen=True)
class Filters:
    start: date | None = None
    end: date | None = None
    account_id: int | None = None
    # An account group (FEAT-0016): its member accounts, and its name for labels. Under a
    # group, transfers crossing its boundary count (see scope.py).
    members: frozenset[int] | None = None
    group_name: str = ""


def transfer_ids_select():  # type: ignore[no-untyped-def]
    """Ids of rows that are a side of a transfer."""
    return (
        select(Transfer.from_txn_id)
        .where(Transfer.from_txn_id.is_not(None))
        .union(select(Transfer.to_txn_id).where(Transfer.to_txn_id.is_not(None)))
    )


def liability_ids_select():  # type: ignore[no-untyped-def]
    """Ids of liability (loan) accounts; their rows are never counted."""
    return select(Account.id).where(Account.kind == "liability")


def loan_payment_ids_select():  # type: ignore[no-untyped-def]
    """Ids of the money-out side of a transfer to a liability: a loan payment from checking,
    one-sided (`external_account_id` is the loan) or paired with the loan's own row. Still a
    transfer, so never income or spending (ADR 0007), but still cash leaving the account,
    so recurring detection and the forecast keep it (FEAT-0018)."""
    to = aliased(Transaction)
    liabilities = liability_ids_select()
    return (
        select(Transfer.from_txn_id)
        .outerjoin(to, to.id == Transfer.to_txn_id)
        .where(
            Transfer.from_txn_id.is_not(None),
            or_(Transfer.external_account_id.in_(liabilities), to.account_id.in_(liabilities)),
        )
    )


def kind_expr(amount: ColumnElement[int] | None = None) -> ColumnElement[str]:
    """SQL: 'income' or 'spending' for a row (or a line item, FEAT-0007: pass its amount)
    joined (outer) to Category and CategoryGroup."""
    return case(
        (CategoryGroup.kind == "income", "income"),
        (CategoryGroup.kind == "expense", "spending"),
        ((Transaction.amount_cents if amount is None else amount) > 0, "income"),
        else_="spending",
    )


def lines():  # type: ignore[no-untyped-def]
    """Line items as a subquery: a split charge's parts, else the charge (FEAT-0007)."""
    return lines_select().subquery("lines")


def classify(group_kind: str | None, amount_cents: int) -> str:
    """Python twin of kind_expr()."""
    if group_kind == "income":
        return "income"
    if group_kind == "expense":
        return "spending"
    return "income" if amount_cents > 0 else "spending"


def _scope(f: Filters) -> list[ColumnElement[bool]]:
    conds: list[ColumnElement[bool]] = [
        Transaction.dismissed_at.is_(None),  # FEAT-0012
        Transaction.account_id.not_in(liability_ids_select()),  # FEAT-0018
    ]
    if f.start is not None:
        conds.append(Transaction.posted_date >= f.start)
    if f.end is not None:
        conds.append(Transaction.posted_date <= f.end)
    if f.account_id is not None:
        conds.append(Transaction.account_id == f.account_id)
    if f.members is not None:
        conds.append(Transaction.account_id.in_(sorted(f.members)))
    return conds


@dataclass(frozen=True)
class _Row:
    id: int
    posted_date: date
    amount_cents: int
    kind: str
    group_id: int | None
    group_name: str | None
    category_id: int | None
    category_name: str | None
    payee_id: int | None
    payee_name: str | None
    normalized_key: str
    # Set on a transfer side that crosses the group boundary (FEAT-0016).
    moved_account_id: int | None = None
    moved_account_name: str | None = None


@dataclass(frozen=True)
class MovedRow:
    id: int
    posted_date: date
    amount_cents: int
    counterpart_id: int
    counterpart_name: str


def moved_rows(session: Session, f: Filters) -> list[MovedRow]:
    """Counted transfer sides that cross the group boundary: posted, in scope, not
    dismissed. Empty outside a group."""
    if f.members is None:
        return []
    c = crossing_select(f.members).subquery()
    stmt = (
        select(
            Transaction.id,
            Transaction.posted_date,
            Transaction.amount_cents,
            c.c.other,
            Account.name,
        )
        .join(c, c.c.txn_id == Transaction.id)
        .join(Account, Account.id == c.c.other)
        .where(Transaction.status == "posted", *_scope(f))
        .order_by(Transaction.posted_date, Transaction.id)
    )
    return [MovedRow(*r) for r in session.execute(stmt)]


def crossing_ids(f: Filters):  # type: ignore[no-untyped-def]
    """Select of the crossing transfer sides' ids for a group scope."""
    assert f.members is not None
    c = crossing_select(f.members).subquery()
    return select(c.c.txn_id)


def _counted(session: Session, f: Filters) -> Iterator[_Row]:
    """Counted line items: one per part of a split charge, else one per charge."""
    ln = lines()
    stmt = (
        select(
            Transaction.id,
            Transaction.posted_date,
            ln.c.amount_cents,
            CategoryGroup.kind,
            CategoryGroup.id,
            CategoryGroup.name,
            Category.id,
            Category.name,
            Payee.id,
            Payee.name,
            Transaction.normalized_key,
        )
        .join(ln, ln.c.txn_id == Transaction.id)
        .outerjoin(Category, Category.id == ln.c.category_id)
        .outerjoin(CategoryGroup, CategoryGroup.id == Category.group_id)
        .outerjoin(Payee, Payee.id == Transaction.payee_id)
        .where(
            Transaction.status == "posted",
            not_(Transaction.id.in_(transfer_ids_select())),
            *_scope(f),
        )
    )
    for r in session.execute(stmt):
        yield _Row(
            id=r[0],
            posted_date=r[1],
            amount_cents=r[2],
            kind=classify(r[3], r[2]),
            group_id=r[4],
            group_name=r[5],
            category_id=r[6],
            category_name=r[7],
            payee_id=r[8],
            payee_name=r[9],
            normalized_key=r[10],
        )
    for m in moved_rows(session, f):
        yield _Row(
            id=m.id,
            posted_date=m.posted_date,
            amount_cents=m.amount_cents,
            kind="income" if m.amount_cents > 0 else "spending",
            group_id=None,
            group_name=None,
            category_id=None,
            category_name=None,
            payee_id=None,
            payee_name=None,
            normalized_key="",
            moved_account_id=m.counterpart_id,
            moved_account_name=m.counterpart_name,
        )


# ----------------------------------------------------------------------- summary


@dataclass
class Summary:
    income_cents: int = 0
    spending_cents: int = 0
    count: int = 0
    uncategorized_count: int = 0
    uncategorized_cents: int = 0
    transfers_count: int = 0
    transfers_out_cents: int = 0
    pending_count: int = 0
    pending_cents: int = 0
    # Under a group (FEAT-0016): money that crossed its boundary, both positive; already
    # inside income_cents / spending_cents.
    moved_in_cents: int = 0
    moved_out_cents: int = 0

    def add(self, r: "_Row") -> None:
        self.count += 1
        if r.kind == "income":
            self.income_cents += r.amount_cents
        else:
            self.spending_cents += r.amount_cents
        if r.moved_account_id is not None:
            if r.amount_cents > 0:
                self.moved_in_cents += r.amount_cents
            else:
                self.moved_out_cents -= r.amount_cents
        elif r.category_id is None:
            self.uncategorized_count += 1
            self.uncategorized_cents += r.amount_cents

    @property
    def net_cents(self) -> int:
        return self.income_cents + self.spending_cents

    @property
    def savings_rate(self) -> float | None:
        return self.net_cents / self.income_cents if self.income_cents > 0 else None


def _internal_transfer(f: Filters) -> ColumnElement[bool]:
    """A transfer side that doesn't count: every side, or under a group the ones that
    stay inside it."""
    xfer = Transaction.id.in_(transfer_ids_select())
    if f.members is None:
        return xfer
    return and_(xfer, Transaction.id.not_in(crossing_ids(f)))


def _excluded(session: Session, f: Filters, s: Summary) -> None:
    xfer = _internal_transfer(f)
    for amount, is_xfer in session.execute(
        select(Transaction.amount_cents, xfer).where(
            or_(Transaction.status == "pending", xfer), *_scope(f)
        )
    ):
        if is_xfer:
            s.transfers_count += 1
            if amount < 0:
                s.transfers_out_cents += -amount
        else:
            s.pending_count += 1
            s.pending_cents += amount


def summary(session: Session, f: Filters) -> Summary:
    s = Summary()
    for r in _counted(session, f):
        s.add(r)
    _excluded(session, f, s)
    return s


# ----------------------------------------------------------------------- monthly


@dataclass
class Month(Summary):
    month: str = ""


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def months_between(first: date, last: date) -> list[str]:
    out, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def monthly(session: Session, f: Filters) -> list[Month]:
    """One entry per calendar month in the range (empty months included). Without a
    range, the span of counted rows."""
    rows = list(_counted(session, f))
    first = f.start or min((r.posted_date for r in rows), default=None)
    last = f.end or max((r.posted_date for r in rows), default=None)
    if f.end is None and f.start is not None:  # an open-ended range runs to today
        last = max(date.today(), f.start, last or f.start)
    if first is None or last is None:
        return []
    months = {k: Month(month=k) for k in months_between(first, last)}
    for r in rows:
        months[month_key(r.posted_date)].add(r)
    xfer = _internal_transfer(f)
    for d, amount in session.execute(
        select(Transaction.posted_date, Transaction.amount_cents).where(
            xfer, Transaction.amount_cents < 0, *_scope(f)
        )
    ):
        if (m2 := months.get(month_key(d))) is not None:
            m2.transfers_count += 1
            m2.transfers_out_cents += -amount
    return list(months.values())


# ---------------------------------------------------------------------- spending


@dataclass
class Node:
    """Breakdown node. kind: group | category | payee | merchant | uncategorized."""

    name: str
    kind: str
    id: int | None = None
    amount_cents: int = 0
    prev_cents: int = 0
    count: int = 0
    children: list["Node"] = field(default_factory=list)


@dataclass
class PayeeTotal:
    name: str
    kind: str  # payee | merchant
    id: int | None
    amount_cents: int
    count: int


@dataclass
class TagTotal:
    id: int
    name: str
    amount_cents: int
    count: int


@dataclass
class Breakdown:
    total_cents: int = 0
    prev_total_cents: int = 0
    count: int = 0
    nodes: list[Node] = field(default_factory=list)
    top_payees: list[PayeeTotal] = field(default_factory=list)
    other_cents: int = 0
    other_count: int = 0
    tags: list[TagTotal] = field(default_factory=list)


def _sort(nodes: list[Node]) -> list[Node]:
    """Largest spending first (most negative); money moved out of a group next to last,
    Uncategorized always last."""
    return sorted(
        nodes,
        key=lambda n: (
            n.kind == "uncategorized",
            n.kind == "moved_out",
            n.amount_cents,
            n.prev_cents,
            n.name,
        ),
    )


@dataclass(frozen=True)
class _Agg:
    """Spending rows summed per group / category / payee-or-merchant (one SQL GROUP BY)."""

    group_id: int | None
    group_name: str | None
    category_id: int | None
    category_name: str | None
    payee_id: int | None
    payee_name: str | None
    normalized_key: str
    amount_cents: int
    count: int


def _spending_joins(stmt, ln):  # type: ignore[no-untyped-def]
    """Spending line items (FEAT-0007): category and kind come from the line."""
    return (
        stmt.join(ln, ln.c.txn_id == Transaction.id)
        .outerjoin(Category, Category.id == ln.c.category_id)
        .outerjoin(CategoryGroup, CategoryGroup.id == Category.group_id)
        .where(counted_condition(), kind_expr(ln.c.amount_cents) == "spending")
    )


def _spending_aggs(session: Session, f: Filters) -> list[_Agg]:
    # A payee groups its rows; without one, the merchant (normalized key) does.
    merchant = case((Transaction.payee_id.is_(None), Transaction.normalized_key), else_="")
    keys = (
        CategoryGroup.id,
        CategoryGroup.name,
        Category.id,
        Category.name,
        Payee.id,
        Payee.name,
        merchant,
    )
    ln = lines()
    stmt = _spending_joins(
        select(*keys, func.sum(ln.c.amount_cents), func.count())
        .select_from(Transaction)
        .outerjoin(Payee, Payee.id == Transaction.payee_id),
        ln,
    )
    stmt = stmt.where(*_scope(f)).group_by(*keys).order_by(func.min(Transaction.id))
    return [_Agg(*r) for r in session.execute(stmt)]


def _leaf(a: _Agg) -> tuple[str, str, int | None]:
    if a.payee_id is not None:
        return ("payee", a.payee_name or "?", a.payee_id)
    return ("merchant", a.normalized_key, None)


def spending(session: Session, f: Filters, prev: Filters | None = None, top: int = 15) -> Breakdown:
    """Group -> category -> payee/merchant tree of spending rows (Uncategorized is a
    top-level node), each with the previous-period amount; plus top payees and tags.
    Sums come from SQL GROUP BYs, never row by row (BUG-0005)."""
    b = Breakdown()
    groups: dict[object, Node] = {}
    cats: dict[tuple[object, object], Node] = {}
    leaves: dict[tuple[object, object, object], Node] = {}

    def add(a: _Agg, current: bool) -> None:
        gkey = a.group_id if a.category_id is not None else UNCATEGORIZED
        g = groups.get(gkey)
        if g is None:
            g = groups[gkey] = (
                Node(UNCATEGORIZED, "uncategorized")
                if gkey == UNCATEGORIZED
                else Node(a.group_name or "?", "group", a.group_id)
            )
        parent = g
        if a.category_id is not None:
            c = cats.get((gkey, a.category_id))
            if c is None:
                c = cats[(gkey, a.category_id)] = Node(
                    a.category_name or "?", "category", a.category_id
                )
                g.children.append(c)
            parent = c
        kind, name, leaf_id = _leaf(a)
        lkey = (gkey, a.category_id, (kind, leaf_id if leaf_id is not None else name))
        leaf = leaves.get(lkey)
        if leaf is None:
            leaf = leaves[lkey] = Node(name, kind, leaf_id)
            parent.children.append(leaf)
        chain = [g, leaf] if parent is g else [g, parent, leaf]
        for n in chain:
            if current:
                n.amount_cents += a.amount_cents
                n.count += a.count
            else:
                n.prev_cents += a.amount_cents

    current = _spending_aggs(session, f)
    for a in current:
        add(a, True)
        b.total_cents += a.amount_cents
        b.count += a.count
    if prev is not None:
        for a in _spending_aggs(session, prev):
            add(a, False)
            b.prev_total_cents += a.amount_cents

    # Money moved out of the group (FEAT-0016): one node, a child per counterpart account.
    moved_kids: dict[int, Node] = {}

    def add_moved(rows: list[MovedRow], current: bool) -> None:
        for m in rows:
            if m.amount_cents >= 0:
                continue  # money in is income; not in the spending tree
            node = groups.get(MOVED_OUT)
            if node is None:
                node = groups[MOVED_OUT] = Node(f"Moved out of {f.group_name}", "moved_out")
            kid = moved_kids.get(m.counterpart_id)
            if kid is None:
                kid = moved_kids[m.counterpart_id] = Node(
                    m.counterpart_name, "account", m.counterpart_id
                )
                node.children.append(kid)
            for n in (node, kid):
                if current:
                    n.amount_cents += m.amount_cents
                    n.count += 1
                else:
                    n.prev_cents += m.amount_cents
            if current:
                b.total_cents += m.amount_cents
                b.count += 1
            else:
                b.prev_total_cents += m.amount_cents

    moved_now = moved_rows(session, f)
    add_moved(moved_now, True)
    if prev is not None:
        add_moved(moved_rows(session, prev), False)

    def order(nodes: list[Node]) -> list[Node]:
        for n in nodes:
            n.children = order(n.children)
        return _sort(nodes)

    b.nodes = order(list(groups.values()))

    payees: dict[tuple[str, object], PayeeTotal] = {}
    for a in current:
        kind, name, pid = _leaf(a)
        key = (kind, pid if pid is not None else name)
        p = payees.get(key)
        if p is None:
            p = payees[key] = PayeeTotal(name, kind, pid, 0, 0)
        p.amount_cents += a.amount_cents
        p.count += a.count
    for m in moved_now:
        if m.amount_cents < 0:
            key = ("moved", m.counterpart_id)
            p = payees.get(key)
            if p is None:
                p = payees[key] = PayeeTotal(
                    f"→ {m.counterpart_name}", "moved", m.counterpart_id, 0, 0
                )
            p.amount_cents += m.amount_cents
            p.count += 1
    ranked = sorted(payees.values(), key=lambda p: (p.amount_cents, p.name))
    b.top_payees = ranked[:top]
    for p in ranked[top:]:
        b.other_cents += p.amount_cents
        b.other_count += p.count

    # A tag belongs to the charge, but its spending is by line (BUG-0018): a split refund
    # in an expense category lowers spending, as it does in the category totals.
    tln = lines()
    tag_stmt = _spending_joins(
        select(
            Tag.id, Tag.name, func.sum(tln.c.amount_cents), func.count(Transaction.id.distinct())
        )
        .select_from(TransactionTag)
        .join(Tag, Tag.id == TransactionTag.tag_id)
        .join(Transaction, Transaction.id == TransactionTag.transaction_id),
        tln,
    )
    tag_stmt = tag_stmt.where(*_scope(f)).group_by(Tag.id, Tag.name)
    b.tags = sorted(
        (TagTotal(*r) for r in session.execute(tag_stmt)), key=lambda t: (t.amount_cents, t.name)
    )
    return b


# ------------------------------------------------------------------------- trend


@dataclass(frozen=True)
class TrendPoint:
    month: str
    group: str
    group_id: int | None
    amount_cents: int
    kind: str = "group"  # group | uncategorized | moved_out (FEAT-0016)


def trend(session: Session, f: Filters) -> list[TrendPoint]:
    """Spending per month per category group (Uncategorized as its own group)."""
    acc: dict[tuple[str, str, int | None], int] = defaultdict(int)
    month = func.strftime("%Y-%m", Transaction.posted_date)
    keys = (month, Category.id.is_(None), CategoryGroup.id, CategoryGroup.name)
    ln = lines()
    stmt = _spending_joins(select(*keys, func.sum(ln.c.amount_cents)).select_from(Transaction), ln)
    for m, uncategorized, gid, gname, amount in session.execute(
        stmt.where(*_scope(f)).group_by(*keys)
    ):
        key = (m, UNCATEGORIZED, None) if uncategorized else (m, gname or "?", gid)
        acc[key] += amount
    moved: dict[str, int] = defaultdict(int)
    for mr in moved_rows(session, f):
        if mr.amount_cents < 0:
            moved[month_key(mr.posted_date)] += mr.amount_cents
    points = [
        TrendPoint(m, g, gid, v, "uncategorized" if gid is None else "group")
        for (m, g, gid), v in sorted(acc.items())
    ]
    name = f"Moved out of {f.group_name}"
    return points + [TrendPoint(m, name, None, v, MOVED_OUT) for m, v in sorted(moved.items())]


def counted_condition() -> ColumnElement[bool]:
    """SQL condition for counted rows (posted, not in a transfer, not on a liability)."""
    return and_(
        Transaction.status == "posted",
        not_(Transaction.id.in_(transfer_ids_select())),
        Transaction.account_id.not_in(liability_ids_select()),
    )
