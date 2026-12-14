"""Invented demo data for trying Ledger (and for the README screenshots).

Writes two years of made-up Chase-style exports for one household: a checking account, a
savings account and a credit card. Every name, number and amount is invented.

    python scripts/demo_data.py OUT_DIR                 # just write the three CSVs
    python scripts/demo_data.py OUT_DIR --seed URL      # also load them into a running Ledger

`--seed` expects an EMPTY Ledger (e.g. a scratch `LEDGER_DATA_DIR`): it creates the three
accounts, imports the files, adds rules for the demo merchants, accepts the app's rule
suggestions, and sets a few budgets. A handful of merchants are left unlabelled so Review
has something to show. Seeding needs `httpx` (installed with the backend).
"""

from __future__ import annotations

import argparse
import calendar
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

BANK_HEADER = "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"
CARD_HEADER = "Transaction Date,Post Date,Description,Category,Type,Amount,Memo"
CHK, SAV, CARD = "1111", "2222", "3333"


@dataclass
class Row:
    day: date
    desc: str
    cents: int
    type_: str
    category: str = ""  # card rows: the bank's own category


def _months(start: date, end: date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _day(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def generate(end: date, seed: int = 7) -> dict[str, list[Row]]:
    rnd = random.Random(seed)
    start = _day(end.year - 2, end.month, end.day) + timedelta(days=1)
    chk: list[Row] = []
    sav: list[Row] = []
    card: list[Row] = []
    xfer_no = 40000000000

    def cents(lo: float, hi: float) -> int:
        return -round(rnd.uniform(lo, hi) * 100)

    for y, m in _months(start, end):
        # --- checking: income, housing, utilities, transfers
        for d in (1, 15):
            chk.append(
                Row(_day(y, m, d), "ACME CORP PAYROLL PPD ID: 9990001111", 264000, "ACH_CREDIT")
            )
        chk.append(
            Row(_day(y, m, 1), "SUMMIT PROPERTY MGMT RENT PPD ID: 9990002222", -185000, "ACH_DEBIT")
        )
        base = {
            12: 148,
            1: 152,
            2: 139,
            3: 112,
            4: 88,
            5: 79,
            6: 101,
            7: 126,
            8: 121,
            9: 92,
            10: 84,
            11: 118,
        }[m]
        power = cents(base * 0.96, base * 1.04)
        chk.append(
            Row(_day(y, m, 8), "CITY POWER & GAS UTIL PYMT PPD ID: 9990003333", power, "ACH_DEBIT")
        )
        chk.append(
            Row(_day(y, m, 12), "METRO WATER DIST PPD ID: 9990004444", cents(38, 58), "ACH_DEBIT")
        )
        chk.append(Row(_day(y, m, 18), "FASTNET INTERNET 555-555-0199 IL", -7500, "DEBIT_CARD"))
        chk.append(Row(_day(y, m, 20), "BRIGHTWAVE MOBILE PPD ID: 9990005555", -9200, "ACH_DEBIT"))
        for d, amount in ((2, 30000), (11, 20000)):
            xfer_no += 1
            on = _day(y, m, d)
            chk.append(
                Row(
                    on,
                    f"Online Transfer to SAV ...{SAV} transaction#: {xfer_no} {on:%m/%d}",
                    -amount,
                    "ACCT_XFER",
                )
            )
            sav.append(
                Row(
                    on,
                    f"Online Transfer from CHK ...{CHK} transaction#: {xfer_no}",
                    amount,
                    "ACCT_XFER",
                )
            )
        sav.append(Row(_day(y, m, 31), "INTEREST PAYMENT", rnd.randint(2150, 2350), "MISC_CREDIT"))
        if rnd.random() < 0.6:
            chk.append(
                Row(
                    _day(y, m, rnd.randint(3, 27)),
                    "Zelle payment to Sam JPM99demo",
                    cents(20, 80),
                    "QUICKPAY_DEBIT",
                )
            )

        # --- card: everyday spending
        def buy(d: int, desc: str, lo: float, hi: float, cat: str, y: int = y, m: int = m) -> None:
            card.append(Row(_day(y, m, d), desc, cents(lo, hi), "Sale", cat))

        buy(9, "NETFLIX.COM", 15.49, 15.49, "Entertainment")
        buy(14, "SPOTIFY USA", 11.99, 11.99, "Entertainment")
        buy(3, "PLANET FITNESS", 24.99, 24.99, "Health & Wellness")
        for d in sorted(rnd.sample(range(1, 29), 4)):
            store = rnd.choice(
                ["SAFEWAY #1234", "TRADER JOE S #552", "SAFEWAY #1234", "COSTCO WHSE #0421"]
            )
            buy(d, f"{store} SPRINGFIELD IL", 45, 190, "Groceries")
        for d in sorted(rnd.sample(range(1, 29), 3)):
            buy(d, "SHELL OIL 57444 SPRINGFIELD IL", 32, 58, "Gas")
        for d in sorted(rnd.sample(range(1, 29), rnd.randint(2, 4))):
            code = "".join(rnd.choice("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789") for _ in range(9))
            buy(d, f"AMAZON MKTPL*{code}", 12, 85, "Shopping")
        for d in sorted(rnd.sample(range(1, 29), 2)):
            buy(d, "TARGET 00012345", 25, 110, "Shopping")
        for d in sorted(rnd.sample(range(1, 29), 3)):
            buy(d, "CHIPOTLE 1234", 12, 28, "Food & Drink")
        for d in sorted(rnd.sample(range(1, 29), 5)):
            buy(d, "STARBUCKS STORE 12345", 5, 9, "Food & Drink")
        for d in sorted(rnd.sample(range(1, 29), 2)):
            buy(d, "BEAN THERE COFFEE SPRINGFIELD IL", 4, 8, "Food & Drink")
        for _ in range(rnd.choice((0, 1, 1, 2))):
            buy(rnd.randint(5, 26), "CORNER BISTRO SPRINGFIELD IL", 48, 95, "Food & Drink")
        buy(rnd.randint(1, 28), "DD DOORDASH TACOSHACK", 22, 41, "Food & Drink")
        buy(rnd.randint(1, 28), "CVS/PHARMACY #01234", 9, 35, "Health & Wellness")
        if rnd.random() < 0.35:
            buy(rnd.randint(1, 28), "THE HOME DEPOT #1234", 30, 160, "Home")
        if m == 7:
            buy(6, "UNITED AIRLINES 0161234567", 410, 460, "Travel")
            buy(20, "HILTON HOTELS SEATTLE WA", 360, 420, "Travel")
            buy(21, "HARBOR CHOWDER HOUSE SEATTLE WA", 30, 45, "Food & Drink")

    # The card is paid in full on the 25th for everything bought the previous month.
    for y, m in _months(start, end)[1:]:
        py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
        owed = -sum(r.cents for r in card if (r.day.year, r.day.month) == (py, pm) and r.cents < 0)
        on = _day(y, m, 25)
        if on > end or not owed:
            continue
        chk.append(Row(on, "CHASE CREDIT CRD AUTOPAY PPD ID: 0000000042", -owed, "ACH_DEBIT"))
        card.append(Row(on, "AUTOMATIC PAYMENT - THANK YOU", owed, "Payment"))

    keep = lambda rows: sorted((r for r in rows if start <= r.day <= end), key=lambda r: r.day)
    return {CHK: keep(chk), SAV: keep(sav), CARD: keep(card)}


OPENING = {CHK: 420000, SAV: 1250000}


def bank_csv(rows: list[Row], opening: int) -> str:
    bal, lines = opening, []
    for r in rows:  # oldest first, then reversed: Chase lists newest first
        bal += r.cents
        details = "CREDIT" if r.cents > 0 else "DEBIT"
        lines.append(
            f'{details},{r.day:%m/%d/%Y},"{r.desc}",{r.cents / 100:.2f},{r.type_},{bal / 100:.2f},,'
        )
    return "\r\n".join([BANK_HEADER, *reversed(lines)]) + "\r\n"


def card_csv(rows: list[Row]) -> str:
    lines = [
        f"{r.day:%m/%d/%Y},{r.day:%m/%d/%Y},{r.desc},{r.category},{r.type_},{r.cents / 100:.2f},"
        for r in rows
    ]
    return "\r\n".join([CARD_HEADER, *reversed(lines)]) + "\r\n"


def write(out: Path, end: date) -> list[Path]:
    data = generate(end)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for last4, text in (
        (CHK, bank_csv(data[CHK], OPENING[CHK])),
        (SAV, bank_csv(data[SAV], OPENING[SAV])),
        (CARD, card_csv(data[CARD])),
    ):
        p = out / f"Chase{last4}_Activity_{end:%Y%m%d}.csv"
        p.write_bytes(text.encode())
        files.append(p)
    return files


# --- seeding a running Ledger -------------------------------------------------------------

RULES = [  # (merchant key prefix, payee, category group, category)
    ("SUMMIT PROPERTY MGMT", "Summit Property", "Housing", "Rent/Mortgage"),
    ("CITY POWER", "City Power & Gas", "Housing", "Utilities"),
    ("METRO WATER", "Metro Water", "Housing", "Utilities"),
    ("FASTNET INTERNET", "FastNet", "Housing", "Utilities"),
    ("BRIGHTWAVE MOBILE", "BrightWave", "Housing", "Utilities"),
    ("PLANET FITNESS", "Planet Fitness", "Health", "Health"),
    ("SPOTIFY", "Spotify", "Subscriptions", "Subscriptions"),
    ("CVS/PHARMACY", "CVS", "Health", "Health"),
]
BUDGETS = [
    ("Food", "Groceries", 650),
    ("Food", "Dining", 220),
    ("Transport", "Gas", 160),
    ("Shopping", "Shopping", 300),
    ("Housing", "Utilities", 320),
    ("Subscriptions", "Subscriptions", 60),
]


def seed(url: str, files: list[Path], end: date) -> None:
    import httpx

    c = httpx.Client(base_url=url.rstrip("/") + "/api", timeout=120)

    def ok(res: httpx.Response) -> object:
        res.raise_for_status()
        return res.json() if res.content else None

    if ok(c.get("/accounts")):
        raise SystemExit("Ledger already has accounts; seed an empty instance.")
    first = min(r.day for rows in generate(end).values() for r in rows) - timedelta(days=1)
    for last4, name, kind in (
        (CHK, "Checking", "checking"),
        (SAV, "Savings", "savings"),
        (CARD, "Credit Card", "credit"),
    ):
        ok(
            c.post(
                "/accounts",
                json={
                    "last4": last4,
                    "name": name,
                    "kind": kind,
                    "opening_balance_cents": OPENING.get(last4, 0),
                    "opening_balance_date": first.isoformat(),
                },
            )
        )
    previews = ok(
        c.post(
            "/imports/preview",
            files=[("files", (p.name, p.read_bytes(), "text/csv")) for p in files],
        )
    )
    ok(
        c.post(
            "/imports/commit",
            json={"items": [{"token": p["token"], "account_id": None} for p in previews]},
        )
    )

    cats = {
        (g["name"], cat["name"]): cat["id"]
        for g in ok(c.get("/categories"))
        for cat in g["categories"]
    }
    for key, payee, group, cat in RULES:
        pid = ok(c.post("/payees", json={"name": payee}))["id"]
        ok(
            c.post(
                "/rules",
                json={
                    "name": payee,
                    "match_value": key,
                    "set_payee_id": pid,
                    "set_category_id": cats[(group, cat)],
                },
            )
        )
    skip = ("BEAN THERE", "CORNER BISTRO", "ZELLE", "DD DOORDASH")
    for s in ok(c.get("/rules/suggestions")):
        if s["category_id"] is None or s["match_value"].startswith(skip):
            continue
        ok(
            c.post(
                "/rules/suggestions/accept",
                json={
                    k: s[k]
                    for k in (
                        "match_field",
                        "match_op",
                        "match_value",
                        "payee_id",
                        "payee_name",
                        "category_id",
                    )
                },
            )
        )
    for months_back in (0, 1, 2):
        y, m = end.year, end.month - months_back
        if m < 1:
            y, m = y - 1, m + 12
        for group, cat, dollars in BUDGETS:
            ok(
                c.put(
                    f"/budgets/{y:04d}-{m:02d}/{cats[(group, cat)]}",
                    json={"amount_cents": dollars * 100},
                )
            )
    print("seeded", url)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out", type=Path, help="folder for the generated CSVs")
    ap.add_argument(
        "--end",
        type=date.fromisoformat,
        default=datetime.now().astimezone().date(),
        help="last day (YYYY-MM-DD)",
    )
    ap.add_argument("--seed", metavar="URL", help="also load them into this (empty) Ledger")
    a = ap.parse_args()
    files = write(a.out, a.end)
    print("\n".join(str(p) for p in files))
    if a.seed:
        seed(a.seed, files, a.end)


if __name__ == "__main__":
    main()
