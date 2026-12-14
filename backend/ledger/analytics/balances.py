"""Account balances and net worth (spec §7, plan M5). Callers never commit.

Balances use every posted row, transfers included (a transfer moves money between
balances and nets out of net worth). Pending rows are never in a balance, matching
Chase's own Balance column; they are reported per account.

- Bank accounts (rows carry Chase's balance): the end-of-day balance is the previous
  end-of-day plus the day's sum when that is one of the day's balances (the import
  continuity rule), else the newest row's balance, so a gap resyncs on the bank's figure.
- Running accounts (cards, or no balance data): opening balance + running sum. The
  opening balance is signed (owed is negative) and is the balance at the start of
  `opening_balance_date`, or before the first row when there is no date.
- Before its first row an account holds its pre-data balance (`before_first`).
"""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger.models import Account, AccountValuation, Transaction, Transfer

Point = tuple[date, int]


@dataclass(frozen=True)
class BalRow:
    posted_date: date
    amount_cents: int
    balance_cents: int | None
    row_index: int  # 0 = newest in its file
    import_id: int = 0


@dataclass(frozen=True)
class Series:
    points: list[Point]  # end-of-day balance on each day with posted rows, ascending
    before_first: int  # balance before the first row
    source: str  # "bank" | "running" | "loan" | "valuation"


def daily_balances(
    rows: Iterable[BalRow], opening_cents: int = 0, opening_date: date | None = None
) -> Series:
    days: dict[date, list[BalRow]] = defaultdict(list)
    for r in rows:
        days[r.posted_date].append(r)
    if not days:
        return Series([], opening_cents, "running")
    ordered = sorted(days)
    bank = any(r.balance_cents is not None for rs in days.values() for r in rs)
    if not bank:
        anchor = opening_cents - sum(
            r.amount_cents
            for d in ordered
            if opening_date is not None and d < opening_date
            for r in days[d]
        )
        points: list[Point] = []
        running = anchor
        for d in ordered:
            running += sum(r.amount_cents for r in days[d])
            points.append((d, running))
        return Series(points, anchor, "running")

    points = []
    prev: int | None = None
    for d in ordered:
        day_rows = days[d]
        total = sum(r.amount_cents for r in day_rows)
        with_bal = [r for r in day_rows if r.balance_cents is not None]
        if not with_bal:
            eod = (prev if prev is not None else opening_cents) + total
        elif prev is not None and prev + total in {r.balance_cents for r in with_bal}:
            eod = prev + total
        else:
            # The day's last row is the one no other same-day row starts from (each row
            # starts at balance − amount). Ambiguous (zero amounts, duplicates): newest.
            starts = {(r.balance_cents or 0) - r.amount_cents for r in with_bal}
            ends = {r.balance_cents for r in with_bal if r.balance_cents not in starts}
            if len(ends) == 1:
                eod = ends.pop() or 0
            else:
                newest = min(with_bal, key=lambda r: (-r.import_id, r.row_index))
                eod = newest.balance_cents or 0
        points.append((d, eod))
        prev = eod
    first_day = ordered[0]
    before = points[0][1] - sum(r.amount_cents for r in days[first_day])
    return Series(points, before, "bank")


def loan_series(rows: Iterable[BalRow], valuations: list[Point]) -> Series:
    """A liability's series (FEAT-0018). A loan's rows are payments, not a running sum from
    zero, so the balance column is the truth: each data day ends at its newest row's
    balance. Valuations before the first data day come first; later ones are ignored.
    With no rows the owner's valuations are the series."""
    days: dict[date, list[BalRow]] = defaultdict(list)
    for r in rows:
        if r.balance_cents is not None:
            days[r.posted_date].append(r)
    if not days:
        return Series(sorted(valuations), 0, "valuation")
    ordered = sorted(days)
    points: list[Point] = [(d, v) for d, v in sorted(valuations) if d < ordered[0]]
    for d in ordered:
        newest = min(days[d], key=lambda r: (-r.import_id, r.row_index))
        points.append((d, newest.balance_cents or 0))
    return Series(points, 0, "loan")


def value_at(s: Series, d: date) -> int:
    """End-of-day balance on `d` (carried forward; the pre-data balance before row one)."""
    i = bisect_right(s.points, (d, float("inf")))
    return s.points[i - 1][1] if i else s.before_first


@dataclass(frozen=True)
class AccountBalance:
    account_id: int
    last4: str | None
    name: str
    kind: str
    archived: bool
    source: str
    opening_cents: int  # balance before the account's first row
    opening_set: bool  # an opening balance or date is configured
    start_cents: int  # balance at the start of the range
    end_cents: int  # end-of-day balance on the range's last day
    pending_cents: int  # pending rows, never in a balance
    first_date: date | None
    last_date: date | None
    points: list[Point]


@dataclass(frozen=True)
class ExternalFlow:
    account_id: int
    last4: str | None
    name: str
    sent_cents: int  # ≤ 0
    received_cents: int  # ≥ 0


@dataclass(frozen=True)
class Balances:
    start: date | None
    end: date | None
    accounts: list[AccountBalance] = field(default_factory=list)
    net_worth: list[Point] = field(default_factory=list)
    external: list[ExternalFlow] = field(default_factory=list)


def balances(
    session: Session,
    start: date | None = None,
    end: date | None = None,
    account_id: int | None = None,
    members: frozenset[int] | None = None,
) -> Balances:
    q = select(Account).order_by(Account.kind, Account.name)
    if account_id is not None:
        q = q.where(Account.id == account_id)
    if members is not None:  # an account group (FEAT-0016): its accounts, net worth = their sum
        q = q.where(Account.id.in_(sorted(members)))
    accounts = list(session.scalars(q))
    tracked = [a for a in accounts if a.kind != "external"]
    ids = [a.id for a in tracked]

    rows: dict[int, list[BalRow]] = defaultdict(list)
    for r in session.execute(
        select(
            Transaction.account_id,
            Transaction.posted_date,
            Transaction.amount_cents,
            Transaction.balance_cents,
            Transaction.row_index,
            Transaction.import_id,
        ).where(Transaction.status == "posted", Transaction.account_id.in_(ids))
    ):
        rows[r.account_id].append(BalRow(*r[1:]))

    vals: dict[int, list[Point]] = defaultdict(list)
    for v in session.execute(
        select(AccountValuation.account_id, AccountValuation.as_of, AccountValuation.value_cents)
        .where(AccountValuation.account_id.in_(ids))
        .order_by(AccountValuation.as_of)
    ):
        vals[v.account_id].append((v.as_of, v.value_cents))

    series = {
        a.id: (
            loan_series(rows[a.id], vals[a.id])
            if a.kind == "liability"
            else daily_balances(rows[a.id], a.opening_balance_cents, a.opening_balance_date)
        )
        for a in tracked
    }
    firsts = [s.points[0][0] for s in series.values() if s.points]
    lasts = [s.points[-1][0] for s in series.values() if s.points]
    lo = start or (min(firsts) if firsts else None)
    hi = end or (max(lasts) if lasts else None)
    # A one-sided range outside the data: keep start <= end (BUG-0006).
    if lo is not None and hi is not None and lo > hi:
        lo, hi = (hi, hi) if start is None else (lo, lo)
    # Pending charges in the range, not counting ones a newer import proved never posted.
    pq = select(Transaction.account_id, func.sum(Transaction.amount_cents)).where(
        Transaction.status == "pending",
        Transaction.dismissed_at.is_(None),
        Transaction.pending_unmatched.is_(False),
        Transaction.account_id.in_(ids),
    )
    # Only an explicit range limits them: pending rows are usually newer than the last
    # posted day, which is the default end.
    if start is not None:
        pq = pq.where(Transaction.posted_date >= start)
    if end is not None:
        pq = pq.where(Transaction.posted_date <= end)
    pending = dict(session.execute(pq.group_by(Transaction.account_id)).all())

    out: list[AccountBalance] = []
    for a in tracked:
        s = series[a.id]
        pts = _window(s, lo, hi)
        out.append(
            AccountBalance(
                account_id=a.id,
                last4=a.last4,
                name=a.name,
                kind=a.kind,
                archived=a.archived,
                source=s.source,
                opening_cents=s.before_first,
                opening_set=a.opening_balance_cents != 0 or a.opening_balance_date is not None,
                start_cents=value_at(s, lo - timedelta(days=1)) if lo else s.before_first,
                end_cents=value_at(s, hi) if hi else s.before_first,
                pending_cents=int(pending.get(a.id) or 0),
                first_date=s.points[0][0] if s.points else None,
                last_date=s.points[-1][0] if s.points else None,
                points=pts,
            )
        )

    dates = sorted({d for a in out for d, _ in a.points})
    net = [(d, sum(value_at(series[a.id], d) for a in tracked)) for d in dates]
    return Balances(lo, hi, out, net, _external(session, accounts, start, end))


def _window(s: Series, lo: date | None, hi: date | None) -> list[Point]:
    """Points in [lo, hi], with the carried value at lo and at hi."""
    if lo is None or hi is None:
        return list(s.points)
    pts: list[Point] = [(lo, value_at(s, lo))]
    pts += [(d, v) for d, v in s.points if lo < d <= hi]
    if pts[-1][0] < hi:
        pts.append((hi, value_at(s, hi)))
    return pts


def _external(
    session: Session, accounts: list[Account], start: date | None, end: date | None
) -> list[ExternalFlow]:
    ext = [a for a in accounts if a.kind == "external"]
    if not ext:
        return []
    side = func.coalesce(Transfer.from_txn_id, Transfer.to_txn_id)
    q = (
        select(Transfer.external_account_id, Transaction.amount_cents)
        .join(Transaction, Transaction.id == side)
        .where(
            Transfer.external_account_id.in_([a.id for a in ext]),
            Transaction.status == "posted",
        )
    )
    if start is not None:
        q = q.where(Transaction.posted_date >= start)
    if end is not None:
        q = q.where(Transaction.posted_date <= end)
    sent: dict[int, int] = defaultdict(int)
    received: dict[int, int] = defaultdict(int)
    for acct, amount in session.execute(q):
        if acct is None:
            continue
        if amount < 0:
            sent[acct] += amount
        else:
            received[acct] += amount
    return [ExternalFlow(a.id, a.last4, a.name, sent[a.id], received[a.id]) for a in ext]
