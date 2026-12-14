"""Loan progress (FEAT-0018): the balance history from `balances`, what the owner paid
from their own accounts (linked transfers), and the lender's principal/interest split."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from ledger.analytics.balances import balances
from ledger.models import Account, Transaction, TransactionLoanParts, Transfer

LINK_METHODS = ("loan", "manual")


@dataclass(frozen=True)
class Linked:
    total_cents: int
    count: int
    first_date: date | None
    last_date: date | None


@dataclass(frozen=True)
class Parts:
    principal_cents: int
    interest_cents: int
    fees_cents: int


@dataclass(frozen=True)
class Payment:
    date: date
    amount_cents: int
    txn_id: int
    from_account_id: int | None
    method: str | None
    principal_cents: int | None
    interest_cents: int | None


@dataclass(frozen=True)
class LoanProgress:
    account: Account
    points: list[tuple[date, int]]
    current_cents: int | None
    current_as_of: date | None
    original_cents: int | None
    paid_off_pct: float | None
    paid_off_on: date | None
    linked: Linked
    parts: Parts | None
    payments: list[Payment]


def loan_progress(session: Session, account_id: int) -> LoanProgress | None:
    acct = session.get(Account, account_id)
    if acct is None or acct.kind != "liability":
        return None
    bal = balances(session, account_id=account_id)
    points = list(bal.accounts[0].points) if bal.accounts else []
    current = points[-1][1] if points else None
    as_of = points[-1][0] if points else None
    original = acct.original_amount_cents
    pct = None
    if current is not None and original:
        pct = 1 - (-current) / original
    paid_off_on = next((d for d, v in points if v == 0), None)

    out_side = aliased(Transaction)
    out_acct = aliased(Account)
    # Money-out sides on the owner's own (non-liability) accounts, one- or two-sided.
    two_sided = (
        select(Transfer.id, Transfer.method, Transfer.to_txn_id, out_side)
        .join(Transaction, Transaction.id == Transfer.to_txn_id)
        .join(out_side, out_side.id == Transfer.from_txn_id)
        .where(Transaction.account_id == acct.id)
    )
    one_sided = (
        select(Transfer.id, Transfer.method, Transfer.to_txn_id, out_side)
        .join(out_side, out_side.id == Transfer.from_txn_id)
        .where(Transfer.external_account_id == acct.id, Transfer.to_txn_id.is_(None))
    )
    links: list[tuple[str, int | None, Transaction]] = []
    for q in (two_sided, one_sided):
        q = (
            q.join(out_acct, out_acct.id == out_side.account_id)
            .where(
                Transfer.method.in_(LINK_METHODS),
                out_side.status == "posted",
                out_acct.kind.notin_(("liability", "external")),
            )
            .order_by(Transfer.id)
        )
        for row in session.execute(q):
            links.append((row.method, row.to_txn_id, row[3]))

    total = -sum(t.amount_cents for _, _, t in links)
    dates = [t.posted_date for _, _, t in links]
    linked = Linked(total, len(links), min(dates, default=None), max(dates, default=None))

    prow = session.execute(
        select(
            func.sum(TransactionLoanParts.principal_cents),
            func.sum(TransactionLoanParts.interest_cents),
            func.sum(func.coalesce(TransactionLoanParts.fees_cents, 0)),
            func.count(),
        )
        .join(Transaction, Transaction.id == TransactionLoanParts.transaction_id)
        .where(Transaction.account_id == acct.id)
    ).one()
    parts = Parts(int(prow[0]), int(prow[1]), int(prow[2])) if prow[3] else None

    payer = {to: (t.account_id, m) for m, to, t in links if to is not None}
    part_by_txn = {
        p.transaction_id: p
        for p in session.scalars(
            select(TransactionLoanParts)
            .join(Transaction, Transaction.id == TransactionLoanParts.transaction_id)
            .where(Transaction.account_id == acct.id)
        )
    }
    payments: list[Payment] = []
    for t in session.scalars(
        select(Transaction).where(
            Transaction.account_id == acct.id,
            Transaction.status == "posted",
            Transaction.amount_cents > 0,
        )
    ):
        from_acct, method = payer.get(t.id, (None, None))
        p = part_by_txn.get(t.id)
        payments.append(
            Payment(
                t.posted_date,
                t.amount_cents,
                t.id,
                from_acct,
                method,
                p.principal_cents if p else None,
                p.interest_cents if p else None,
            )
        )
    for method, to, t in links:
        if to is None:
            payments.append(
                Payment(t.posted_date, -t.amount_cents, t.id, t.account_id, method, None, None)
            )
    payments.sort(key=lambda p: (p.date, p.txn_id), reverse=True)
    return LoanProgress(
        acct, points, current, as_of, original, pct, paid_off_on, linked, parts, payments
    )
