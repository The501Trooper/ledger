from datetime import date

from ledger.ingest.balance import BalanceRow, check_balance_continuity
from ledger.ingest.coverage import DateRange, gaps_between, merge_ranges


def b(day: int, amount: int, balance: int, idx: int) -> BalanceRow:
    return BalanceRow(
        posted_date=date(2026, 3, day), amount_cents=amount, balance_cents=balance, row_index=idx
    )


# Mirrors fixture Chase0001 (posted rows only), file order newest first.
CONSISTENT = [
    b(4, -1250, 96000, 1),
    b(4, -1250, 97250, 2),
    b(3, 50000, 98500, 3),
    b(2, -1500, 48500, 4),
    b(1, -10000, 50000, 5),
]


def test_consistent_history_has_no_gaps() -> None:
    assert check_balance_continuity(CONSISTENT) == []


def test_missing_rows_produce_a_gap() -> None:
    rows = [r for r in CONSISTENT if r.posted_date.day != 2]  # drop the 03/02 transfer
    gaps = check_balance_continuity(rows)
    assert len(gaps) == 1
    assert gaps[0].posted_date == date(2026, 3, 3)
    assert gaps[0].expected_cents == 100000
    assert gaps[0].actual_cents == 98500
    assert "2026-03-03" in gaps[0].message()
    assert "$1,000.00" in gaps[0].message()


def test_continuity_recovers_after_gap() -> None:
    rows = [r for r in CONSISTENT if r.posted_date.day != 2]
    assert len(check_balance_continuity(rows)) == 1  # 03/04 checks against 03/03 actual


def test_empty_input() -> None:
    assert check_balance_continuity([]) == []


def d(m: int, day: int) -> date:
    return date(2026, m, day)


def test_merge_ranges_overlap_and_adjacent() -> None:
    merged = merge_ranges(
        [
            DateRange(d(3, 1), d(3, 31)),
            DateRange(d(2, 1), d(3, 5)),
            DateRange(d(4, 1), d(4, 30)),
            DateRange(d(6, 1), d(6, 30)),
        ]
    )
    assert merged == [DateRange(d(2, 1), d(4, 30)), DateRange(d(6, 1), d(6, 30))]


def test_gaps_between() -> None:
    merged = [DateRange(d(2, 1), d(4, 30)), DateRange(d(6, 1), d(6, 30))]
    assert gaps_between(merged) == [DateRange(d(5, 1), d(5, 31))]
    assert gaps_between([]) == []
