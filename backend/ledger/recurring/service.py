"""Recurring series: detection over the database and the read model (spec §7, plan M7).

Detection reads posted, non-transfer rows with amount < 0, grouped by payee when the row
has one, else by normalized merchant key (ruling 1). A loan payment from checking is a
transfer but stays in: it is still a regular cash outflow (FEAT-0018, ADR 0007).
Re-detection matches each found series to a stored one, first by shared members, then by
key + cadence + amount, and keeps its state, so dismissed series are never re-suggested
(ruling 6).
"""

import logging
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from sqlalchemy import delete, event, func, inspect, not_, or_, select
from sqlalchemy.orm import Session

from ledger.analytics.service import (
    liability_ids_select,
    loan_payment_ids_select,
    transfer_ids_select,
)
from ledger.locks import WRITE_LOCK
from ledger.models import Account, Payee, RecurringMember, RecurringSeries, Transaction
from ledger.recurring.detect import (
    CADENCES,
    TOLERANCE,
    Flags,
    Found,
    Occ,
    find_series,
    flags,
    next_date,
    semimonthly_days,
    since_price_change,
)

log = logging.getLogger("ledger.recurring")
STATES = ("detected", "confirmed", "dismissed")
STATES_RANK = {"detected": 0, "dismissed": 1, "confirmed": 2}
Key = tuple[str, int | str]  # ("p", payee_id) or ("k", normalized_key)


class RecurringError(ValueError):
    pass


@dataclass
class DetectResult:
    created: int = 0
    updated: int = 0
    removed: int = 0


def _key(s: RecurringSeries) -> Key | None:
    if s.payee_id is not None:
        return ("p", s.payee_id)
    if s.normalized_key is not None:
        return ("k", s.normalized_key)
    return None


def _anchor(members: list[Occ]) -> int:
    """The billing day: the most common day of month; on a tie the larger day, since
    next_date clamps it to short months (31, 30, 31, 30 -> 31) (BUG-0008)."""
    days = Counter(o.date.day for o in members)
    top = max(days.values())
    return max(d for d, n in days.items() if n == top)


# Labels changed (payees regroup charges): re-detect on the next read (BUG-0008). A
# generation counter, bumped only once the label change commits; cleared only once a
# re-detect has committed, so a failure or a concurrent read never loses it.
_stale_gen = 0
_done_gen = 0


def mark_stale(session: Session) -> None:
    session.info["recurring_stale"] = True


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    global _stale_gen
    if session.info.pop("recurring_stale", False):
        _stale_gen += 1


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop("recurring_stale", None)


def is_stale() -> bool:
    return _stale_gen != _done_gen


def reset_stale() -> None:
    """For tests: forget pending marks from other databases."""
    global _stale_gen, _done_gen
    _stale_gen = _done_gen = 0


def refresh_if_stale(session: Session) -> None:
    global _done_gen
    if not is_stale():
        return
    with WRITE_LOCK:  # the same lock as imports, which also re-detect
        target = _stale_gen
        session.rollback()  # read after the label change and any import
        detect_all(session)
        session.commit()
        _done_gen = max(_done_gen, target)


def detect_all(session: Session) -> DetectResult:
    """Re-detect every series. Flushes; the caller commits."""
    # Label changes earlier in this session are seen here, so they need no second pass.
    session.info.pop("recurring_stale", None)
    t0 = time.perf_counter()
    rows = session.execute(
        select(
            Transaction.id,
            Transaction.posted_date,
            Transaction.amount_cents,
            Transaction.payee_id,
            Transaction.normalized_key,
        ).where(
            Transaction.status == "posted",
            Transaction.amount_cents != 0,
            or_(
                not_(Transaction.id.in_(transfer_ids_select())),
                Transaction.id.in_(loan_payment_ids_select()),  # FEAT-0018
            ),
            Transaction.account_id.not_in(liability_ids_select()),  # FEAT-0018
        )
    )
    # Charges and income are detected apart, so one merchant's charges and refunds never
    # mix into a series (FEAT-0009).
    groups: dict[tuple[bool, Key], list[Occ]] = defaultdict(list)
    for tid, d, amount, payee_id, nkey in rows:
        k: Key = ("p", payee_id) if payee_id is not None else ("k", nkey)
        groups[(amount > 0, k)].append(Occ(tid, d, amount))
    found = [
        (k, f) for (income, k), occs in groups.items() for f in find_series(occs, income=income)
    ]

    # Items the owner added by hand are never matched, changed or removed here.
    existing = list(
        session.scalars(select(RecurringSeries).where(RecurringSeries.source != "manual"))
    )
    owner = dict(
        session.execute(select(RecurringMember.transaction_id, RecurringMember.series_id)).all()
    )
    by_id = {s.id: s for s in existing}
    matched: dict[int, tuple[Key, Found]] = {}
    unmatched: list[tuple[Key, Found]] = []
    for k, f in sorted(found, key=lambda kf: -len(kf[1].members)):
        overlap = Counter(owner[o.id] for o in f.members if o.id in owner)
        sid = next((s for s, _ in overlap.most_common() if s not in matched), None)
        if sid is None:
            med = statistics.median(o.amount_cents for o in f.members)
            sid = next(
                (
                    s.id
                    for s in existing
                    if s.id not in matched
                    and _key(s) == k
                    and s.cadence == f.cadence
                    and abs(med - s.expected_amount_cents)
                    <= TOLERANCE * abs(s.expected_amount_cents)
                ),
                None,
            )
        if sid is None:
            unmatched.append((k, f))
        else:
            matched[sid] = (k, f)

    result = DetectResult()
    for s in existing:
        if s.id not in matched and s.state == "detected":
            session.delete(s)
            result.removed += 1
    session.flush()
    # Members move to the series that found them this time, and a matched series keeps
    # only what was found now (relabelled or re-chained rows leave it).
    all_ids = [o.id for _, f in found for o in f.members]
    if all_ids:
        session.execute(delete(RecurringMember).where(RecurringMember.transaction_id.in_(all_ids)))
    if matched:
        session.execute(delete(RecurringMember).where(RecurringMember.series_id.in_(list(matched))))
    for sid, (k, f) in matched.items():
        _apply(session, by_id[sid], k, f)
        result.updated += 1
    new_owner: dict[int, RecurringSeries] = {}
    for sid, (_, f) in matched.items():
        new_owner.update({o.id: by_id[sid] for o in f.members})
    for k, f in unmatched:
        s = RecurringSeries(state="detected")
        _apply(session, s, k, f)
        new_owner.update({o.id: s for o in f.members})
        result.created += 1
    # A kept (confirmed/dismissed) series whose charges were all taken by another series
    # this run (a merge after relabelling) hands over its state and goes (BUG-0008). One
    # whose charges are simply gone (import deleted) stays, as "ended".
    for s in existing:
        if s.id in matched or s.state == "detected" or not inspect(s).persistent:
            continue
        old = [t for t, sid in owner.items() if sid == s.id]
        takers = Counter(new_owner[t].id for t in old if t in new_owner)
        if old and sum(takers.values()) == len(old):
            taker = next(x for x in new_owner.values() if x.id == takers.most_common(1)[0][0])
            # Confirmed beats dismissed beats detected: a merge never loses a confirmation.
            if STATES_RANK[s.state] > STATES_RANK[taker.state]:
                taker.state = s.state
            session.delete(s)
            result.removed += 1
    session.flush()
    log.info(
        "recurring detected",
        # Field names must not shadow LogRecord attributes ("created" would raise).
        extra={
            "series_created": result.created,
            "series_updated": result.updated,
            "series_removed": result.removed,
            "ms": round((time.perf_counter() - t0) * 1000),
        },
    )
    return result


def _apply(session: Session, s: RecurringSeries, k: Key, f: Found) -> None:
    newest, oldest = f.members[0], f.members[-1]
    s.payee_id = k[1] if k[0] == "p" else None  # type: ignore[assignment]
    s.normalized_key = k[1] if k[0] == "k" else None  # type: ignore[assignment]
    s.cadence = f.cadence
    s.expected_amount_cents = newest.amount_cents
    s.first_date = oldest.date
    s.last_date = newest.date
    if f.cadence == "semimonthly":
        d1, d2 = semimonthly_days([o.date for o in f.members])
        s.anchor_days = f"{d1},{d2}"
        s.next_expected_date = next_date(newest.date, f.cadence, d1 * 100 + d2)
    else:
        s.anchor_days = None
        s.next_expected_date = next_date(newest.date, f.cadence, _anchor(f.members))
    if s.id is None:
        session.add(s)
        session.flush()
    session.add_all(RecurringMember(series_id=s.id, transaction_id=o.id) for o in f.members)


def set_state(session: Session, series_id: int, state: str) -> RecurringSeries:
    if state not in STATES:
        raise RecurringError(f"State must be one of {', '.join(STATES)}")
    s = session.get(RecurringSeries, series_id)
    if s is None:
        raise RecurringError("Unknown series")
    s.state = state
    session.commit()
    return s


@dataclass(frozen=True)
class Effective:
    """A series as the owner sees it: their edits over what detection found (FEAT-0009)."""

    amount: int  # typical
    low: int  # the range, by value (low <= high)
    high: int
    cadence: str
    next_date: date
    anchor_days: str | None
    overridden: bool


def default_anchor_days(next_day: date) -> str:
    """Semi-monthly days for an item without detected ones: the next date's day and the
    day half a month away (5 -> "5,20"; 28 -> "13,28")."""
    d = next_day.day
    return f"{d},{min(d + 15, 31)}" if d <= 15 else f"{d - 15},{d}"


def effective(
    s: RecurringSeries, amounts: list[int], anchor_day: int, horizon: date | None
) -> Effective:
    """`amounts`: the series' charges, oldest first. A detected series' range is the
    min..max of its last 12 since any price change; a manual one without a range is exact.
    `horizon` is the newest data of the series' account: a manual item steps forward past
    it (it has no charges to move it on), and an edited next date gives way once a charge
    on or after it arrived."""
    overridden = any(
        v is not None
        for v in (
            s.amount_override_cents,
            s.amount_min_override_cents,
            s.cadence_override,
            s.next_date_override,
        )
    )
    if s.amount_min_override_cents is not None and s.amount_max_override_cents is not None:
        low, high = sorted((s.amount_min_override_cents, s.amount_max_override_cents))
        amount = (
            s.amount_override_cents
            if s.amount_override_cents is not None
            else int((low + high) / 2)  # midpoint, rounded toward zero
        )
    else:
        amount = (
            s.amount_override_cents
            if s.amount_override_cents is not None
            else s.expected_amount_cents
        )
        recent = since_price_change(amounts)[-12:]
        if s.amount_override_cents is not None or not recent:
            low = high = amount
        else:
            low, high = min(recent), max(recent)
    cadence = s.cadence_override or s.cadence
    nxt = s.next_expected_date
    if s.next_date_override is not None and (
        s.source == "manual" or s.last_date < s.next_date_override
    ):
        nxt = s.next_date_override
    anchor = s.anchor_days
    if cadence == "semimonthly" and (anchor is None or s.cadence_override is not None):
        anchor = anchor or default_anchor_days(nxt)
    if s.source == "manual" and horizon is not None:
        code = _anchor_code(cadence, anchor, anchor_day)
        while nxt <= horizon:
            nxt = next_date(nxt, cadence, code)
    return Effective(amount, low, high, cadence, nxt, anchor, overridden)


def _anchor_code(cadence: str, anchor_days: str | None, anchor_day: int) -> int:
    """next_date's anchor: the billing day, or both days of a semi-monthly cadence."""
    if cadence == "semimonthly" and anchor_days:
        d1, d2 = (int(x) for x in anchor_days.split(","))
        return d1 * 100 + d2
    return anchor_day


@dataclass(frozen=True)
class SeriesView:
    id: int
    name: str
    payee_id: int | None
    normalized_key: str | None
    cadence: str
    state: str
    expected_cents: int  # the latest charge
    typical_cents: int  # median of the charges
    annual_cents: int
    monthly_cents: int
    count: int
    first_date: date
    last_date: date
    next_expected_date: date
    horizon: date | None  # newest posted date of the series' account
    price_change_from: int | None
    price_change_to: int | None
    late_days: int | None
    missed: bool
    ended: bool  # no charge for 3 periods; not late, not on the Dashboard
    account_id: int | None = None  # the account of the latest charge (manual: its own)
    in_scope: bool = True  # counts in the totals of the requested group (FEAT-0016)
    # FEAT-0009: income or charge, the owner's edits, and the amount range.
    kind: str = "charge"  # charge | income
    source: str = "detected"  # detected | manual
    min_cents: int = 0  # the range (equal to expected_cents for an exact amount)
    max_cents: int = 0
    overridden: bool = False
    detected_cents: int = 0  # what detection found, before the owner's edits
    detected_next: date | None = None
    detected_cadence: str = ""
    anchor_days: str | None = None
    anchor_day: int = 1  # the billing day for calendar cadences (FEAT-0009)
    pending_matched: bool = False  # this period's charge is already pending


@dataclass
class RecurringList:
    series: list[SeriesView] = field(default_factory=list)
    confirmed_monthly_cents: int = 0
    confirmed_annual_cents: int = 0  # charges only
    confirmed_income_monthly_cents: int = 0  # FEAT-0009
    late_count: int = 0  # late or missed, not dismissed
    counts: dict[str, int] = field(default_factory=dict)


def list_series(session: Session, scope: frozenset[int] | None = None) -> RecurringList:
    """Every series. With `scope` (an account group's members), only series whose latest charge
    is on a member account count toward the totals and late_count (FEAT-0016)."""
    series = list(session.scalars(select(RecurringSeries)))
    members: dict[int, list[tuple[date, int, int]]] = defaultdict(list)
    for sid, d, amount, acct in session.execute(
        select(
            RecurringMember.series_id,
            Transaction.posted_date,
            Transaction.amount_cents,
            Transaction.account_id,
        )
        .join(Transaction, Transaction.id == RecurringMember.transaction_id)
        .order_by(Transaction.posted_date, Transaction.id)
    ):
        members[sid].append((d, amount, acct))
    horizons = dict(
        session.execute(
            select(Transaction.account_id, func.max(Transaction.posted_date))
            .where(Transaction.status == "posted")
            .group_by(Transaction.account_id)
        ).all()
    )
    payees = dict(session.execute(select(Payee.id, Payee.name)).all())
    # A series with no members left (absorbed by a merge, or its import deleted) is
    # measured against the newest data overall, so it reads as ended, not current.
    newest = max(horizons.values(), default=None)

    out = RecurringList(counts={k: 0 for k in STATES})
    # This period's charge may already be visible as pending: then it isn't late (BUG-0008).
    pending: dict[Key, list[tuple[date, int]]] = defaultdict(list)
    for d, amount, payee_id, nkey in session.execute(
        select(
            Transaction.posted_date,
            Transaction.amount_cents,
            Transaction.payee_id,
            Transaction.normalized_key,
        ).where(
            Transaction.status == "pending",
            Transaction.dismissed_at.is_(None),
            Transaction.pending_unmatched.is_(False),  # a newer import proved it never posted
            Transaction.amount_cents < 0,
        )
    ):
        pending[("p", payee_id) if payee_id is not None else ("k", nkey)].append((d, amount))

    for s in series:
        m = members[s.id]
        amounts = [a for _, a, _ in m]
        acct_id = s.account_id if s.source == "manual" else (m[-1][2] if m else None)
        horizon = horizons.get(acct_id, newest) if acct_id is not None else newest
        # The billing day: from the charges, or the day a manual item was entered with.
        anchor_day = _anchor([Occ(0, d, a) for d, a, _ in m]) if m else s.first_date.day
        e = effective(
            s, amounts, anchor_day, (horizon or date.today()) if s.source == "manual" else horizon
        )
        if s.source == "manual":
            fl = Flags(None, None, False, False)  # nothing to be late against
        else:
            fl = flags(amounts, s.last_date, e.next_date, e.cadence, horizon or s.last_date)
        key = _key(s)
        cad = CADENCES[e.cadence]
        window = cad.hi - cad.lo  # the cadence's own tolerance, in days
        # This period's charge already visible as pending (forecast: don't count it twice).
        pending_matched = key is not None and any(
            abs((d - e.next_date).days) <= window and abs(a - e.amount) <= TOLERANCE * abs(e.amount)
            for d, a in pending.get(key, [])
        )
        if fl.late_days is not None and not fl.missed and pending_matched:
            # This period's charge is visible as pending: not late. Missed and ended
            # stand, since more than one period is overdue there.
            fl = replace(fl, late_days=None)
        annual = e.amount * CADENCES[e.cadence].per_year
        if s.source == "manual":
            name = s.name or "?"
        elif s.payee_id is not None:
            name = payees.get(s.payee_id, "?")
        else:
            name = s.normalized_key or "?"
        v = SeriesView(
            id=s.id,
            name=name,
            payee_id=s.payee_id,
            normalized_key=s.normalized_key,
            cadence=e.cadence,
            state=s.state,
            expected_cents=e.amount,
            typical_cents=int(statistics.median(amounts)) if amounts else s.expected_amount_cents,
            annual_cents=annual,
            monthly_cents=round(annual / 12),
            count=len(m),
            first_date=s.first_date,
            last_date=s.last_date,
            next_expected_date=e.next_date,
            horizon=horizon,
            price_change_from=fl.price_change[0] if fl.price_change else None,
            price_change_to=fl.price_change[1] if fl.price_change else None,
            late_days=fl.late_days,
            missed=fl.missed,
            ended=fl.ended,
            account_id=acct_id,
            in_scope=scope is None or (acct_id is not None and acct_id in scope),
            kind="income" if e.amount > 0 else "charge",
            source=s.source,
            min_cents=e.low,
            max_cents=e.high,
            overridden=e.overridden,
            detected_cents=s.expected_amount_cents,
            detected_next=s.next_expected_date,
            detected_cadence=s.cadence,
            anchor_days=e.anchor_days,
            anchor_day=anchor_day,
            pending_matched=pending_matched,
        )
        out.series.append(v)
        out.counts[s.state] += 1
        if not v.in_scope:
            continue
        if s.state == "confirmed" and not v.ended:  # an ended subscription costs nothing
            if v.kind == "income":
                out.confirmed_income_monthly_cents += v.monthly_cents
            else:
                out.confirmed_annual_cents += annual
                out.confirmed_monthly_cents += v.monthly_cents
        if s.state != "dismissed" and (v.late_days is not None or v.missed):
            out.late_count += 1
    # Detected first, then confirmed, then dismissed; ended ones last within each;
    # soonest next charge first.
    out.series.sort(key=lambda v: (STATES.index(v.state), v.ended, v.next_expected_date, v.name))
    return out


# ------------------------------------------------------------- edits and manual items


class RecurringNotFound(RecurringError):
    pass


def _check_amounts(amount: int | None, low: int | None, high: int | None) -> None:
    if (low is None) != (high is None):
        raise RecurringError("A range needs both a minimum and a maximum")
    if amount == 0 or low == 0 or high == 0:
        raise RecurringError("An amount can't be zero")
    signs = {v > 0 for v in (amount, low, high) if v is not None}
    if len(signs) > 1:
        raise RecurringError("A range and its amount must all be income or all be charges")
    if amount is not None and low is not None and high is not None:
        lo, hi = sorted((low, high))
        if not lo <= amount <= hi:
            raise RecurringError("The typical amount must sit inside the range")


def _check_cadence(cadence: str | None) -> None:
    if cadence is not None and cadence not in CADENCES:
        raise RecurringError(f"Cadence must be one of {', '.join(CADENCES)}")


def edit(session: Session, series_id: int, fields: dict[str, object]) -> RecurringSeries:
    """Owner overrides; a key given as None clears that override. Keys: amount_cents,
    min_cents, max_cents, cadence, next_date."""
    s = session.get(RecurringSeries, series_id)
    if s is None:
        raise RecurringNotFound("Unknown series")
    cols = {
        "amount_cents": "amount_override_cents",
        "min_cents": "amount_min_override_cents",
        "max_cents": "amount_max_override_cents",
        "cadence": "cadence_override",
        "next_date": "next_date_override",
    }
    new: dict[str, Any] = {col: getattr(s, col) for col in cols.values()}
    for key, col in cols.items():
        if key in fields:
            new[col] = fields[key]
    _check_amounts(
        new["amount_override_cents"],
        new["amount_min_override_cents"],
        new["amount_max_override_cents"],
    )
    _check_cadence(new["cadence_override"])
    for col, value in new.items():
        setattr(s, col, value)
    session.commit()
    return s


def reset(session: Session, series_id: int) -> RecurringSeries:
    s = session.get(RecurringSeries, series_id)
    if s is None:
        raise RecurringNotFound("Unknown series")
    s.amount_override_cents = s.amount_min_override_cents = s.amount_max_override_cents = None
    s.cadence_override = None
    s.next_date_override = None
    session.commit()
    return s


def add_manual(
    session: Session,
    name: str,
    account_id: int,
    cadence: str,
    next_date_: date,
    amount_cents: int | None = None,
    min_cents: int | None = None,
    max_cents: int | None = None,
) -> RecurringSeries:
    """An item the owner adds by hand: confirmed, and never touched by detection."""
    if amount_cents is None and min_cents is None:
        raise RecurringError("Give an amount or a range")
    _check_amounts(amount_cents, min_cents, max_cents)
    _check_cadence(cadence)
    if session.get(Account, account_id) is None:
        raise RecurringNotFound("Unknown account")
    typical = amount_cents
    if typical is None:
        assert min_cents is not None and max_cents is not None
        typical = int((min_cents + max_cents) / 2)
    s = RecurringSeries(
        source="manual",
        name=name,
        account_id=account_id,
        cadence=cadence,
        anchor_days=default_anchor_days(next_date_) if cadence == "semimonthly" else None,
        expected_amount_cents=typical,
        amount_min_override_cents=min_cents,
        amount_max_override_cents=max_cents,
        first_date=next_date_,
        last_date=next_date_,
        next_expected_date=next_date_,
        state="confirmed",
    )
    session.add(s)
    session.commit()
    return s


def delete_manual(session: Session, series_id: int) -> None:
    s = session.get(RecurringSeries, series_id)
    if s is None:
        raise RecurringNotFound("Unknown series")
    if s.source != "manual":
        raise RecurringError("Only items added by hand can be deleted; dismiss a detected one")
    session.delete(s)
    session.commit()
