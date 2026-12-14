from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date


def merge_ranges(ranges: Iterable[DateRange], tolerance_days: int = 1) -> list[DateRange]:
    merged: list[DateRange] = []
    for r in sorted(ranges, key=lambda r: r.start):
        if merged and r.start <= merged[-1].end + timedelta(days=tolerance_days):
            last = merged[-1]
            merged[-1] = DateRange(last.start, max(last.end, r.end))
        else:
            merged.append(r)
    return merged


def gaps_between(merged: list[DateRange]) -> list[DateRange]:
    return [
        DateRange(a.end + timedelta(days=1), b.start - timedelta(days=1))
        for a, b in pairwise(merged)
    ]
