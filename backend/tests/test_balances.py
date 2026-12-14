"""Balances & net worth (spec §7, plan M5). Balances use every posted row, transfers
included; pending rows never count."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.analytics.balances import BalRow, balances, daily_balances, loan_series, value_at
from ledger.models import AccountValuation
from tests.helpers import bank_csv, bank_line, commit, make_account, preview

D = date


def _row(d: date, amount: int, bal: int | None, idx: int = 0, imp: int = 1) -> BalRow:
    return BalRow(d, amount, bal, idx, imp)


# --- pure series ---------------------------------------------------------------------


def test_bank_series_is_chase_end_of_day_balance() -> None:
    rows = [
        _row(D(2026, 1, 5), 100000, 100000, 3),
        # Two rows on one day: the newest (row_index 1) carries the end-of-day balance.
        _row(D(2026, 1, 6), -5000, 95000, 2),
        _row(D(2026, 1, 6), -1000, 94000, 1),
        _row(D(2026, 1, 9), 2500, 96500, 0),
    ]
    s = daily_balances(rows)
    assert s.source == "bank"
    assert s.points == [(D(2026, 1, 5), 100000), (D(2026, 1, 6), 94000), (D(2026, 1, 9), 96500)]
    assert s.before_first == 0


def test_bank_day_split_across_imports_uses_continuity_not_row_index() -> None:
    # The day's rows come from two files, so row_index isn't comparable. The previous
    # balance plus the day's sum identifies Chase's end-of-day figure.
    rows = [
        _row(D(2026, 1, 5), 1000, 51000, 5, imp=1),
        _row(D(2026, 1, 6), -500, 48500, 0, imp=1),
        _row(D(2026, 1, 6), -2000, 49000, 9, imp=2),  # the newer file, an earlier row
    ]
    assert daily_balances(rows).points[-1] == (D(2026, 1, 6), 48500)


def test_bank_gap_resyncs_on_chase_figure() -> None:
    rows = [_row(D(2026, 1, 5), 0, 1000, 1), _row(D(2026, 3, 1), -100, 5000, 0)]
    assert daily_balances(rows).points == [(D(2026, 1, 5), 1000), (D(2026, 3, 1), 5000)]


def test_bank_day_without_balances_falls_back_to_running_sum() -> None:
    rows = [_row(D(2026, 1, 5), 1000, 1000, 1), _row(D(2026, 1, 7), -300, None, 0)]
    assert daily_balances(rows).points[-1] == (D(2026, 1, 7), 700)


def test_running_series_opening_without_date_is_before_first_row() -> None:
    rows = [_row(D(2026, 1, 5), -5000, None), _row(D(2026, 1, 9), 2000, None)]
    s = daily_balances(rows, opening_cents=-10000)
    assert s.source == "running"
    assert s.before_first == -10000
    assert s.points == [(D(2026, 1, 5), -15000), (D(2026, 1, 9), -13000)]


def test_running_series_opening_date_mid_history_runs_backwards() -> None:
    rows = [
        _row(D(2026, 1, 5), -5000, None),
        _row(D(2026, 2, 1), -1000, None),  # on the opening date: after the opening balance
        _row(D(2026, 2, 3), 3000, None),
    ]
    # Balance at the start of 2026-02-01 was −20,000 (owed).
    s = daily_balances(rows, opening_cents=-20000, opening_date=D(2026, 2, 1))
    assert s.before_first == -15000
    assert s.points == [(D(2026, 1, 5), -20000), (D(2026, 2, 1), -21000), (D(2026, 2, 3), -18000)]


def test_value_at_carries_and_uses_pre_data_balance() -> None:
    s = daily_balances([_row(D(2026, 1, 5), 100, 600)])
    assert value_at(s, D(2026, 1, 1)) == 500
    assert value_at(s, D(2026, 1, 5)) == 600
    assert value_at(s, D(2026, 9, 9)) == 600


def test_empty_series() -> None:
    s = daily_balances([], opening_cents=1234)
    assert (s.points, s.before_first) == ([], 1234)
    assert value_at(s, D(2026, 1, 1)) == 1234


# --- loan series (FEAT-0018) -----------------------------------------------------------


def test_loan_series_uses_balance_column_not_sum() -> None:
    # A first payment on a loan that began earlier: the balance column is the truth.
    rows = [_row(D(2026, 1, 5), 30000, -972000, 0)]
    s = loan_series(rows, [])
    assert s.points == [(D(2026, 1, 5), -972000)]
    assert s.source == "loan"
    assert s.before_first == 0


def test_loan_series_same_day_uses_newest_row() -> None:
    rows = [
        _row(D(2026, 1, 5), 100, -900, 1, imp=1),
        _row(D(2026, 1, 5), 100, -800, 0, imp=1),
        _row(D(2026, 1, 5), 100, -950, 5, imp=0),
    ]
    assert loan_series(rows, []).points == [(D(2026, 1, 5), -800)]


def test_loan_series_valuations_before_data() -> None:
    rows = [_row(D(2026, 3, 1), 100, -900, 0)]
    vals = [(D(2026, 1, 1), -1000), (D(2026, 4, 1), -500)]
    s = loan_series(rows, vals)
    assert s.points == [(D(2026, 1, 1), -1000), (D(2026, 3, 1), -900)]


def test_valuation_only_steps() -> None:
    vals = [(D(2026, 1, 1), -1000), (D(2026, 3, 1), -800)]
    s = loan_series([], vals)
    assert s.source == "valuation"
    assert s.before_first == 0
    assert value_at(s, D(2025, 12, 31)) == 0
    assert value_at(s, D(2026, 2, 1)) == -1000
    assert value_at(s, D(2026, 3, 1)) == -800


def test_net_worth_includes_liability(client: TestClient, session: Session) -> None:
    chk = make_account(client, "0001")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_csv(bank_line("01/05/2026", "ACME PAYROLL", "5000.00", "ACH_CREDIT", "5000.00")),
    )
    loan = client.post("/api/accounts", json={"name": "Car loan", "kind": "liability"}).json()["id"]
    session.add(AccountValuation(account_id=loan, as_of=D(2026, 1, 1), value_cents=-800000))
    session.commit()
    b = balances(session)
    by = {a.account_id: a for a in b.accounts}
    assert by[loan].source == "valuation" and by[loan].end_cents == -800000
    assert by[chk].end_cents == 500000
    assert dict(b.net_worth)[D(2026, 1, 5)] == -300000


# --- service over imported data ------------------------------------------------------


def _import(client: TestClient, name: str, data: bytes) -> None:
    [p] = preview(client, (name, data))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


@pytest.fixture
def accts(client: TestClient) -> dict[str, int]:
    chk = make_account(client, "0001")
    sav = make_account(client, "0002", kind="savings")
    card = make_account(client, "0009", kind="credit")
    ext = make_account(client, "8106", kind="external")
    _import(
        client,
        "Chase0001_Activity_a.csv",
        bank_csv(
            bank_line("01/05/2026", "ACME PAYROLL", "1000.00", "ACH_CREDIT", "1500.00"),
            bank_line(
                "01/20/2026",
                "Online Transfer to SAV ...0002 transaction#: 77 01/20",
                "-100.00",
                "ACCT_XFER",
                "1400.00",
            ),
            bank_line(
                "02/02/2026",
                "Online Transfer to CHK ...8106 transaction#: 88 02/02",
                "-40.00",
                "ACCT_XFER",
                "1360.00",
            ),
            bank_line("02/10/2026", "SOMETHING PENDING", "-7.00"),
        ),
    )
    _import(
        client,
        "Chase0002_Activity_a.csv",
        bank_csv(
            bank_line(
                "01/20/2026",
                "Online Transfer from CHK ...0001 transaction#: 77",
                "100.00",
                "ACCT_XFER",
                "300.00",
            )
        ),
    )
    _import(
        client,
        "Chase0009_Activity_a.csv",
        b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"
        b"01/10/2026,01/11/2026,FRESH MART,Groceries,Sale,-50.00,\r\n"
        b"02/01/2026,02/02/2026,STEAM,Shopping,Sale,-20.00,\r\n",
    )
    assert (
        client.patch(
            f"/api/accounts/{card}",
            json={"opening_balance_cents": -30000, "opening_balance_date": "2026-01-01"},
        ).status_code
        == 200
    )
    return {"chk": chk, "sav": sav, "card": card, "ext": ext}


def test_balances_all_time(session: Session, accts: dict[str, int]) -> None:
    b = balances(session)
    by = {a.account_id: a for a in b.accounts}
    assert accts["ext"] not in by
    chk, sav, card = by[accts["chk"]], by[accts["sav"]], by[accts["card"]]
    assert (chk.source, chk.opening_cents, chk.end_cents, chk.pending_cents) == (
        "bank",
        50000,
        136000,
        -700,
    )
    assert (sav.opening_cents, sav.end_cents) == (20000, 30000)
    assert (card.source, card.opening_cents, card.end_cents) == ("running", -30000, -37000)
    assert b.start == D(2026, 1, 5) and b.end == D(2026, 2, 2)
    # Net worth = Σ balances; the internal transfer moved money without changing it.
    nw = dict(b.net_worth)
    assert nw[b.end] == 136000 + 30000 - 37000
    assert nw[D(2026, 1, 20)] == 140000 + 30000 - 35000
    assert nw[D(2026, 1, 11)] == 150000 + 20000 - 35000
    [ext] = b.external
    assert (ext.account_id, ext.sent_cents, ext.received_cents) == (accts["ext"], -4000, 0)


def test_balances_range_carries_start_and_end(session: Session, accts: dict[str, int]) -> None:
    b = balances(session, start=D(2026, 1, 15), end=D(2026, 3, 31))
    chk = next(a for a in b.accounts if a.account_id == accts["chk"])
    assert chk.start_cents == 150000  # balance at the start of the range
    assert chk.points[0] == (D(2026, 1, 15), 150000)
    assert chk.points[-1] == (D(2026, 3, 31), 136000)
    assert [d for d, _ in chk.points] == [
        D(2026, 1, 15),
        D(2026, 1, 20),
        D(2026, 2, 2),
        D(2026, 3, 31),
    ]
    assert b.net_worth[0][0] == D(2026, 1, 15) and b.net_worth[-1][0] == D(2026, 3, 31)


def test_balances_before_any_data_use_pre_data_balance(
    session: Session, accts: dict[str, int]
) -> None:
    b = balances(session, start=D(2025, 12, 1), end=D(2025, 12, 31))
    by = {a.account_id: a for a in b.accounts}
    assert by[accts["chk"]].end_cents == 50000
    assert by[accts["card"]].end_cents == -30000
    assert dict(b.net_worth)[D(2025, 12, 31)] == 50000 + 20000 - 30000


def test_balances_account_filter(session: Session, accts: dict[str, int]) -> None:
    b = balances(session, account_id=accts["sav"])
    assert [a.account_id for a in b.accounts] == [accts["sav"]]
    assert b.net_worth[-1][1] == 30000
    assert b.external == []


def test_bank_first_day_split_across_imports_takes_the_chain_end() -> None:
    # Review: no previous day, and the newer file carries the day's earlier row. The end
    # of the day is the balance no other same-day row starts from.
    rows = [
        _row(D(2026, 1, 6), -500, 48500, 0, imp=1),
        _row(D(2026, 1, 6), -2000, 49000, 9, imp=2),
    ]
    s = daily_balances(rows)
    assert s.points == [(D(2026, 1, 6), 48500)]
    assert s.before_first == 51000
