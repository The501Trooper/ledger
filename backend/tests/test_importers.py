from datetime import date
from pathlib import Path

import pytest

from ledger.importers.base import ParseError
from ledger.importers.chase_bank import ChaseBankParser
from ledger.importers.chase_card import ChaseCardParser
from ledger.importers.html_loan import HtmlLoanParser
from ledger.importers.registry import decode_bytes, detect_parser, last4_from_filename

FIX = Path(__file__).parent / "fixtures"


def text(name: str) -> str:
    return decode_bytes((FIX / name).read_bytes())


def test_bank_parse_fields() -> None:
    rows = ChaseBankParser().parse(text("Chase0001_Activity_20260305.csv"))
    assert len(rows) == 6
    first = rows[0]
    assert first.row_index == 0
    assert first.posted_date == date(2026, 3, 5)
    assert first.amount_cents == -2000
    assert first.pending is True
    assert first.balance_cents is None
    assert first.bank_type == "MISC_DEBIT"
    assert first.details == "DEBIT"
    check = rows[5]
    assert check.check_no == "101"
    assert check.balance_cents == 50000
    assert check.pending is False
    assert rows[1].description == rows[2].description  # same-day twins both kept


def test_card_parse_fields() -> None:
    rows = ChaseCardParser().parse(text("Chase0009_Activity_20260305.csv"))
    assert [r.amount_cents for r in rows] == [-3000, -202, 25000, 1599]
    assert rows[0].txn_date == date(2026, 3, 4)
    assert rows[0].posted_date == date(2026, 3, 5)
    assert rows[0].bank_category == "Entertainment"
    assert rows[2].bank_category is None
    assert rows[2].bank_type == "Payment"
    assert all(not r.pending for r in rows)


def test_detect_parser() -> None:
    assert detect_parser(text("Chase0001_Activity_20260305.csv")).name == "chase_bank"  # type: ignore[union-attr]
    assert detect_parser(text("Chase0009_Activity_20260305.csv")).name == "chase_card"  # type: ignore[union-attr]
    assert detect_parser("Date,Amount\n01/01/2026,1.00\n") is None
    assert detect_parser("") is None


def test_last4_from_filename() -> None:
    assert last4_from_filename("Chase8101_Activity_20261009.csv") == "8101"
    assert last4_from_filename("chase8103_activity_20261009 (1).csv") == "8103"
    assert last4_from_filename("october.csv") is None


def test_bad_amount_reports_line() -> None:
    bad = (
        "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\r\n"
        'DEBIT,03/05/2026,"X",abc,DEBIT_CARD,1.00,,\r\n'
    )
    with pytest.raises(ParseError) as exc:
        ChaseBankParser().parse(bad)
    assert exc.value.line == 2
    assert "line 2" in str(exc.value)


def test_short_row_reports_line() -> None:
    bad = (
        "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\r\n"
        "DEBIT,03/05/2026\r\n"
    )
    with pytest.raises(ParseError, match="line 2"):
        ChaseBankParser().parse(bad)


def test_excel_resaved_quirks() -> None:
    # Excel "CSV" save: cp1252, unpadded dates, quoted amounts with $ and thousands separators
    raw = (
        "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\r\n"
        'DEBIT,3/5/2026,"CAF\xc9 R\xcdO","-$1,234.56",DEBIT_CARD,"$2,000.00",\r\n'
    ).encode("cp1252")
    rows = ChaseBankParser().parse(decode_bytes(raw))
    assert rows[0].posted_date == date(2026, 3, 5)
    assert rows[0].amount_cents == -123456
    assert rows[0].balance_cents == 200000
    assert rows[0].description == "CAF\xc9 R\xcdO"


def test_utf8_bom_header_is_detected() -> None:
    raw = (
        "﻿Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\r\n"
        'DEBIT,03/05/2026,"X",-1.00,DEBIT_CARD,1.00,,\r\n'
    ).encode()
    text = decode_bytes(raw)
    assert detect_parser(text) is not None
    assert ChaseBankParser().parse(text)[0].amount_cents == -100


def test_header_only_parses_to_empty() -> None:
    assert (
        ChaseCardParser().parse(
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"
        )
        == []
    )


def test_unknown_type_is_kept() -> None:
    t = (
        "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\r\n"
        'DEBIT,03/05/2026,"X",-1.00,BRAND_NEW_TYPE,1.00,,\r\n'
    )
    assert ChaseBankParser().parse(t)[0].bank_type == "BRAND_NEW_TYPE"


LOAN_HTM = "Loan_History_Synthetic.htm"


def test_html_loan_detects_html_not_csv() -> None:
    assert detect_parser(text(LOAN_HTM)).name == "html_loan"  # type: ignore[union-attr]
    assert detect_parser(text("Chase0001_Activity_20260305.csv")).name == "chase_bank"  # type: ignore[union-attr]
    assert detect_parser(text("Chase0009_Activity_20260305.csv")).name == "chase_card"  # type: ignore[union-attr]
    assert HtmlLoanParser().detect(["Details", "Posting Date"]) is False


def test_html_loan_parses_rows() -> None:
    rows = HtmlLoanParser().parse(text(LOAN_HTM))
    assert len(rows) == 7
    assert [r.row_index for r in rows] == [6, 5, 4, 3, 2, 1, 0]
    new = rows[0]
    assert (new.amount_cents, new.balance_cents) == (-1500000, -1500000)
    assert new.principal_cents is None and new.interest_cents is None
    assert new.posted_date == date(2024, 1, 15) and new.bank_type is None
    split = rows[1]
    assert (split.amount_cents, split.principal_cents, split.interest_cents) == (30000, 25000, 5000)
    assert split.balance_cents == -1475000 and split.bank_type == "PAYMENT"
    assert split.pending is False
    assert "OLDCU OLB XFR" in split.description and "\n" not in split.description
    assert rows[3].interest_cents == 0 and rows[3].principal_cents == 40000
    assert rows[2].posted_date == rows[3].posted_date  # two payments on one day
    assert "Example CU Online Transfer" in rows[4].description


def test_html_loan_parts_mismatch_is_parse_error() -> None:
    bad = text(LOAN_HTM).replace("PRINCIPAL: $-250.00", "PRINCIPAL: $-250.01")
    with pytest.raises(ParseError, match="principal"):
        HtmlLoanParser().parse(bad)
    bad = text(LOAN_HTM).replace(
        "GROSS AMT: $-300.00 PRINCIPAL: $-250.00", "GROSS AMT: $-300.01 PRINCIPAL: $-250.00"
    )
    with pytest.raises(ParseError, match="GROSS"):
        HtmlLoanParser().parse(bad)


def test_html_loan_ignores_scripts_and_tokens() -> None:
    html = text(LOAN_HTM)
    assert "RequestVerificationToken" in html and "window.print();" in html
    rows = HtmlLoanParser().parse(html)
    assert len(rows) == html.count('<tr class="rows">')
    assert all("TESTTOKEN" not in r.description for r in rows)


@pytest.mark.parametrize("day", ["01/15/2024", "01/15/4", "01/15/240"])
def test_html_loan_year_must_have_two_digits(day: str) -> None:
    bad = text(LOAN_HTM).replace("01/15/24 ", f"{day} ", 1)
    assert day in bad
    with pytest.raises(ParseError, match="invalid date"):
        HtmlLoanParser().parse(bad)
