"""A credit union's online-banking "Print Transactions" page saved as .htm (FEAT-0019).

See docs/IMPORT_FORMATS.md.
"""

import re
from datetime import date
from html.parser import HTMLParser

from ledger.importers.base import ParseError, RawTxn
from ledger.money import collapse_ws, parse_cents

_CELLS = ("trancdate", "specdesp", "deb", "cred", "bal")
_SKIP_TAGS = {"script", "style"}
_GROSS = re.compile(r"GROSS AMT:\s*(\S+)")
_PRINCIPAL = re.compile(r"PRINCIPAL:\s*(\S+)")
_INTEREST = re.compile(r"INTEREST:\s*(\S+)")


class _Rows(HTMLParser):
    """Collects the text of the five classed cells of every `<tr class="rows">`."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[int, dict[str, str]]] = []
        self._skip = 0
        self._row: dict[str, str] | None = None
        self._cell: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag == "tr":
            self._row = {} if "rows" in classes else None
            self._cell = None
        elif tag == "td" and self._row is not None:
            self._cell = next((c for c in _CELLS if c in classes), None)
            if self._cell is not None:
                self._row[self._cell] = ""

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag == "td":
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append((self.getpos()[0], self._row))
            self._row = None

    def handle_data(self, data: str) -> None:
        if not self._skip and self._row is not None and self._cell is not None:
            self._row[self._cell] += data


def _cents(line: int, label: str, text: str) -> int:
    try:
        return parse_cents(text)
    except ValueError as exc:
        raise ParseError(line, f"{label}: {exc}") from exc


class HtmlLoanParser:
    """Loan history from a saved online-banking HTML page. Amounts are signed like the loan account:
    a payment is positive (money in to the liability), the opening "New loan" negative."""

    name = "html_loan"
    default_kind = "liability"

    def detect(self, header: list[str]) -> bool:
        return False  # never a CSV

    def detect_text(self, text: str) -> bool:
        return "Transaction History" in text and '<tr class="rows">' in text

    def parse(self, text: str) -> list[RawTxn]:
        if not self.detect_text(text):
            raise ParseError(1, "not a loan transaction history page")
        scan = _Rows()
        scan.feed(text)
        scan.close()
        out: list[RawTxn] = []
        total = len(scan.rows)
        for i, (line, cells) in enumerate(scan.rows):
            if any(c not in cells for c in _CELLS):
                raise ParseError(line, "row is missing a date, description, amount or balance cell")
            desc = collapse_ws(cells["specdesp"])
            try:
                m, d, y = collapse_ws(cells["trancdate"]).split("/")
                if len(y) != 2 or not y.isdigit():
                    raise ValueError("the year must have two digits")
                posted = date(2000 + int(y), int(m), int(d))
            except ValueError as exc:
                raise ParseError(line, f"invalid date: {cells['trancdate'].strip()!r}") from exc
            debit = cells["deb"].strip()
            credit = cells["cred"].strip()
            net = (_cents(line, "credit", credit) if credit else 0) - (
                _cents(line, "debit", debit) if debit else 0
            )
            amount = -net
            balance = -_cents(line, "balance", cells["bal"])
            principal: int | None = None
            interest: int | None = None
            gross = _GROSS.search(desc)
            if gross:
                p = _PRINCIPAL.search(desc)
                if p is None:
                    raise ParseError(line, "payment has GROSS AMT but no PRINCIPAL")
                n = _INTEREST.search(desc)
                principal = -_cents(line, "PRINCIPAL", p[1])
                interest = _cents(line, "INTEREST", n[1]) if n else 0
                if principal + interest != amount:
                    raise ParseError(line, "principal + interest does not equal the amount")
                if -_cents(line, "GROSS AMT", gross[1]) != amount:
                    raise ParseError(line, "GROSS AMT does not equal the amount")
            out.append(
                RawTxn(
                    row_index=total - 1 - i,
                    posted_date=posted,
                    description=desc,
                    amount_cents=amount,
                    pending=False,
                    bank_type="PAYMENT" if gross else None,
                    balance_cents=balance,
                    principal_cents=principal,
                    interest_cents=interest,
                )
            )
        return out
