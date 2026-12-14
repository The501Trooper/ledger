from datetime import date, timedelta
from itertools import count

from ledger.importers.base import RawTxn
from ledger.ingest.planner import ExistingTxn, dedupe_key, plan_import
from ledger.normalize import normalize_description

_ids = count(1)
D = date(2026, 3, 1)


def raw(day: int, desc: str, cents: int, pending: bool = False, idx: int = 0) -> RawTxn:
    return RawTxn(
        row_index=idx,
        posted_date=D + timedelta(days=day),
        description=desc,
        amount_cents=cents,
        pending=pending,
        balance_cents=None if pending else 100,
    )


def stored(r: RawTxn, pending: bool | None = None) -> ExistingTxn:
    return ExistingTxn(
        id=next(_ids),
        posted_date=r.posted_date,
        amount_cents=r.amount_cents,
        dedupe_key=dedupe_key(r.posted_date, r.amount_cents, r.description),
        normalized_key=normalize_description(r.description),
        pending=r.pending if pending is None else pending,
    )


def test_dedupe_key_collapses_whitespace_and_case() -> None:
    assert dedupe_key(D, -100, "  Fresh   Mart ") == "2026-03-01|-100|FRESH MART"


def test_empty_db_inserts_everything() -> None:
    rows = [raw(0, "A", -100), raw(1, "B", -200)]
    plan = plan_import(rows, [])
    assert plan.inserts == rows
    assert plan.duplicates == 0
    assert plan.rows_total == 2
    assert (plan.min_date, plan.max_date) == (D, D + timedelta(days=1))


def test_reimport_identical_inserts_nothing() -> None:
    rows = [raw(0, "A", -100), raw(1, "B", -200)]
    plan = plan_import(rows, [stored(r) for r in rows])
    assert plan.inserts == []
    assert plan.duplicates == 2


def test_same_day_twins_are_both_inserted() -> None:
    rows = [raw(0, "GROCER", -1250, idx=0), raw(0, "GROCER", -1250, idx=1)]
    assert len(plan_import(rows, []).inserts) == 2


def test_twin_appearing_later_inserts_only_the_new_one() -> None:
    a = raw(0, "GROCER", -1250)
    plan = plan_import([a, raw(0, "GROCER", -1250, idx=1)], [stored(a)])
    assert len(plan.inserts) == 1
    assert plan.duplicates == 1


def test_overlap_inserts_only_new_rows() -> None:
    old = [raw(0, "A", -100), raw(1, "B", -200)]
    new = [raw(1, "B", -200), raw(2, "C", -300)]
    plan = plan_import(new, [stored(r) for r in old])
    assert [r.description for r in plan.inserts] == ["C"]
    assert plan.duplicates == 1


def test_pending_flips_to_posted_on_exact_match() -> None:
    p = raw(4, "ARCADE", -2000, pending=True)
    existing = stored(p)
    posted = raw(4, "ARCADE", -2000)
    plan = plan_import([posted], [existing])
    assert plan.inserts == []
    assert [(u.existing_id, u.method) for u in plan.pending_updates] == [(existing.id, "exact")]
    assert plan.pending_updates[0].row is posted


def test_still_pending_in_both_is_duplicate_without_update() -> None:
    p = raw(4, "ARCADE", -2000, pending=True)
    plan = plan_import([p], [stored(p)])
    assert plan.inserts == [] and plan.pending_updates == [] and plan.duplicates == 1


def test_pending_fuzzy_matches_reworded_posted_row() -> None:
    p = raw(
        4, "POS DEBIT                CSP*TEST ARCADE   SPRINGFIELD      IL", -2000, pending=True
    )
    existing = stored(p)
    posted = raw(5, "CSP*TEST ARCADE SPRINGFIELD IL 03/05", -2000)
    plan = plan_import([raw(0, "OTHER", -1), posted], [existing])
    assert [u.method for u in plan.pending_updates] == ["fuzzy"]
    assert plan.pending_updates[0].row is posted
    assert [r.description for r in plan.inserts] == ["OTHER"]
    assert plan.pending_unmatched_ids == []


def test_pending_without_match_flagged_only_after_window() -> None:
    p = raw(4, "ARCADE", -2000, pending=True)
    existing = stored(p)
    # file covers 7 days past the pending date -> not yet flagged
    plan = plan_import([raw(0, "X", -1), raw(11, "Y", -1)], [existing])
    assert plan.pending_unmatched_ids == []
    # file covers 8 days past -> flagged
    plan = plan_import([raw(0, "X", -1), raw(12, "Y", -1)], [existing])
    assert plan.pending_unmatched_ids == [existing.id]


def test_fuzzy_rejects_amount_mismatch_and_far_dates() -> None:
    p = raw(4, "ARCADE", -2000, pending=True)
    existing = stored(p)
    rows = [raw(0, "X", -1), raw(5, "ARCADE SPRINGFIELD", -2100), raw(13, "ARCADE", -2000)]
    plan = plan_import(rows, [existing])
    assert plan.pending_updates == []
    assert len(plan.inserts) == 3
    assert plan.pending_unmatched_ids == [existing.id]


def test_pending_outside_file_range_is_untouched() -> None:
    p = raw(20, "ARCADE", -2000, pending=True)
    plan = plan_import([raw(0, "X", -1), raw(10, "Y", -1)], [stored(p)])  # file covers days 0-10
    assert plan.pending_unmatched_ids == [] and plan.pending_updates == []


def test_empty_file() -> None:
    plan = plan_import([], [])
    assert plan.rows_total == 0 and plan.min_date is None and plan.inserts == []


def test_pending_before_file_start_is_reconciled() -> None:
    # Review I1: file B starts the day after file A ended; A's pending row posts inside B.
    p = raw(4, "COFFEE SHOP SPRINGFIELD IL", -525, pending=True)
    existing = stored(p)
    posted = raw(6, "COFFEE SHOP SPRINGFIELD IL 03/05", -525)
    plan = plan_import([raw(5, "OTHER", -1), posted], [existing])
    assert [(u.existing_id, u.method) for u in plan.pending_updates] == [(existing.id, "fuzzy")]
    assert [r.description for r in plan.inserts] == ["OTHER"]


def test_pending_before_file_start_flagged_when_never_posted() -> None:
    p = raw(0, "ARCADE", -2000, pending=True)
    existing = stored(p)
    plan = plan_import([raw(5, "X", -1), raw(9, "Y", -1)], [existing])  # file starts after it
    assert plan.pending_unmatched_ids == [existing.id]


def test_already_flagged_pending_is_not_flagged_again() -> None:
    p = raw(0, "ARCADE", -2000, pending=True)
    e = stored(p)
    flagged = ExistingTxn(
        e.id,
        e.posted_date,
        e.amount_cents,
        e.dedupe_key,
        e.normalized_key,
        pending=True,
        pending_unmatched=True,
    )
    plan = plan_import([raw(5, "X", -1), raw(9, "Y", -1)], [flagged])
    assert plan.pending_unmatched_ids == []


def test_file_pending_already_posted_in_db_is_not_inserted() -> None:
    # Review I2: newer file (posted) committed first, then the older file with the pending row.
    posted = stored(raw(6, "COFFEE SHOP SPRINGFIELD IL 03/05", -525))
    pending = raw(4, "COFFEE SHOP SPRINGFIELD IL", -525, pending=True)
    plan = plan_import([pending, raw(3, "OTHER", -1)], [posted])
    assert [r.description for r in plan.inserts] == ["OTHER"]
    assert plan.duplicates == 1


def test_file_pending_not_matched_to_posted_row_that_is_in_file() -> None:
    # Stored posted row whose exact key is also in this file belongs to that file row.
    posted_raw = raw(5, "COFFEE SHOP", -525)
    pending = raw(4, "COFFEE SHOP", -525, pending=True)
    plan = plan_import([pending, posted_raw], [stored(posted_raw)])
    assert plan.inserts == [pending]


def test_one_posted_row_absorbs_only_one_file_pending() -> None:
    posted = stored(raw(6, "COFFEE SHOP", -525))
    a = raw(4, "COFFEE SHOP", -525, pending=True, idx=0)
    b = raw(4, "COFFEE SHOP", -525, pending=True, idx=1)
    plan = plan_import([a, b], [posted])
    assert len(plan.inserts) == 1
