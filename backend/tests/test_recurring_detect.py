"""Recurring detection on synthetic series (spec §7, plan M7 rulings 2–4)."""

import calendar
import random
from datetime import date, timedelta

from ledger.recurring.detect import (
    Occ,
    find_series,
    flags,
    next_date,
    semimonthly_days,
    since_price_change,
)

D = date


def _monthly(
    start: date, n: int, amount: int, first_id: int = 1, day: int | None = None
) -> list[Occ]:
    out = []
    y, m = start.year, start.month
    for i in range(n):
        d = D(y, m, day or start.day)
        out.append(Occ(first_id + i, d, amount))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _cadences(found):  # type: ignore[no-untyped-def]
    return sorted((f.cadence, len(f.members)) for f in found)


def test_monthly_weekly_yearly() -> None:
    assert _cadences(find_series(_monthly(D(2025, 1, 7), 6, -1847))) == [("monthly", 6)]
    weekly = [Occ(i, D(2026, 1, 5) + timedelta(days=7 * i), -500) for i in range(5)]
    assert _cadences(find_series(weekly)) == [("weekly", 5)]
    yearly = [Occ(i, D(2022 + i, 3, 14), -9900) for i in range(3)]
    assert _cadences(find_series(yearly)) == [("yearly", 3)]


def test_fewer_than_three_never_detects() -> None:
    assert find_series(_monthly(D(2025, 1, 7), 2, -1847)) == []


def test_monthly_tolerates_one_skipped_month_and_a_february_cycle() -> None:
    occs = _monthly(D(2025, 1, 26), 6, -9000)
    del occs[3]  # a skipped month
    occs.append(Occ(99, D(2025, 7, 25), -9000))
    occs.append(Occ(100, D(2025, 8, 21), -9000))  # 27 days later
    [f] = find_series(occs)
    assert (f.cadence, len(f.members)) == ("monthly", 7)


def test_duplicate_charge_is_skipped_not_breaking_the_chain() -> None:
    occs = _monthly(D(2025, 1, 2), 6, -530)
    occs.append(Occ(50, D(2025, 3, 3), -541))  # a second charge a day later
    found = find_series(occs)
    assert _cadences(found) == [("monthly", 6)]


def test_two_prices_under_one_key_are_two_series() -> None:
    occs = _monthly(D(2025, 1, 2), 6, -530) + _monthly(D(2025, 1, 24), 5, -1093, first_id=20)
    assert _cadences(find_series(occs)) == [("monthly", 5), ("monthly", 6)]


def test_price_rise_within_tolerance_stays_one_series_and_flags() -> None:
    occs = _monthly(D(2025, 1, 27), 4, -2503) + _monthly(D(2025, 5, 27), 3, -2938, first_id=10)
    [f] = find_series(occs)
    assert len(f.members) == 7
    fl = flags(
        [o.amount_cents for o in sorted(f.members, key=lambda o: o.date)],
        D(2025, 7, 27),
        next_date(D(2025, 7, 27), "monthly", 27),
        "monthly",
        D(2025, 7, 30),
    )
    assert fl.price_change is None  # the latest two charges are equal
    fl = flags([-2503, -2503, -2938], D(2025, 7, 27), D(2025, 8, 27), "monthly", D(2025, 7, 30))
    assert fl.price_change == (-2503, -2938)


def test_irregular_purchases_detect_nothing() -> None:
    rnd = random.Random(7)
    d = D(2025, 1, 1)
    occs = []
    for i in range(80):
        d += timedelta(days=rnd.randint(1, 6))
        occs.append(Occ(i, d, -rnd.randint(500, 9000)))
    assert find_series(occs) == []


def test_fixed_price_bill_amid_other_purchases_is_found() -> None:
    occs = _monthly(D(2025, 1, 10), 8, -6995)
    occs += [
        Occ(100 + i, D(2025, 1, 15) + timedelta(days=45 * i), -1234 - i * 300) for i in range(4)
    ]
    assert _cadences(find_series(occs)) == [("monthly", 8)]


def test_next_date_keeps_the_billing_day_at_month_end() -> None:
    assert next_date(D(2025, 1, 31), "monthly", 31) == D(2025, 2, 28)
    assert next_date(D(2025, 2, 28), "monthly", 31) == D(2025, 3, 31)
    assert next_date(D(2025, 3, 14), "weekly", 14) == D(2025, 3, 21)
    assert next_date(D(2025, 3, 14), "quarterly", 14) == D(2025, 6, 14)
    assert next_date(D(2024, 2, 29), "yearly", 29) == D(2025, 2, 28)


def test_late_and_missed_against_the_horizon() -> None:
    last = D(2025, 6, 10)
    nxt = D(2025, 7, 10)
    assert flags([-500, -500], last, nxt, "monthly", D(2025, 7, 9)).late_days is None
    f = flags([-500, -500], last, nxt, "monthly", D(2025, 7, 15))
    assert (f.late_days, f.missed) == (5, False)
    f = flags([-500, -500], last, nxt, "monthly", D(2025, 7, 27))  # > 1.5 × 30.4 days
    assert f.missed and f.late_days == 17


def test_ended_after_three_periods_is_not_missed() -> None:
    last, nxt = D(2025, 6, 10), D(2025, 7, 10)
    f = flags([-500], last, nxt, "monthly", D(2025, 9, 1))  # 83 days: missed, not ended
    assert (f.missed, f.ended) == (True, False)
    f = flags([-500], last, nxt, "monthly", D(2025, 9, 15))  # 97 days > 3 × 30.44
    assert (f.missed, f.ended, f.late_days) == (False, True, None)


def test_price_change_only_after_a_steady_price() -> None:
    # Variable bills (utilities) change every month; that's not a price change.
    h = D(2025, 7, 30)
    assert (
        flags([-2205, -3592, -2547, -2410], D(2025, 7, 8), D(2025, 8, 8), "monthly", h).price_change
        is None
    )
    assert flags([-999, -999, -1099], D(2025, 7, 8), D(2025, 8, 8), "monthly", h).price_change == (
        -999,
        -1099,
    )
    assert flags([-999, -1099], D(2025, 7, 8), D(2025, 8, 8), "monthly", h).price_change is None


def test_range_starts_at_the_latest_price_change() -> None:
    # BUG-0017: after a rise, the old price leaves the range.
    assert since_price_change([-999, -999, -999, -1099, -1099]) == [-1099, -1099]
    assert since_price_change([-999, -999, -1099]) == [-1099]
    # Two changes: only the newest price counts.
    assert since_price_change([-800, -800, -999, -999, -1099]) == [-1099]
    # Variable bills, or a one-off spike after which the price returned, keep everything.
    bills = [-2205, -3592, -2547, -2410]
    assert since_price_change(bills) == bills
    spike = [-999, -999, -1500, -999]
    assert since_price_change(spike) == spike
    assert since_price_change([]) == []


def _payday(d: date) -> date:
    """Pay lands on the previous Friday when the day is a weekend."""
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_semimonthly_pay_on_two_days(  # FEAT-0009
) -> None:
    pay = []
    for i in range(6):
        y, m = (2026, 3 + i)
        pay += [_payday(D(y, m, 1)), _payday(D(y, m, 15))]
    occs = [Occ(i, d, 250000) for i, d in enumerate(pay, 1)]
    found = find_series(occs, income=True)
    assert _cadences(found) == [("semimonthly", 12)]
    assert semimonthly_days([o.date for o in found[0].members]) == (1, 15)
    assert next_date(D(2026, 8, 14), "semimonthly", 115) == D(2026, 9, 1)  # 14th = a slipped 15th
    assert next_date(D(2026, 8, 15), "semimonthly", 115) == D(2026, 9, 1)
    assert next_date(D(2026, 2, 15), "semimonthly", 1531) == D(2026, 2, 28)  # 15th and 31st


def test_biweekly_pay_stays_biweekly() -> None:
    occs = [Occ(i, D(2026, 1, 2) + timedelta(days=14 * i), 210000) for i in range(10)]
    assert _cadences(find_series(occs, income=True)) == [("biweekly", 10)]


def test_charges_never_get_the_semimonthly_cadence() -> None:
    # Charge detection is unchanged: twice-a-month charges are not a series.
    pay = [_payday(D(2026, m, d)) for m in range(3, 9) for d in (1, 15)]
    occs = [Occ(i, d, -4000) for i, d in enumerate(pay, 1)]
    assert all(f.cadence != "semimonthly" for f in find_series(occs))


def test_semimonthly_next_date_after_an_early_payday() -> None:
    # Review: pay slipped to Friday the 14th must not predict the 15th two days later.
    assert next_date(D(2026, 8, 14), "semimonthly", 1531) == D(2026, 8, 31)
    assert next_date(D(2026, 2, 27), "semimonthly", 1530) == D(2026, 3, 15)  # slipped 28 Feb
    assert next_date(D(2026, 8, 31), "semimonthly", 1531) == D(2026, 9, 15)
    assert next_date(D(2026, 1, 30), "semimonthly", 115) == D(2026, 2, 15)  # slipped 1 Feb


def test_semimonthly_days_late_in_the_month() -> None:
    # Review: days 26-28 were counted back from the month end and scattered.
    dates = [_payday(D(2026, m, d)) for m in range(3, 9) for d in (11, 26)]
    assert semimonthly_days(dates) == (11, 26)
    occs = [Occ(i, d, 180000) for i, d in enumerate(dates, 1)]
    assert _cadences(find_series(occs, income=True)) == [("semimonthly", 12)]
    eom = []
    for m in range(3, 9):
        last = calendar.monthrange(2026, m)[1]
        eom += [_payday(D(2026, m, 15)), _payday(D(2026, m, last))]
    assert semimonthly_days(eom) == (15, 31)
