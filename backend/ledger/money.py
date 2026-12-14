import re
from datetime import date, datetime


def collapse_ws(text: str) -> str:
    return " ".join(text.split())


# Optional sign and "$" in either order, digits with optional well-formed thousands
# separators, and at most two decimals. Anything else is rejected, never reinterpreted.
_AMOUNT = re.compile(
    r"^(?P<sign1>[-+]?)\$?(?P<sign2>[-+]?)(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<frac>\d{1,2}))?$"
)


def parse_cents(text: str) -> int:
    """'-1,234.56' / '$12' / '-$5' -> integer cents. Raises ValueError on anything else."""
    m = _AMOUNT.match(text.strip())
    if m is None or (m["sign1"] and m["sign2"]):
        raise ValueError(f"invalid amount: {text!r}")
    cents = int(m["int"].replace(",", "")) * 100 + int((m["frac"] or "").ljust(2, "0"))
    return -cents if "-" in (m["sign1"] + m["sign2"]) else cents


def parse_optional_cents(text: str | None) -> int | None:
    if text is None or not text.strip():
        return None
    return parse_cents(text)


def parse_us_date(text: str) -> date:
    """'MM/DD/YYYY' (zero padding optional) -> date. Raises ValueError."""
    return datetime.strptime(text.strip(), "%m/%d/%Y").date()
