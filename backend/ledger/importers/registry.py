import re

from ledger.importers.base import Parser, read_csv
from ledger.importers.chase_bank import ChaseBankParser
from ledger.importers.chase_card import ChaseCardParser
from ledger.importers.html_loan import HtmlLoanParser

PARSERS: list[Parser] = [ChaseBankParser(), ChaseCardParser()]
TEXT_PARSERS: list[HtmlLoanParser] = [HtmlLoanParser()]
PARSERS_BY_NAME: dict[str, Parser] = {p.name: p for p in [*PARSERS, *TEXT_PARSERS]}
_FILENAME = re.compile(r"Chase(\d{4})_Activity", re.IGNORECASE)


def decode_bytes(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def detect_parser(text: str) -> Parser | None:
    for tp in TEXT_PARSERS:
        if tp.detect_text(text):
            return tp
    try:
        rows = read_csv(text)
    except Exception:  # csv.Error on binary garbage, etc.
        return None
    if not rows:
        return None
    header = rows[0][1]
    return next((p for p in PARSERS if p.detect(header)), None)


def last4_from_filename(name: str) -> str | None:
    m = _FILENAME.search(name)
    return m.group(1) if m else None
