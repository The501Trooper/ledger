"""Pure transfer matching (spec §5 step 6). No DB access; see service.py for persistence.

Tiers, applied in order to rows the matcher may touch (posted, not already linked, not
handled by hand, not marked "not a transfer"):

1. txn_id:      same `transaction#` in two different accounts with opposite amounts.
2. amount_date: bank LOAN_PMT "card ending in NNNN" <-> card `Payment` on account NNNN,
                opposite amount, posted within ±5 days, nearest date wins. A Chase card
                autopay debit ("CHASE CREDIT CRD AUTOPAY", names no card) matches a
                `Payment` on any credit account the same way.
   2b.          a transfer-like row naming a tracked counterparty `...NNNN` <-> a
                transfer-like row in that account, opposite amount, within ±3 days,
                nearest wins (e.g. ODP transfers, which carry no transaction#).
3. external:    counterparty `...NNNN` is an external account -> one-sided transfer.
4. loan:        a money-out row whose `normalized_key` starts with exactly one active
                liability's `payment_match_key` (need not look transfer-like) <-> the
                loan's own row, opposite amount, within ±5 days, nearest wins; with no
                such row, a one-sided link to the liability (FEAT-0018).
5. Anything else transfer-like stays unpaired (listed in Review > Transfers), as does a
   row whose key fits two liabilities.

Existing links are never changed by `match_transfers`; running it again only adds links.
`upgrade_loan_links` is the one exception: it completes a one-sided link to a liability
once the loan's own row appears.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import date

CARD_PAYMENT_WINDOW_DAYS = 5
FALLBACK_WINDOW_DAYS = 3
BANK_TRANSFER_TYPES = frozenset({"ACCT_XFER", "LOAN_PMT"})

_REF = re.compile(r"TRANSACTION#:\s*(\d+)", re.I)
_COUNTERPARTY = re.compile(r"\b(?:CHK|SAV|CHECKING|SAVINGS)\s*\.\.\.\s*(\d{4})\b", re.I)
_CARD = re.compile(r"CARD ENDING IN\s*(\d{4})", re.I)
# Chase card autopay debits on the bank side; they don't name the card.
CARD_AUTOPAY_TEXT = "CHASE CREDIT CRD AUTOPAY"
_AUTOPAY = re.compile(rf"\b{CARD_AUTOPAY_TEXT}\b", re.I)


@dataclass(frozen=True)
class MatchTxn:
    id: int
    account_id: int
    posted_date: date
    amount_cents: int
    description: str
    bank_type: str | None
    pending: bool = False
    linked: bool = False
    manual: bool = False
    not_transfer: bool = False
    normalized_key: str = ""


@dataclass(frozen=True)
class AccountInfo:
    id: int
    last4: str | None
    kind: str
    match_key: str | None = None  # liabilities: normalized `payment_match_key`
    archived: bool = False


@dataclass(frozen=True)
class NewLink:
    from_id: int | None
    to_id: int | None
    external_account_id: int | None
    method: str
    bank_ref: str | None


def bank_ref(description: str) -> str | None:
    m = _REF.search(description)
    return m.group(1) if m else None


def counterparty_last4(description: str) -> str | None:
    m = _COUNTERPARTY.search(description)
    return m.group(1) if m else None


def card_last4(description: str) -> str | None:
    m = _CARD.search(description)
    return m.group(1) if m else None


def is_card_autopay(description: str) -> bool:
    return _AUTOPAY.search(description) is not None


def is_transfer_like(t: MatchTxn, account_kind: str) -> bool:
    """Bank ACCT_XFER / LOAN_PMT rows, Chase card autopay debits, and payments received
    on a credit card."""
    if t.bank_type in BANK_TRANSFER_TYPES:
        return True
    if account_kind == "credit":
        return t.bank_type == "Payment"
    return is_card_autopay(t.description)


@dataclass(frozen=True)
class OneSidedLoan:
    """An existing one-sided transfer from `txn` to the liability `liability_id`."""

    transfer_id: int
    txn: MatchTxn
    liability_id: int


def loan_targets(t: MatchTxn, accounts: Iterable[AccountInfo]) -> list[int]:
    """Ids of the non-archived liabilities whose match key prefixes this money-out row's
    `normalized_key`. Rows on a liability account have no targets."""
    accts = list(accounts)
    own = next((a for a in accts if a.id == t.account_id), None)
    if t.amount_cents >= 0 or own is None or own.kind == "liability":
        return []
    return [
        a.id
        for a in accts
        if a.kind == "liability"
        and not a.archived
        and a.match_key
        and t.normalized_key.startswith(a.match_key)
    ]


def _free(t: MatchTxn) -> bool:
    return not (t.pending or t.linked or t.manual or t.not_transfer)


def _days(a: MatchTxn, b: MatchTxn) -> int:
    return abs((a.posted_date - b.posted_date).days)


def upgrade_loan_links(
    links: Iterable[OneSidedLoan],
    txns: Iterable[MatchTxn],
    rejected: Collection[frozenset[int]] = frozenset(),
) -> list[tuple[int, int]]:
    """(transfer id, loan row id) for one-sided liability links whose loan-side row has
    appeared: a free row on that liability with the opposite amount within ±5 days, not a
    pair the owner unlinked. Nearest first; each loan row is used once."""
    rows = [t for t in txns if _free(t)]
    cands = sorted(
        (_days(lk.txn, r), lk.txn.posted_date, lk.txn.id, r.id, lk.transfer_id)
        for lk in links
        for r in rows
        if r.account_id == lk.liability_id
        and r.amount_cents == -lk.txn.amount_cents
        and r.amount_cents != 0
        and _days(lk.txn, r) <= CARD_PAYMENT_WINDOW_DAYS
        and frozenset((lk.txn.id, r.id)) not in rejected
    )
    done: set[int] = set()
    used: set[int] = set()
    out: list[tuple[int, int]] = []
    for *_, row_id, transfer_id in cands:
        if transfer_id in done or row_id in used:
            continue
        done.add(transfer_id)
        used.add(row_id)
        out.append((transfer_id, row_id))
    return out


def _pair(a: MatchTxn, b: MatchTxn, method: str, ref: str | None) -> NewLink:
    out_, in_ = (a, b) if a.amount_cents < 0 else (b, a)
    return NewLink(out_.id, in_.id, None, method, ref)


def match_transfers(
    txns: Iterable[MatchTxn],
    accounts: Iterable[AccountInfo],
    rejected: Collection[frozenset[int]] = frozenset(),
    rejected_external: Collection[tuple[int, int]] = frozenset(),
) -> list[NewLink]:
    """`rejected` holds pairs the owner unlinked; they never match again (BUG-0003).
    `rejected_external` holds (txn id, external account id) links the owner unlinked
    (BUG-0015)."""
    acct_by_id = {a.id: a for a in accounts}
    all_txns = list(txns)
    acct_by_last4 = {a.last4: a for a in acct_by_id.values() if a.last4 is not None}
    pool = sorted(
        (
            t
            for t in all_txns
            if _free(t)
            and t.account_id in acct_by_id
            and is_transfer_like(t, acct_by_id[t.account_id].kind)
        ),
        key=lambda t: (t.posted_date, t.id),
    )
    used: set[int] = set()
    links: list[NewLink] = []

    def allowed(a: MatchTxn, b: MatchTxn) -> bool:
        return frozenset((a.id, b.id)) not in rejected

    # 1. Shared transaction#.
    by_ref: dict[str, list[MatchTxn]] = defaultdict(list)
    for t in pool:
        ref = bank_ref(t.description)
        if ref:
            by_ref[ref].append(t)
    for ref, group in by_ref.items():
        for a in group:
            if a.id in used:
                continue
            b = next(
                (
                    b
                    for b in group
                    if b.id not in used
                    and b.id != a.id
                    and b.account_id != a.account_id
                    and b.amount_cents == -a.amount_cents
                    and a.amount_cents != 0
                    and allowed(a, b)
                ),
                None,
            )
            if b is not None:
                used.update((a.id, b.id))
                links.append(_pair(a, b, "txn_id", ref))

    def nearest(
        src: MatchTxn, account_id: int, window: int, extra: Callable[[MatchTxn], bool]
    ) -> MatchTxn | None:
        cands = [
            c
            for c in pool
            if c.id not in used
            and c.account_id == account_id
            and c.amount_cents == -src.amount_cents
            and abs((c.posted_date - src.posted_date).days) <= window
            and allowed(src, c)
            and extra(c)
        ]
        return min(
            cands, key=lambda c: (abs((c.posted_date - src.posted_date).days), c.id), default=None
        )

    # 2. Card payments: LOAN_PMT naming the card, or a card-autopay debit (any card),
    #    <-> a Payment on that card.
    credit_ids = [a.id for a in acct_by_id.values() if a.kind == "credit"]
    for t in pool:
        if t.id in used:
            continue
        if t.bank_type == "LOAN_PMT":
            card = acct_by_last4.get(card_last4(t.description) or "")
            cards = [card.id] if card is not None and card.kind == "credit" else []
        elif acct_by_id[t.account_id].kind != "credit" and is_card_autopay(t.description):
            # Prefer a card the row names; otherwise any card.
            named = acct_by_last4.get(card_last4(t.description) or "")
            cards = [named.id] if named is not None and named.kind == "credit" else credit_ids
        else:
            continue
        found = [
            c
            for cid in cards
            if (c := nearest(t, cid, CARD_PAYMENT_WINDOW_DAYS, lambda c: c.bank_type == "Payment"))
        ]
        if len(found) > 1:
            continue  # several cards fit: guessing could book it to the wrong one; Review
        c = min(
            found, key=lambda c: (abs((c.posted_date - t.posted_date).days), c.id), default=None
        )
        if c is not None:
            used.update((t.id, c.id))
            links.append(_pair(t, c, "amount_date", None))

    # 2b. Amount/date fallback toward a named tracked account (no matching ref).
    for t in pool:
        if t.id in used:
            continue
        other = acct_by_last4.get(counterparty_last4(t.description) or "")
        if other is None or other.kind == "external" or other.id == t.account_id:
            continue
        ref = bank_ref(t.description)
        own_last4 = acct_by_id[t.account_id].last4

        def consistent(c: MatchTxn, ref: str | None = ref, own: str | None = own_last4) -> bool:
            # Refs, when both present, must agree; a counterpart naming an account must
            # name this one.
            c_ref, c_other = bank_ref(c.description), counterparty_last4(c.description)
            return (ref is None or c_ref is None or c_ref == ref) and c_other in (None, own)

        c = nearest(t, other.id, FALLBACK_WINDOW_DAYS, consistent)
        if c is not None:
            used.update((t.id, c.id))
            links.append(_pair(t, c, "amount_date", None))

    # 3. One-sided transfers to/from external accounts.
    for t in pool:
        if t.id in used:
            continue
        other = acct_by_last4.get(counterparty_last4(t.description) or "")
        if other is None or other.kind != "external" or (t.id, other.id) in rejected_external:
            continue
        used.add(t.id)
        from_id, to_id = (t.id, None) if t.amount_cents < 0 else (None, t.id)
        links.append(NewLink(from_id, to_id, other.id, "external", bank_ref(t.description)))

    # 4. Loan payments by the liability's match key; these need not look transfer-like.
    free = sorted(
        (t for t in all_txns if _free(t) and t.account_id in acct_by_id),
        key=lambda t: (t.posted_date, t.id),
    )
    for t in free:
        if t.id in used:
            continue
        targets = loan_targets(t, acct_by_id.values())
        if len(targets) != 1 or (t.id, targets[0]) in rejected_external:
            continue  # none, or the key fits two loans (Review), or the owner unlinked it
        target = targets[0]
        rows = [
            c
            for c in free
            if c.id not in used
            and c.account_id == target
            and c.amount_cents == -t.amount_cents
            and _days(c, t) <= CARD_PAYMENT_WINDOW_DAYS
            and allowed(t, c)
        ]
        c = min(rows, key=lambda c: (_days(c, t), c.id), default=None)
        if c is not None:
            used.update((t.id, c.id))
            links.append(NewLink(t.id, c.id, None, "loan", None))
        else:
            used.add(t.id)
            links.append(NewLink(t.id, None, target, "loan", None))
    return links
