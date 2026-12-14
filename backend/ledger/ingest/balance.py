"""Check that Chase's running balance is continuous day to day.

Same-day order is unknown, so we compare end-of-day balances: the previous day's
end-of-day balance plus today's amounts must equal one of today's balances (the last
row of the day). If not, a gap is reported and the check resyncs on the newest row.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class BalanceRow:
    posted_date: date
    amount_cents: int
    balance_cents: int
    row_index: int  # 0 = newest in its file
    import_id: int = 0


@dataclass(frozen=True)
class BalanceGap:
    posted_date: date
    expected_cents: int
    actual_cents: int

    def message(self) -> str:
        return (
            f"Balance gap on {self.posted_date.isoformat()}: expected "
            f"{fmt_usd(self.expected_cents)}, bank shows {fmt_usd(self.actual_cents)}. "
            "An export period may be missing."
        )


def fmt_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def _day_end(day_rows: list[BalanceRow]) -> int:
    """The day's closing balance when no previous day can confirm it: the balance no other
    same-day row starts from (each row starts at balance − amount). row_index is only
    comparable within one file, so the fallback is the latest import's newest row."""
    starts = {r.balance_cents - r.amount_cents for r in day_rows}
    ends = {r.balance_cents for r in day_rows if r.balance_cents not in starts}
    if len(ends) == 1:
        return ends.pop()
    return min(day_rows, key=lambda r: (-r.import_id, r.row_index)).balance_cents


def check_balance_continuity(rows: Iterable[BalanceRow]) -> list[BalanceGap]:
    days: dict[date, list[BalanceRow]] = defaultdict(list)
    for r in rows:
        days[r.posted_date].append(r)
    gaps: list[BalanceGap] = []
    prev: int | None = None
    for day in sorted(days):
        day_rows = days[day]
        newest = _day_end(day_rows)
        if prev is None:
            prev = newest
            continue
        expected = prev + sum(r.amount_cents for r in day_rows)
        if expected in {r.balance_cents for r in day_rows}:
            prev = expected
        else:
            gaps.append(BalanceGap(day, expected, newest))
            prev = newest
    return gaps
