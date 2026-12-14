from datetime import date

import pytest

from ledger.money import collapse_ws, parse_cents, parse_optional_cents, parse_us_date


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("-25.82", -2582),
        ("110.00", 11000),
        ("0.15", 15),
        ("  -103.00 ", -10300),
        ("1,234.56", 123456),
        ("$1,234.56", 123456),
        ("-$5", -500),
        ("12", 1200),
        ("+4.00", 400),
        ("$-5.00", -500),
        ("12,345,678.90", 1234567890),
    ],
)
def test_parse_cents(text: str, cents: int) -> None:
    assert parse_cents(text) == cents


@pytest.mark.parametrize(
    "text",
    # Review M1: never silently reinterpret money (locale commas, >2 decimals, exponents).
    [
        "",
        " ",
        "abc",
        "NaN",
        "Infinity",
        "1.2.3",
        "1.234,56",
        "12.345",
        "0.005",
        "1e3",
        "1,23",
        "--5",
        "$",
        "12,34.00",
    ],
)
def test_parse_cents_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_cents(text)


def test_parse_optional_cents_blank_is_none() -> None:
    assert parse_optional_cents(" ") is None
    assert parse_optional_cents(None) is None
    assert parse_optional_cents("399.15") == 39915


def test_parse_us_date() -> None:
    assert parse_us_date("10/09/2026") == date(2026, 10, 9)
    assert parse_us_date(" 3/5/2026 ") == date(2026, 3, 5)
    with pytest.raises(ValueError):
        parse_us_date("2026-10-09")


def test_collapse_ws() -> None:
    assert collapse_ws("  A   B \t C ") == "A B C"
