import csv
import io
from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class RawTxn:
    """One parsed row, bank-agnostic. Amount is signed cents (negative = money out)."""

    row_index: int
    posted_date: date
    description: str
    amount_cents: int
    pending: bool
    txn_date: date | None = None
    details: str | None = None
    bank_type: str | None = None
    balance_cents: int | None = None
    check_no: str | None = None
    bank_category: str | None = None
    principal_cents: int | None = None
    interest_cents: int | None = None


class ParseError(ValueError):
    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


class Parser(Protocol):
    name: str
    default_kind: str

    def detect(self, header: list[str]) -> bool: ...

    def parse(self, text: str) -> list[RawTxn]: ...


def read_csv(text: str) -> list[tuple[int, list[str]]]:
    """Return (1-based line number, row) for every non-blank row, including the header."""
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""))
    out: list[tuple[int, list[str]]] = []
    for row in reader:
        if any(cell.strip() for cell in row):
            out.append((reader.line_num, row))
    return out


def opt(cell: str) -> str | None:
    value = cell.strip()
    return value or None
