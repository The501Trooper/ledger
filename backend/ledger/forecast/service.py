"""Cash-flow forecast (FEAT-0009, spec 2026-10-11-cash-flow-forecast-design.md).

Read-only, apart from removing expired planned items. From today's balance of a scope's
cash accounts, it lists the dated items expected over the next 30/60/90 days. The
frontend draws the line, so items can be switched on and off without a round trip.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ledger.analytics.balances import balances
from ledger.analytics.service import Filters, _counted, crossing_ids, moved_rows
from ledger.models import (
    Account,
    AccountGroup,
    ForecastItem,
    RecurringMember,
    RecurringSeries,
    Transaction,
)
from ledger.recurring import service as recurring
from ledger.recurring.detect import CADENCES, Occ, find_series, next_date, semimonthly_days

CASH_KINDS = ("checking", "savings", "credit")
HORIZONS = (30, 60, 90)
BAND_DAYS = 90  # everyday spending: the average of the last 90 days
PLANNED_GRACE_DAYS = 7  # a planned item this long past its date is removed
MOVED_LOOKBACK_DAYS = 365


@dataclass(frozen=True)
class ForecastEntry:
    key: str  # stable across reads, for switching items on and off
    date: date
    amount_cents: int  # typical
    min_cents: int  # the range, by value (equal to amount for an exact item)
    max_cents: int
    source: str  # recurring | income | moved | planned | pending
    label: str
    series_id: int | None = None
    item_id: int | None = None
    late: bool = False


@dataclass
class Forecast:
    start_date: date
    start_balance_cents: int
    days: int
    daily_spend_cents: int  # the everyday band, <= 0
    band_days: int  # the days it averages: 90, or fewer when the data is younger
    warning_cents: int
    entries: list[ForecastEntry] = field(default_factory=list)


def _anchor(cadence: str, first: date, anchor_days: str | None, anchor_day: int | None) -> int:
    if cadence == "semimonthly":
        days = anchor_days or f"{first.day},{min(first.day + 15, 31)}"
        d1, d2 = (int(x) for x in days.split(","))
        return d1 * 100 + d2
    return anchor_day or first.day


def schedule(
    nxt: date,
    cadence: str,
    anchor_days: str | None,
    tomorrow: date,
    until: date,
    anchor_day: int | None = None,
) -> list[tuple[date, bool]]:
    """Dates from `nxt` through `until` by cadence, keeping the billing day (`anchor_day`,
    so the 31st doesn't drift to the 28th). Occurrences already due collapse into one on
    `tomorrow`, flagged late; the schedule then continues from its own next step."""
    anchor = _anchor(cadence, nxt, anchor_days, anchor_day)
    out: list[tuple[date, bool]] = []
    d = nxt
    if d < tomorrow:
        out.append((tomorrow, True))
        while d < tomorrow:
            d = next_date(d, cadence, anchor)
    while d <= until:
        out.append((d, False))
        d = next_date(d, cadence, anchor)
    return out


def _cash_accounts(
    session: Session, members: frozenset[int] | None, account_id: int | None
) -> list[Account]:
    q = select(Account).where(Account.kind.in_(CASH_KINDS))
    if members is not None:
        q = q.where(Account.id.in_(sorted(members)))
    if account_id is not None:
        q = q.where(Account.id == account_id)
    return list(session.scalars(q))


def _recurring(
    session: Session,
    members: frozenset[int] | None,
    account_id: int | None,
    tomorrow: date,
    until: date,
    flow: frozenset[int] | None,
) -> list[ForecastEntry]:
    # Under a group (or one account), a series of crossing transfers (a loan payment to a
    # loan outside it, FEAT-0018) is already projected as money moved out: don't schedule
    # it twice.
    moved: set[int] = set()
    if flow is not None:
        moved = set(
            session.scalars(
                select(RecurringMember.series_id).where(
                    RecurringMember.transaction_id.in_(crossing_ids(Filters(members=flow)))
                )
            )
        )
    out = []
    for v in recurring.list_series(session, members).series:
        if v.state != "confirmed" or v.ended or not v.in_scope or v.id in moved:
            continue
        if account_id is not None and v.account_id != account_id:
            continue
        source = "income" if v.kind == "income" else "recurring"
        dates = schedule(
            v.next_expected_date, v.cadence, v.anchor_days, tomorrow, until, v.anchor_day
        )
        if v.pending_matched and dates:
            dates = dates[1:]  # this period's charge is already counted as pending
        for d, late in dates:
            out.append(
                ForecastEntry(
                    key=f"s:{v.id}:{d.isoformat()}",
                    date=d,
                    amount_cents=v.expected_cents,
                    min_cents=v.min_cents,
                    max_cents=v.max_cents,
                    source=source,
                    label=v.name,
                    series_id=v.id,
                    late=late,
                )
            )
    return out


def _moved(
    session: Session, members: frozenset[int], name: str, today: date, tomorrow: date, until: date
) -> list[ForecastEntry]:
    """Scheduled money in or out of the group (or of one account, as a group of one):
    chain detection over its crossing transfers, per counterpart account and direction.
    Nothing is stored."""
    rows = moved_rows(
        session, Filters(today - timedelta(days=MOVED_LOOKBACK_DAYS), today, None, members, name)
    )
    groups: dict[tuple[int, bool], list[Occ]] = defaultdict(list)
    names: dict[int, str] = {}
    for r in rows:
        groups[(r.counterpart_id, r.amount_cents > 0)].append(
            Occ(r.id, r.posted_date, r.amount_cents)
        )
        names[r.counterpart_id] = r.counterpart_name
    out = []
    for (other, incoming), occs in groups.items():
        for f in find_series(occs, income=incoming):
            last = f.members[0].date
            cad = CADENCES[f.cadence]
            if (today - last).days > 1.5 * cad.days:
                continue  # it stopped
            amount = f.members[0].amount_cents
            amounts = [o.amount_cents for o in f.members[:12]]
            low, high = min(amounts), max(amounts)
            days = None
            if f.cadence == "semimonthly":
                d1, d2 = semimonthly_days([o.date for o in f.members])
                days = f"{d1},{d2}"
            nxt = next_date(last, f.cadence, _anchor(f.cadence, last, days, None))
            arrow = "←" if incoming else "→"
            for d, late in schedule(nxt, f.cadence, days, tomorrow, until):
                out.append(
                    ForecastEntry(
                        key=f"m:{other}:{int(incoming)}:{f.cadence}:{d.isoformat()}",
                        date=d,
                        amount_cents=amount,
                        min_cents=low,
                        max_cents=high,
                        source="moved",
                        label=f"{arrow} {names[other]}",
                        late=late,
                    )
                )
    return out


def _planned(
    session: Session, group_id: int | None, today: date, tomorrow: date, until: date
) -> list[ForecastEntry]:
    scope = (
        ForecastItem.group_id.is_(None) if group_id is None else ForecastItem.group_id == group_id
    )
    items = session.scalars(
        select(ForecastItem).where(scope, ForecastItem.date >= tomorrow, ForecastItem.date <= until)
    )
    return [
        ForecastEntry(
            key=f"p:{i.id}",
            date=i.date,
            amount_cents=i.amount_cents,
            min_cents=i.amount_cents,
            max_cents=i.amount_cents,
            source="planned",
            label=i.note or "Planned",
            item_id=i.id,
        )
        for i in items
    ]


def expire_planned(session: Session, today: date) -> None:
    session.execute(
        delete(ForecastItem).where(ForecastItem.date < today - timedelta(days=PLANNED_GRACE_DAYS))
    )


def _daily_spend(
    session: Session,
    members: frozenset[int] | None,
    account_id: int | None,
    name: str,
    today: date,
    days: int,
) -> int:
    """Everyday spending: counted spending of the last `days` days that is neither a
    confirmed recurring charge nor money moved out of the group, per day (<= 0)."""
    confirmed = set(
        session.scalars(
            select(RecurringMember.transaction_id)
            .join(RecurringSeries, RecurringSeries.id == RecurringMember.series_id)
            .where(RecurringSeries.state == "confirmed")
        )
    )
    f = Filters(today - timedelta(days=days - 1), today, account_id, members, name)
    total = sum(
        r.amount_cents
        for r in _counted(session, f)
        if r.kind == "spending" and r.moved_account_id is None and r.id not in confirmed
    )
    return int(total / days)  # toward zero


def _band_days(session: Session, ids: frozenset[int], today: date) -> int:
    """90, or the days since the scope's oldest posted row when that is more recent, so
    young data isn't averaged over days it doesn't cover (BUG-0017)."""
    if not ids:
        return BAND_DAYS
    first = session.scalar(
        select(func.min(Transaction.posted_date)).where(
            Transaction.account_id.in_(sorted(ids)), Transaction.status == "posted"
        )
    )
    if first is None:
        return BAND_DAYS
    return max(1, min(BAND_DAYS, (today - first).days + 1))


def forecast(
    session: Session,
    members: frozenset[int] | None,
    account_id: int | None,
    group_id: int | None,
    days: int,
    today: date,
) -> Forecast:
    tomorrow, until = today + timedelta(days=1), today + timedelta(days=days)
    cash = _cash_accounts(session, members, account_id)
    ids = frozenset(a.id for a in cash)
    names = {a.id: a.name for a in cash}
    start = 0
    entries: list[ForecastEntry] = []
    if ids:
        b = balances(session, None, today, None, ids)
        for a in b.accounts:
            start += a.end_cents
            if a.pending_cents:
                entries.append(
                    ForecastEntry(
                        key=f"pending:{a.account_id}",
                        date=tomorrow,
                        amount_cents=a.pending_cents,
                        min_cents=a.pending_cents,
                        max_cents=a.pending_cents,
                        source="pending",
                        label=f"Pending · {names.get(a.account_id, '?')}",
                    )
                )
    group_name = ""
    warning = 0
    if group_id is not None:
        g = session.get(AccountGroup, group_id)
        if g is not None:
            group_name, warning = g.name, g.forecast_warning_cents
    # Money moved in and out: of the group, or of a single account (e.g. checking to its
    # own savings), treated as a group of one.
    flow = members if account_id is None else frozenset({account_id})
    entries += _recurring(session, members, account_id, tomorrow, until, flow)
    if flow is not None:
        name = group_name
        if account_id is not None:
            acct = session.get(Account, account_id)
            name = acct.name if acct is not None else ""
        entries += _moved(session, flow, name, today, tomorrow, until)
    if account_id is None:  # planned items belong to a group or to All accounts
        entries += _planned(session, group_id, today, tomorrow, until)
    entries.sort(key=lambda e: (e.date, e.key))
    band = _band_days(session, ids, today)
    return Forecast(
        start_date=today,
        start_balance_cents=start,
        days=days,
        daily_spend_cents=_daily_spend(session, members, account_id, group_name, today, band),
        band_days=band,
        warning_cents=warning,
        entries=entries,
    )


__all__ = ["Forecast", "ForecastEntry", "HORIZONS", "expire_planned", "forecast", "schedule"]
