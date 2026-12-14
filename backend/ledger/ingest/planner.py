"""Pure import planning: decide what to insert/update. No DB access (see ADR 0002).

1. Dedupe by count: per dedupe_key, insert max(0, n_file - n_db) rows.
   Stored pending rows whose exact key appears posted in the file are flipped first.
2. Fuzzy pending reconciliation: a stored pending row dated on or before the file's
   last date (including before its first date, since the posted version can land in the
   next export) whose key is absent from the file is matched to a new posted row with the
   same amount, posted 0-7 days later, and a compatible normalized key. The new row
   becomes an update of the pending row instead of an insert (labels survive).
3. Pending rows still unmatched once the file reaches >7 days past them are flagged
   (once; rows already flagged are skipped).
4. Late older files: a pending row in the file whose posted version is already stored
   (same amount, posted 0-7 days later, compatible key, and not itself in this file) is a
   duplicate, not an insert.

Callers must pass stored rows dated [min_date - 7, max_date + 7] plus every stored
pending row dated <= max_date (see service._load_existing).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from ledger.importers.base import RawTxn
from ledger.money import collapse_ws
from ledger.normalize import normalize_description

PENDING_WINDOW_DAYS = 7


def dedupe_key(posted_date: date, amount_cents: int, description: str) -> str:
    return f"{posted_date.isoformat()}|{amount_cents}|{collapse_ws(description).upper()}"


@dataclass(frozen=True)
class ExistingTxn:
    id: int
    posted_date: date
    amount_cents: int
    dedupe_key: str
    normalized_key: str
    pending: bool
    pending_unmatched: bool = False


@dataclass
class PendingUpdate:
    existing_id: int
    row: RawTxn
    method: Literal["exact", "fuzzy"]


@dataclass
class ImportPlan:
    inserts: list[RawTxn] = field(default_factory=list)
    pending_updates: list[PendingUpdate] = field(default_factory=list)
    pending_unmatched_ids: list[int] = field(default_factory=list)
    duplicates: int = 0
    rows_total: int = 0
    min_date: date | None = None
    max_date: date | None = None


def keys_compatible(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a == b or a.startswith(b) or b.startswith(a)


def plan_import(rows: list[RawTxn], existing: list[ExistingTxn]) -> ImportPlan:
    plan = ImportPlan(rows_total=len(rows))
    if not rows:
        return plan
    plan.min_date = min(r.posted_date for r in rows)
    plan.max_date = max(r.posted_date for r in rows)

    file_by_key: dict[str, list[RawTxn]] = defaultdict(list)
    for r in rows:
        file_by_key[dedupe_key(r.posted_date, r.amount_cents, r.description)].append(r)
    db_by_key: dict[str, list[ExistingTxn]] = defaultdict(list)
    for e in existing:
        db_by_key[e.dedupe_key].append(e)

    for key, frows in file_by_key.items():
        db = db_by_key.get(key, [])
        db_pending = [e for e in db if e.pending]
        file_posted = [r for r in frows if not r.pending]
        flips = list(zip(db_pending, file_posted, strict=False))
        plan.pending_updates.extend(PendingUpdate(e.id, r, "exact") for e, r in flips)
        used = {id(r) for _, r in flips}
        remaining = [r for r in frows if id(r) not in used]
        new_rows = remaining[: max(0, len(frows) - len(db))]
        plan.inserts.extend(new_rows)
        plan.duplicates += len(frows) - len(flips) - len(new_rows)

    flipped = {u.existing_id for u in plan.pending_updates}
    candidates = sorted(
        (
            e
            for e in existing
            if e.pending
            and e.id not in flipped
            and e.dedupe_key not in file_by_key
            and e.posted_date <= plan.max_date
        ),
        key=lambda e: (e.posted_date, e.id),
    )
    for e in candidates:
        best: RawTxn | None = None
        for r in plan.inserts:
            gap = (r.posted_date - e.posted_date).days
            if (
                not r.pending
                and r.amount_cents == e.amount_cents
                and 0 <= gap <= PENDING_WINDOW_DAYS
                and keys_compatible(normalize_description(r.description), e.normalized_key)
                and (best is None or gap < (best.posted_date - e.posted_date).days)
            ):
                best = r
        if best is not None:
            plan.inserts = [r for r in plan.inserts if r is not best]
            plan.pending_updates.append(PendingUpdate(e.id, best, "fuzzy"))
        elif not e.pending_unmatched and (plan.max_date - e.posted_date).days > PENDING_WINDOW_DAYS:
            plan.pending_unmatched_ids.append(e.id)

    # 4. File pending rows whose posted version is already stored (older file imported late).
    claimed: set[int] = set()
    posted_db = [e for e in existing if not e.pending and e.dedupe_key not in file_by_key]
    for r in [r for r in plan.inserts if r.pending]:
        r_key = normalize_description(r.description)
        match = next(
            (
                e
                for e in sorted(posted_db, key=lambda e: (e.posted_date, e.id))
                if e.id not in claimed
                and e.amount_cents == r.amount_cents
                and 0 <= (e.posted_date - r.posted_date).days <= PENDING_WINDOW_DAYS
                and keys_compatible(e.normalized_key, r_key)
            ),
            None,
        )
        if match is not None:
            claimed.add(match.id)
            plan.inserts = [x for x in plan.inserts if x is not r]
            plan.duplicates += 1
    return plan
