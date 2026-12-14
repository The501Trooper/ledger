from ledger.importers.base import ParseError, RawTxn, opt, read_csv
from ledger.money import parse_cents, parse_us_date

HEADER = ["Transaction Date", "Post Date", "Description", "Category", "Type", "Amount", "Memo"]


class ChaseCardParser:
    """Chase credit card activity export. All rows are posted; Memo is ignored."""

    name = "chase_card"
    default_kind = "credit"

    def detect(self, header: list[str]) -> bool:
        return [h.strip() for h in header[: len(HEADER)]] == HEADER

    def parse(self, text: str) -> list[RawTxn]:
        rows = read_csv(text)
        if not rows or not self.detect(rows[0][1]):
            raise ParseError(1, "not a Chase card activity export (unexpected header)")
        out: list[RawTxn] = []
        for idx, (line, row) in enumerate(rows[1:]):
            if len(row) < len(HEADER) - 1:  # Memo may be absent entirely
                raise ParseError(line, f"expected {len(HEADER)} columns, got {len(row)}")
            try:
                out.append(
                    RawTxn(
                        row_index=idx,
                        posted_date=parse_us_date(row[1]),
                        txn_date=parse_us_date(row[0]),
                        description=row[2].strip(),
                        amount_cents=parse_cents(row[5]),
                        pending=False,
                        bank_type=opt(row[4]),
                        bank_category=opt(row[3]),
                    )
                )
            except ValueError as exc:
                raise ParseError(line, str(exc)) from exc
        return out
