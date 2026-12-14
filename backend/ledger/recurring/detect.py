"""Pure recurring-series detection (spec §7, plan M7 rulings 2–5). No database access.

A series is a chain of charges walked backwards from the latest one: each earlier charge
is one cadence period before (monthly may skip one period) and within ±tolerance of the
later neighbour's amount. A chain needs ≥ 3 charges and must dominate its merchant's rows
over its span (the regularity check), which rejects chance chains in dense purchase
histories such as groceries.
"""

import calendar
import statistics
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Cadence:
    name: str
    days: float  # centre, also used for "missed"
    lo: int
    hi: int
    per_year: int
    months: int  # calendar step for next_date (0 = use days)


CADENCES: dict[str, Cadence] = {
    c.name: c
    for c in (
        Cadence("weekly", 7, 6, 8, 52, 0),
        Cadence("biweekly", 14, 13, 15, 26, 0),
        # Pay on two fixed days a month (e.g. the 1st and 15th), income only (FEAT-0009).
        Cadence("semimonthly", 15.22, 11, 20, 24, 0),  # weekend slips widen the gaps
        Cadence("monthly", 30.44, 27, 34, 12, 1),
        Cadence("quarterly", 91.31, 85, 97, 4, 3),
        Cadence("yearly", 365.25, 360, 370, 1, 12),
    )
}
TOLERANCE = 0.15
MIN_MEMBERS = 3
FIXED_SPREAD = 0.05  # amounts within 5% of the median count as a fixed price
SHARE_FIXED = 0.5
SHARE_VARIABLE = 0.8
PRICE_CHANGE_PCT = 0.01
PRICE_CHANGE_MIN_CENTS = 50
MISSED_FACTOR = 1.5
ENDED_FACTOR = 3  # no charge for 3 periods: the series has ended


@dataclass(frozen=True)
class Occ:
    id: int
    date: date
    amount_cents: int


@dataclass(frozen=True)
class Found:
    cadence: str
    members: list[Occ]  # newest first


def _skips(cadence: str) -> tuple[int, ...]:
    return (1, 2) if cadence == "monthly" else (1,)


def _chain(pool: list[Occ], keys: list[int], start: Occ, cad: Cadence) -> list[Occ]:
    """`pool` is newest first and `keys` its negated date ordinals (ascending), so the
    candidates one period back are found by binary search, not a scan."""
    out = [start]
    used = {start.id}
    cur = start
    kmax = max(_skips(cad.name))
    while True:
        best: tuple[float, Occ] | None = None
        c = cur.date.toordinal()
        lo = bisect_left(keys, -(c - cad.lo))
        hi = bisect_right(keys, -(c - cad.hi * kmax))
        for o in pool[lo:hi]:
            if o.id in used or o.date >= cur.date:
                continue
            gap = (cur.date - o.date).days
            fit = [k for k in _skips(cad.name) if cad.lo * k <= gap <= cad.hi * k]
            if not fit:
                continue
            if abs(o.amount_cents - cur.amount_cents) > TOLERANCE * abs(cur.amount_cents):
                continue
            k = fit[0]
            score = abs(gap - cad.days * k) + (1000 if k > 1 else 0)
            if best is None or score < best[0]:
                best = (score, o)
        if best is None:
            return out
        cur = best[1]
        out.append(cur)
        used.add(cur.id)


def _regular(chain: list[Occ], group_keys: list[int]) -> bool:
    lo, hi = chain[-1].date.toordinal(), chain[0].date.toordinal()
    span = bisect_right(group_keys, -lo) - bisect_left(group_keys, -hi)
    amounts = [o.amount_cents for o in chain]
    med = abs(statistics.median(amounts))
    fixed = max(amounts) - min(amounts) <= FIXED_SPREAD * med
    return len(chain) / span >= (SHARE_FIXED if fixed else SHARE_VARIABLE)


def _norm_day(d: date, from_end: bool) -> int:
    """Day of month; with `from_end`, the last days count back from the month's end (31 Jan
    -> 0, 30 Jan -> -1), so pay on the 1st or the last day that slips to the previous
    Friday stays near its day."""
    last = calendar.monthrange(d.year, d.month)[1]
    return d.day - last if from_end and d.day > 25 else d.day


def _split(vals: list[int]) -> tuple[list[int], list[int]] | None:
    vals = sorted(vals)
    if len(set(vals)) < 2:
        return None
    _, cut = max((vals[i + 1] - vals[i], i) for i in range(len(vals) - 1))
    return vals[: cut + 1], vals[cut + 1 :]


def _day_clusters(dates: list[date]) -> tuple[list[int], list[int]] | None:
    """Two clusters of days of month, read both ways (plain, and the last days counted from
    the month's end); the reading with the tighter clusters wins, the month-end one on a
    tie (pay on the 26th stays the 26th; pay on the last day stays "last")."""
    best: tuple[int, tuple[list[int], list[int]]] | None = None
    for from_end in (True, False):
        c = _split([_norm_day(d, from_end) for d in dates])
        if c is None:
            continue
        spread = max(max(x) - min(x) for x in c)
        if best is None or spread < best[0]:
            best = (spread, c)
    return best[1] if best else None


def semimonthly_days(dates: list[date]) -> tuple[int, int]:
    """The two typical days of month of semi-monthly pay; 31 means the month's last day."""
    clusters = _day_clusters(dates)
    assert clusters is not None
    days = []
    for c in clusters:
        m = int(statistics.median(c))
        days.append(m if m >= 1 else 31 + m)
    lo, hi = sorted(days)
    return lo, hi


def _two_days(chain: list[Occ]) -> bool:
    """Semi-monthly needs two tight clusters of days of month (spread <= 4 days each)."""
    clusters = _day_clusters([o.date for o in chain])
    return clusters is not None and all(max(c) - min(c) <= 4 for c in clusters)


def find_series(occs: list[Occ], income: bool = False) -> list[Found]:
    """All series in one merchant group (plan ruling 2). The semi-monthly cadence is
    tried for income only, so charge detection is unchanged (FEAT-0009)."""
    group = sorted(occs, key=lambda o: (o.date, o.id), reverse=True)
    group_keys = [-o.date.toordinal() for o in group]
    left = list(group)
    keys = list(group_keys)
    found: list[Found] = []
    while left:
        start = left[0]
        best: Found | None = None
        for cad in CADENCES.values():
            if cad.name == "semimonthly" and not income:
                continue
            chain = _chain(left, keys, start, cad)
            if len(chain) < MIN_MEMBERS or not _regular(chain, group_keys):
                continue
            if cad.name == "semimonthly" and not _two_days(chain):
                continue
            if best is None or len(chain) > len(best.members):
                best = Found(cad.name, chain)
        if best is None:
            left, keys = left[1:], keys[1:]
            continue
        found.append(best)
        ids = {o.id for o in best.members}
        left = [o for o in left if o.id not in ids]
        keys = [-o.date.toordinal() for o in left]
    return found


def next_date(last: date, cadence: str, anchor_day: int) -> date:
    """The next expected charge. Calendar cadences keep the billing day (`anchor_day`),
    clamped to the month's length, so the 31st doesn't drift to the 28th."""
    cad = CADENCES[cadence]
    if cadence == "semimonthly":
        # `anchor_day` encodes both days: 115 = the 1st and 15th, 1531 = 15th and last.
        # The next payday is the anchor date nearest half a month on, so pay that slipped
        # early for a weekend (Friday the 14th) doesn't predict the 15th (review).
        d1, d2 = divmod(anchor_day, 100)
        target = last.toordinal() + cad.days
        cands = []
        for i in range(-1, 3):
            y, m = divmod(last.year * 12 + last.month - 1 + i, 12)
            n = calendar.monthrange(y, m + 1)[1]
            cands += [date(y, m + 1, min(d, n)) for d in (d1, d2)]
        return min((c for c in cands if c > last), key=lambda c: abs(c.toordinal() - target))
    if not cad.months:
        return last + timedelta(days=int(cad.days))
    i = last.year * 12 + last.month - 1 + cad.months
    y, m = divmod(i, 12)
    return date(y, m + 1, min(anchor_day, calendar.monthrange(y, m + 1)[1]))


def _differs(a: int, b: int) -> bool:
    return abs(a - b) > PRICE_CHANGE_PCT * abs(a) and abs(a - b) >= PRICE_CHANGE_MIN_CENTS


def since_price_change(amounts: list[int]) -> list[int]:
    """`amounts` oldest first: the charges since the latest price change, or all of them.
    A change is a steady price (two charges agreeing) followed by a different one that
    has held since; variable bills never qualify, so their full history is kept (BUG-0017)."""
    for i in range(len(amounts) - 1, 1, -1):
        if (
            not _differs(amounts[i - 2], amounts[i - 1])
            and _differs(amounts[i - 1], amounts[i])
            and not any(_differs(amounts[i], a) for a in amounts[i + 1 :])
        ):
            return amounts[i:]
    return amounts


@dataclass(frozen=True)
class Flags:
    price_change: tuple[int, int] | None  # (previous, latest) amount
    late_days: int | None
    missed: bool
    ended: bool


def flags(amounts: list[int], last: date, nxt: date, cadence: str, horizon: date) -> Flags:
    """`amounts` oldest first. A price change needs a steady price first (the two charges
    before the latest agree within 1%). Late and missed are measured against `horizon`, the
    newest posted date of the series' account (plan ruling 5)."""
    change = None
    if len(amounts) >= 3:
        before, prev, cur = amounts[-3], amounts[-2], amounts[-1]
        # Only a steady price can change; variable bills differ every time.
        if not _differs(before, prev) and _differs(prev, cur):
            change = (prev, cur)
    since = (horizon - last).days
    days = CADENCES[cadence].days
    if since > ENDED_FACTOR * days:
        return Flags(change, None, False, True)
    late = (horizon - nxt).days
    return Flags(change, late if late > 0 else None, since > MISSED_FACTOR * days, False)
