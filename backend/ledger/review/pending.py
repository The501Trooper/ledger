"""Review › Pending (FEAT-0012): pending charges a newer import proved never posted.

Dismiss is a soft delete (`dismissed_at`): the row is hidden everywhere but stays stored,
so a re-imported older file still counts it as a duplicate. Undo clears it, and a later
import that reconciles the row to a posted charge clears it too. Keep waiting clears the
flag; the next import that still doesn't confirm the row flags it again.
"""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ledger.locks import WRITE_LOCK
from ledger.models import Account, Transaction


class PendingError(ValueError):
    pass


@dataclass(frozen=True)
class PendingRow:
    id: int
    account_id: int
    account_last4: str | None
    account_kind: str
    posted_date: date
    raw_description: str
    amount_cents: int
    age_days: int
    dismissed_at: datetime | None = None
    account_name: str = ""  # shown instead of the number when chosen


def list_pending(session: Session, today: date | None = None) -> list[PendingRow]:
    today = today or date.today()
    rows = session.execute(
        select(Transaction, Account)
        .join(Account, Account.id == Transaction.account_id)
        .where(
            Transaction.status == "pending",
            Transaction.pending_unmatched.is_(True),
            Transaction.dismissed_at.is_(None),
        )
        .order_by(Transaction.posted_date, Transaction.id)
    )
    return [
        PendingRow(
            t.id,
            a.id,
            a.last4,
            a.kind,
            t.posted_date,
            t.raw_description,
            t.amount_cents,
            (today - t.posted_date).days,
            account_name=a.name,
        )
        for t, a in rows
    ]


def list_dismissed(
    session: Session, limit: int = 50, today: date | None = None
) -> list[PendingRow]:
    """The most recently dismissed rows, so a dismiss can be undone later (BUG-0010)."""
    today = today or date.today()
    rows = session.execute(
        select(Transaction, Account)
        .join(Account, Account.id == Transaction.account_id)
        .where(Transaction.status == "pending", Transaction.dismissed_at.is_not(None))
        .order_by(Transaction.dismissed_at.desc(), Transaction.id.desc())
        .limit(limit)
    )
    return [
        PendingRow(
            t.id,
            a.id,
            a.last4,
            a.kind,
            t.posted_date,
            t.raw_description,
            t.amount_cents,
            (today - t.posted_date).days,
            t.dismissed_at,
            account_name=a.name,
        )
        for t, a in rows
    ]


def _check(session: Session, ids: list[int], *, dismissed: bool) -> None:
    """Every row must be pending, flagged as never posted, and (not) dismissed: what the
    tab lists, or what Undo can bring back (BUG-0010)."""
    rows = list(session.scalars(select(Transaction).where(Transaction.id.in_(ids))))
    if len(rows) != len(ids):
        raise PendingError("Unknown transaction")
    for t in rows:
        if t.status != "pending":
            raise PendingError("Only pending rows can be dismissed or kept waiting")
        if dismissed and t.dismissed_at is None:
            raise PendingError("Only a dismissed row can be restored")
        if not dismissed and (t.dismissed_at is not None or not t.pending_unmatched):
            raise PendingError("This row isn't listed under Review › Pending")


def _set(session: Session, ids: list[int], *, dismissed: bool, **values: object) -> list[int]:
    """Change listed (or dismissed) pending rows. Holds the import write lock, so a commit
    that posts one of them can't interleave; the UPDATE is guarded on status too."""
    ids = sorted(set(ids))
    with WRITE_LOCK:
        session.rollback()  # read after any import that held the lock
        _check(session, ids, dismissed=dismissed)
        session.execute(
            update(Transaction)
            .where(Transaction.id.in_(ids), Transaction.status == "pending")
            .values(**values)
        )
        session.commit()
    return ids


def dismiss(session: Session, ids: list[int]) -> list[int]:
    return _set(session, ids, dismissed=False, dismissed_at=datetime.now())


def restore(session: Session, ids: list[int]) -> list[int]:
    """Undo a dismiss. Safe to repeat: rows already restored, or revived because they
    posted meanwhile, are skipped rather than failing the batch."""
    with WRITE_LOCK:
        session.rollback()
        found = set(session.scalars(select(Transaction.id).where(Transaction.id.in_(ids))))
        if found != set(ids):
            raise PendingError("Unknown transaction")
        session.execute(
            update(Transaction)
            .where(
                Transaction.id.in_(ids),
                Transaction.status == "pending",
                Transaction.dismissed_at.is_not(None),
            )
            .values(dismissed_at=None)
        )
        session.commit()
    return sorted(set(ids))


def keep_waiting(session: Session, ids: list[int]) -> list[int]:
    return _set(session, ids, dismissed=False, pending_unmatched=False)
