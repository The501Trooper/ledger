"""Transfer persistence: rematch, manual link/unlink, "not a transfer", unpaired list and
suggestions. Matching logic lives in matcher.py. Callers commit."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, and_, delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from ledger.models import (
    Account,
    Rule,
    Transaction,
    TransactionSplit,
    Transfer,
    TransferExternalRejection,
    TransferRejection,
)
from ledger.transfers.matcher import (
    BANK_TRANSFER_TYPES,
    CARD_AUTOPAY_TEXT,
    AccountInfo,
    MatchTxn,
    OneSidedLoan,
    _free,
    is_transfer_like,
    loan_targets,
    match_transfers,
    upgrade_loan_links,
)

SUGGESTION_WINDOW_DAYS = 3
KIND_ABBR = {"checking": "CHK", "savings": "SAV", "credit": "CC", "external": "EXT"}


class TransferError(Exception):
    pass


@dataclass
class Suggestion:
    txn: Transaction
    days: int
    reason: str
    unlinked: bool = False  # the owner unlinked this pair before (BUG-0015)


def linked_ids(session: Session) -> set[int]:
    ids: set[int] = set()
    for f, t in session.execute(select(Transfer.from_txn_id, Transfer.to_txn_id)):
        ids.update(x for x in (f, t) if x is not None)
    return ids


def _tracked_by_last4(session: Session) -> dict[str, Account]:
    return {
        a.last4: a
        for a in session.scalars(select(Account))
        if a.last4 and a.kind not in ("external", "liability")
    }


def named_account(raw_description: str, by_last4: dict[str, Account]) -> Account | None:
    """The tracked account a description names ("Online Transfer to CHK ...8101")."""
    m = _NAMED_ACCOUNT.search(raw_description)
    return by_last4.get(m.group(1)) if m else None


@dataclass(frozen=True)
class _Event:
    """One movement of money: its rows (one or two), from / to account, size and date."""

    ids: tuple[int, ...]
    src: int | None
    dst: int | None
    cents: int
    on: date


def _events(session: Session) -> list[_Event]:
    """Linked transfers (the external or loan account stands in for a missing side), and
    unlinked rows whose description names another tracked account ("...8101"): their
    direction comes from the sign (FEAT-0023)."""
    f, t = aliased(Transaction), aliased(Transaction)
    out: list[_Event] = []
    seen: set[int] = set()
    for from_id, to_id, ext, src, dst, f_amt, t_amt, f_on, t_on in session.execute(
        select(
            Transfer.from_txn_id,
            Transfer.to_txn_id,
            Transfer.external_account_id,
            f.account_id,
            t.account_id,
            f.amount_cents,
            t.amount_cents,
            f.posted_date,
            t.posted_date,
        )
        .outerjoin(f, f.id == Transfer.from_txn_id)
        .outerjoin(t, t.id == Transfer.to_txn_id)
    ):
        ids = tuple(x for x in (from_id, to_id) if x is not None)
        seen.update(ids)
        out.append(
            _Event(
                ids,
                src if src is not None else ext,
                dst if dst is not None else ext,
                abs(f_amt if f_amt is not None else t_amt or 0),
                f_on or t_on,
            )
        )
    by_last4 = _tracked_by_last4(session)
    for row in session.scalars(
        select(Transaction).where(
            Transaction.raw_description.contains("..."),
            Transaction.not_transfer.is_(False),
            Transaction.dismissed_at.is_(None),
        )
    ):
        if row.id in seen:
            continue
        other = named_account(row.raw_description, by_last4)
        if other is None or other.id == row.account_id:
            continue
        src, dst = (
            (row.account_id, other.id) if row.amount_cents < 0 else (other.id, row.account_id)
        )
        out.append(_Event((row.id,), src, dst, abs(row.amount_cents), row.posted_date))
    return out


def transfer_ends(session: Session) -> dict[int, tuple[int | None, int | None]]:
    """Per row id: (from account, to account) of the money it moves, for transfer rules
    (FEAT-0023). Both sides of a pair get the same ends."""
    return {i: (e.src, e.dst) for e in _events(session) for i in e.ids}


@dataclass
class Pattern:
    """Transfers repeating between the same two accounts for the same amount."""

    src: int | None
    dst: int | None
    cents: int
    count: int = 0
    last: date | None = None
    rule_id: int | None = None  # the transfer rule labelling them, when there is one


def transfer_patterns(session: Session, min_count: int = 2) -> list[Pattern]:
    """Repeating transfers by (from, to, amount), most frequent first, with the transfer
    rule that labels them (FEAT-0023)."""
    rules = set(
        session.scalars(
            select(Rule.id).where(
                or_(
                    Rule.transfer_from_account_id.is_not(None),
                    Rule.transfer_to_account_id.is_not(None),
                )
            )
        )
    )
    rule_of = {
        txn_id: rule_id
        for txn_id, rule_id in session.execute(
            select(Transaction.id, Transaction.rule_id).where(
                Transaction.rule_id.in_(rules), Transaction.label_state == "auto"
            )
        )
        if rule_id is not None
    }
    pats: dict[tuple[int | None, int | None, int], Pattern] = {}
    labelled: dict[tuple[int | None, int | None, int], Counter[int]] = {}
    for e in _events(session):
        key = (e.src, e.dst, e.cents)
        p = pats.setdefault(key, Pattern(e.src, e.dst, e.cents))
        p.count += 1
        p.last = max(p.last, e.on) if p.last else e.on
        for i in e.ids:
            if i in rule_of:
                labelled.setdefault(key, Counter())[rule_of[i]] += 1
                break
    for key, c in labelled.items():
        pats[key].rule_id = c.most_common(1)[0][0]
    out = [p for p in pats.values() if p.count >= min_count]
    return sorted(out, key=lambda p: (-p.count, -p.cents, p.src or 0, p.dst or 0))


def _account_infos(accounts: list[Account]) -> list[AccountInfo]:
    return [AccountInfo(a.id, a.last4, a.kind, a.payment_match_key, a.archived) for a in accounts]


def _candidates(session: Session, accounts: list[Account] | None = None) -> list[Transaction]:
    """Rows the matcher may touch: transfer-like rows (bank transfer types or card
    payments), rows matching an active loan's match key, and posted rows on a liability
    (a loan's own payment rows) (FEAT-0018)."""
    if accounts is None:
        accounts = list(session.scalars(select(Account)))
    keys = {
        a.payment_match_key
        for a in accounts
        if a.kind == "liability" and not a.archived and a.payment_match_key
    }
    liabilities = [a.id for a in accounts if a.kind == "liability"]
    return list(
        session.scalars(
            select(Transaction).where(
                or_(
                    Transaction.bank_type.in_(BANK_TRANSFER_TYPES),
                    Transaction.bank_type == "Payment",
                    Transaction.raw_description.ilike(f"%{CARD_AUTOPAY_TEXT}%"),
                    *(Transaction.normalized_key.startswith(k, autoescape=True) for k in keys),
                    and_(Transaction.account_id.in_(liabilities), Transaction.status == "posted"),
                )
            )
        )
    )


def _match_txn(t: Transaction, linked: set[int], split: set[int]) -> MatchTxn:
    return MatchTxn(
        id=t.id,
        account_id=t.account_id,
        posted_date=t.posted_date,
        amount_cents=t.amount_cents,
        description=t.raw_description,
        bank_type=t.bank_type,
        pending=t.status == "pending",
        linked=t.id in linked or t.id in split,  # a split charge is never a transfer
        manual=t.transfer_manual,
        not_transfer=t.not_transfer,
        normalized_key=t.normalized_key,
    )


def _upgrade_loan_links(
    session: Session,
    liabilities: list[int],
    txns: list[MatchTxn],
    rejected: set[frozenset[int]],
) -> set[int]:
    """Complete one-sided links to a liability (`loan` or hand-made) whose loan-side row
    has appeared. The link keeps its id and method. Returns the loan rows now used."""
    one_sided = list(
        session.scalars(
            select(Transfer).where(
                Transfer.external_account_id.in_(liabilities),
                Transfer.method.in_(("loan", "manual")),
            )
        )
    )
    if not one_sided:
        return set()
    by_id = {tr.id: tr for tr in one_sided}
    links = []
    for tr in one_sided:
        side = tr.from_txn_id if tr.from_txn_id is not None else tr.to_txn_id
        t = session.get(Transaction, side) if side is not None else None
        if t is not None and tr.external_account_id is not None:
            links.append(OneSidedLoan(tr.id, _match_txn(t, set(), set()), tr.external_account_id))
    used: set[int] = set()
    for transfer_id, loan_txn_id in upgrade_loan_links(links, txns, rejected):
        tr = by_id[transfer_id]
        if tr.from_txn_id is not None:
            tr.to_txn_id = loan_txn_id
        else:  # money in from the loan: the loan row is the "from" side
            tr.from_txn_id = loan_txn_id
        tr.external_account_id = None
        used.add(loan_txn_id)
    session.flush()
    return used


def rematch(session: Session) -> int:
    """Run the matcher over every unlinked row and persist new links. Returns the count of
    new links plus upgraded loan links.

    Automatic one-sided links to an account that is no longer `external` (the owner now
    tracks it) are dropped first so the rows can pair with the real counterpart. One-sided
    links to a liability are kept, and upgraded to two-sided once the loan's own row
    appears (FEAT-0018)."""
    accounts = list(session.scalars(select(Account)))
    tracked_ids = [a.id for a in accounts if a.kind != "external"]
    session.execute(
        delete(Transfer).where(
            Transfer.method == "external", Transfer.external_account_id.in_(tracked_ids)
        )
    )
    session.flush()
    linked = linked_ids(session)
    split = set(session.scalars(select(TransactionSplit.transaction_id)))
    candidates = _candidates(session, accounts)
    txns = [_match_txn(t, linked, split) for t in candidates]
    rejected = {
        frozenset(pair)
        for pair in session.execute(select(TransferRejection.txn_a_id, TransferRejection.txn_b_id))
    }
    liabilities = [a.id for a in accounts if a.kind == "liability"]
    upgraded = _upgrade_loan_links(session, liabilities, txns, rejected)
    if upgraded:  # those loan rows are taken now
        txns = [_match_txn(t, linked | upgraded, split) for t in candidates]
    rejected_external = {
        (t, a)
        for t, a in session.execute(
            select(TransferExternalRejection.txn_id, TransferExternalRejection.account_id)
        )
    }
    links = match_transfers(txns, _account_infos(accounts), rejected, rejected_external)
    for lk in links:
        session.add(
            Transfer(
                from_txn_id=lk.from_id,
                to_txn_id=lk.to_id,
                external_account_id=lk.external_account_id,
                method=lk.method,
                bank_ref=lk.bank_ref,
            )
        )
    session.flush()
    return len(links) + len(upgraded)


def loan_key_rows(session: Session, liability_id: int, key: str) -> list[Transaction]:
    """The rows the `loan` tier would link to this liability if its match key were `key`,
    plus the rows already linked to it that the key names; newest first (the match key
    preview, FEAT-0018). Same eligibility as the matcher: a free row (posted, unlinked, not
    split, not hand-linked, not "not a transfer"), not unlinked from this liability before,
    whose key fits this liability alone."""
    accounts = list(session.scalars(select(Account)))
    infos = [
        AccountInfo(
            a.id, a.last4, a.kind, key if a.id == liability_id else a.payment_match_key, a.archived
        )
        for a in accounts
    ]
    to = aliased(Transaction)
    mine = set(
        session.scalars(
            select(Transfer.from_txn_id)
            .outerjoin(to, to.id == Transfer.to_txn_id)
            .where(
                Transfer.from_txn_id.is_not(None),
                or_(Transfer.external_account_id == liability_id, to.account_id == liability_id),
            )
        )
    )
    linked = linked_ids(session)
    split = set(session.scalars(select(TransactionSplit.transaction_id)))
    rejected = set(
        session.scalars(
            select(TransferExternalRejection.txn_id).where(
                TransferExternalRejection.account_id == liability_id
            )
        )
    )
    rows = session.scalars(
        select(Transaction)
        .where(
            Transaction.status == "posted",
            Transaction.amount_cents < 0,
            Transaction.normalized_key.startswith(key, autoescape=True),
        )
        .order_by(Transaction.posted_date.desc(), Transaction.id)
    )
    return [
        t
        for t in rows
        if t.id in mine
        or (
            _free(m := _match_txn(t, linked, split))
            and t.id not in rejected
            and loan_targets(m, infos) == [liability_id]
        )
    ]


def _pair_key(x: int, y: int) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    a, b = sorted((x, y))
    return TransferRejection.txn_a_id == a, TransferRejection.txn_b_id == b


def _get_txn(session: Session, txn_id: int) -> Transaction:
    t = session.get(Transaction, txn_id)
    if t is None:
        raise TransferError(f"Transaction {txn_id} not found")
    return t


def link(
    session: Session, txn_id: int, counterpart_id: int | None, external_account_id: int | None
) -> Transfer:
    """Manual link: to a counterpart transaction, or one-sided to an external account or a
    liability (a loan payment before the loan has data, FEAT-0018)."""
    if (counterpart_id is None) == (external_account_id is None):
        raise TransferError("Give either a counterpart transaction or an external account")
    t = _get_txn(session, txn_id)
    linked = linked_ids(session)
    if t.id in linked:
        raise TransferError("Transaction is already part of a transfer; unlink it first")
    if session.scalar(
        select(TransactionSplit.id).where(
            TransactionSplit.transaction_id.in_([txn_id, counterpart_id or 0])
        )
    ):
        raise TransferError("A split charge can't be a transfer; unsplit it first")
    if t.amount_cents == 0:
        raise TransferError("A zero-amount transaction can't be a transfer")
    if t.status == "pending":
        raise TransferError("A pending transaction can't be linked; wait until it posts")
    if counterpart_id is not None:
        c = _get_txn(session, counterpart_id)
        if c.account_id == t.account_id:
            raise TransferError("A transfer needs two different accounts")
        if c.amount_cents != -t.amount_cents:
            raise TransferError("The two sides must have opposite amounts")
        if c.id in linked:
            raise TransferError("The counterpart is already part of a transfer; unlink it first")
        if c.status == "pending":
            raise TransferError("A pending transaction can't be linked; wait until it posts")
        out_, in_ = (t, c) if t.amount_cents < 0 else (c, t)
        tr = Transfer(from_txn_id=out_.id, to_txn_id=in_.id, method="manual")
        session.execute(delete(TransferRejection).where(*_pair_key(t.id, c.id)))  # changed mind
        c.transfer_manual = True
        c.not_transfer = False
    else:
        ext = session.get(Account, external_account_id)
        if ext is None or ext.kind not in ("external", "liability"):
            raise TransferError("Choose an external or loan account")
        own = session.get(Account, t.account_id)
        if ext.kind == "liability" and own is not None and own.kind == "liability":
            raise TransferError("A row on a loan can't be linked to a loan")
        tr = Transfer(
            from_txn_id=t.id if t.amount_cents < 0 else None,
            to_txn_id=t.id if t.amount_cents > 0 else None,
            external_account_id=ext.id,
            method="manual",
        )
        session.execute(  # changed mind
            delete(TransferExternalRejection).where(
                TransferExternalRejection.txn_id == t.id,
                TransferExternalRejection.account_id == ext.id,
            )
        )
    t.transfer_manual = True
    t.not_transfer = False
    session.add(tr)
    session.flush()
    return tr


def unlink(session: Session, transfer_id: int) -> None:
    """Remove a link. Both rows become manual so the matcher won't link them again, and
    the pair is remembered so it never re-links even once both sides are freed."""
    tr = session.get(Transfer, transfer_id)
    if tr is None:
        raise TransferError("Transfer not found")
    if tr.from_txn_id is not None and tr.to_txn_id is not None:
        a, b = sorted((tr.from_txn_id, tr.to_txn_id))
        if session.get(TransferRejection, (a, b)) is None:
            session.add(TransferRejection(txn_a_id=a, txn_b_id=b))
    elif tr.external_account_id is not None:
        side = tr.from_txn_id if tr.from_txn_id is not None else tr.to_txn_id
        key = (side, tr.external_account_id)
        if side is not None and session.get(TransferExternalRejection, key) is None:
            session.add(TransferExternalRejection(txn_id=side, account_id=tr.external_account_id))
    for txn_id in (tr.from_txn_id, tr.to_txn_id):
        if txn_id is not None:
            _get_txn(session, txn_id).transfer_manual = True
    session.delete(tr)
    session.flush()


def set_not_transfer(session: Session, txn_id: int, value: bool) -> Transaction:
    t = _get_txn(session, txn_id)
    if value and t.id in linked_ids(session):
        raise TransferError("Transaction is part of a transfer; unlink it first")
    t.not_transfer = value
    session.flush()
    return t


def unpaired(session: Session) -> list[Transaction]:
    """Posted rows with no transfer that the owner hasn't dismissed and that look
    transfer-like, or whose key fits two loans (FEAT-0018)."""
    accounts = list(session.scalars(select(Account)))
    kinds = {a.id: a.kind for a in accounts}
    infos = _account_infos(accounts)
    linked = linked_ids(session)
    # A row a transfer rule labelled is accounted for, paired or not (FEAT-0023).
    by_transfer_rule = set(
        session.scalars(
            select(Rule.id).where(
                or_(
                    Rule.transfer_from_account_id.is_not(None),
                    Rule.transfer_to_account_id.is_not(None),
                )
            )
        )
    )
    rows = [
        t
        for t in _candidates(session, accounts)
        if t.status == "posted"
        and not t.not_transfer
        and t.id not in linked
        and t.rule_id not in by_transfer_rule
        and (
            is_transfer_like(m := _as_match(t), kinds.get(t.account_id, ""))
            or len(loan_targets(m, infos)) >= 2
        )
    ]
    return sorted(rows, key=lambda t: (t.posted_date, t.id), reverse=True)


_NAMED_ACCOUNT = re.compile(r"\.\.\.\s*(\d{4})\b")


def before_history(session: Session, rows: list[Transaction]) -> list[tuple[int, date, int]]:
    """(account id, its first row's date, rows) for unpaired rows that name another tracked
    account ("Online Transfer to CHK ...8101") but are dated before that account's first
    row: the other side was never imported, so no match is possible (FEAT-0022)."""
    by_last4 = _tracked_by_last4(session)
    first = dict(
        session.execute(
            select(Transaction.account_id, func.min(Transaction.posted_date)).group_by(
                Transaction.account_id
            )
        ).all()
    )
    counts: Counter[int] = Counter()
    for t in rows:
        acct = named_account(t.raw_description, by_last4)
        if acct is None or acct.id == t.account_id:
            continue
        start = first.get(acct.id)
        if start is None or t.posted_date < start:
            counts[acct.id] += 1
    return [(aid, first[aid], n) for aid, n in sorted(counts.items()) if aid in first]


def _as_match(t: Transaction) -> MatchTxn:
    return MatchTxn(
        t.id,
        t.account_id,
        t.posted_date,
        t.amount_cents,
        t.raw_description,
        t.bank_type,
        normalized_key=t.normalized_key,
    )


def account_label(acct: Account) -> str:
    abbr = KIND_ABBR.get(acct.kind, acct.kind.upper())
    return f"{abbr} ··{acct.last4}" if acct.last4 else f"{abbr} {acct.name}"


def suggestions(session: Session, txn: Transaction, limit: int = 5) -> list[Suggestion]:
    """Counterpart candidates: other tracked account, opposite amount, within ±3 days,
    posted, not linked, not dismissed. Nearest date first; a pair the owner unlinked comes
    last and says so (BUG-0015)."""
    linked = linked_ids(session)
    rejected = {
        b if a == txn.id else a
        for a, b in session.execute(
            select(TransferRejection.txn_a_id, TransferRejection.txn_b_id).where(
                or_(TransferRejection.txn_a_id == txn.id, TransferRejection.txn_b_id == txn.id)
            )
        )
    }
    lo = txn.posted_date.toordinal() - SUGGESTION_WINDOW_DAYS
    hi = txn.posted_date.toordinal() + SUGGESTION_WINDOW_DAYS
    rows = session.scalars(
        select(Transaction).where(
            Transaction.account_id != txn.account_id,
            Transaction.amount_cents == -txn.amount_cents,
            Transaction.status == "posted",
            Transaction.not_transfer.is_(False),
        )
    )
    accounts = {a.id: a for a in session.scalars(select(Account))}
    out: list[Suggestion] = []
    for c in rows:
        if c.id in linked or not lo <= c.posted_date.toordinal() <= hi:
            continue
        days = abs((c.posted_date - txn.posted_date).days)
        out_, in_ = (txn, c) if txn.amount_cents < 0 else (c, txn)
        src, dst = account_label(accounts[out_.account_id]), account_label(accounts[in_.account_id])
        reason = f"same amount, {days} day{'' if days == 1 else 's'}, {src} → {dst}"
        if c.id in rejected:
            reason += " · you unlinked these before"
        out.append(Suggestion(c, days, reason, c.id in rejected))
    out.sort(key=lambda s: (s.txn.id in rejected, s.days, s.txn.id))
    return out[:limit]


def transfer_info(session: Session, txn_ids: list[int]) -> dict[int, tuple[int, str]]:
    """txn id -> (transfer id, method) for the given transactions."""
    if not txn_ids:
        return {}
    rows = session.execute(
        select(Transfer.id, Transfer.method, Transfer.from_txn_id, Transfer.to_txn_id).where(
            or_(Transfer.from_txn_id.in_(txn_ids), Transfer.to_txn_id.in_(txn_ids))
        )
    )
    info: dict[int, tuple[int, str]] = {}
    for tid, method, f, t in rows:
        for x in (f, t):
            if x is not None:
                info[x] = (tid, method)
    return info


def dismissed(session: Session) -> list[Transaction]:
    """Rows the owner marked "not a transfer", newest first (so they can be restored)."""
    return list(
        session.scalars(
            select(Transaction)
            .where(Transaction.not_transfer.is_(True))
            .order_by(Transaction.posted_date.desc(), Transaction.id.desc())
        )
    )
