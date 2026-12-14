from ledger.importers.base import ParseError, RawTxn, opt, read_csv
from ledger.money import parse_cents, parse_optional_cents, parse_us_date

HEADER = ["Details", "Posting Date", "Description", "Amount", "Type", "Balance", "Check or Slip #"]


class ChaseBankParser:
    """Chase checking/savings activity export. Blank Balance means pending."""

    name = "chase_bank"
    default_kind = "checking"

    def detect(self, header: list[str]) -> bool:
        return [h.strip() for h in header[: len(HEADER)]] == HEADER

    def parse(self, text: str) -> list[RawTxn]:
        rows = read_csv(text)
        if not rows or not self.detect(rows[0][1]):
            raise ParseError(1, "not a Chase bank activity export (unexpected header)")
        out: list[RawTxn] = []
        for idx, (line, row) in enumerate(rows[1:]):
            if len(row) < len(HEADER):
                raise ParseError(line, f"expected {len(HEADER)} columns, got {len(row)}")
            try:
                balance = parse_optional_cents(row[5])
                out.append(
                    RawTxn(
                        row_index=idx,
                        posted_date=parse_us_date(row[1]),
                        description=row[2].strip(),
                        amount_cents=parse_cents(row[3]),
                        pending=balance is None,
                        details=opt(row[0]),
                        bank_type=opt(row[4]),
                        balance_cents=balance,
                        check_no=opt(row[6]),
                    )
                )
            except ValueError as exc:
                raise ParseError(line, str(exc)) from exc
        return out
