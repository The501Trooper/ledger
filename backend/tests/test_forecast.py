"""Cash-flow forecast (FEAT-0009)."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.analytics.scope import load_group
from ledger.forecast import service
from tests.helpers import bank_csv, bank_line, commit, make_account, preview

TODAY = date(2026, 10, 3)


def _import(client: TestClient, name: str, *lines: str) -> None:
    [p] = preview(client, (name, bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def _with_balances(rows: list[tuple[date, str, str, str]], opening: float) -> list[str]:
    """Bank lines newest first, each carrying the running balance."""
    bal, out = opening, []
    for d, desc, amount, type_ in sorted(rows, key=lambda r: r[0]):
        bal += float(amount)
        out.append(bank_line(d.strftime("%m/%d/%Y"), desc, amount, type_, f"{bal:.2f}"))
    return list(reversed(out))


@pytest.fixture
def world(client: TestClient) -> dict[str, int]:
    """Joint = checking 0001. A monthly gas bill, a biweekly paycheck, a monthly allowance
    to checking 0003 (outside the group), weekly groceries at different stores, a pending
    charge."""
    j1, c1 = make_account(client, "0001"), make_account(client, "0003")
    rows: list[tuple[date, str, str, str]] = []
    for m in (6, 7, 8, 9):
        rows.append((date(2026, m, 7), "CITY GAS", "-90.00", "ACH_DEBIT"))
        rows.append(
            (
                date(2026, m, 1),
                f"Online Transfer to CHK ...0003 transaction#: {m} {m:02d}/01",
                "-300.00",
                "ACCT_XFER",
            )
        )
    d = date(2026, 6, 5)
    while d <= date(2026, 9, 30):
        rows.append((d, "ACME PAYROLL", "2000.00", "ACH_CREDIT"))
        d += timedelta(days=14)
    for i in range(13):  # weekly groceries, a different store each time (not recurring)
        rows.append(
            (
                date(2026, 7, 4) + timedelta(days=7 * i),
                f"STORE {chr(65 + i)}",
                "-45.00",
                "DEBIT_CARD",
            )
        )
    lines = _with_balances(rows, 1000.0)
    lines.insert(0, bank_line("10/02/2026", "COFFEE SHOP", "-12.00"))  # pending (no balance)
    _import(client, "Chase0001_Activity_a.csv", *lines)
    _import(
        client,
        "Chase0003_Activity_a.csv",
        *_with_balances(
            [
                (
                    date(2026, m, 1),
                    f"Online Transfer from CHK ...0001 transaction#: {m}",
                    "300.00",
                    "ACCT_XFER",
                )
                for m in (6, 7, 8, 9)
            ],
            0.0,
        ),
    )
    by = {s["name"]: s["id"] for s in client.get("/api/recurring").json()["series"]}
    for name in ("CITY GAS", "ACME PAYROLL"):
        client.post(f"/api/recurring/{by[name]}/state", json={"state": "confirmed"})
    g = client.post("/api/account-groups", json={"name": "Joint", "account_ids": [j1]}).json()
    return {"j1": j1, "c1": c1, "joint": g["id"], "gas": by["CITY GAS"], "pay": by["ACME PAYROLL"]}


def _forecast(session: Session, world: dict[str, int], days: int = 60) -> service.Forecast:
    g = load_group(session, world["joint"])
    assert g is not None
    return service.forecast(session, g.members, None, g.id, days, TODAY)


def _by_source(f: service.Forecast) -> dict[str, list[tuple[date, int]]]:
    out: dict[str, list[tuple[date, int]]] = {}
    for e in f.entries:
        out.setdefault(e.source, []).append((e.date, e.amount_cents))
    return {k: sorted(v) for k, v in out.items()}


def test_start_balance_matches_balances(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    f = _forecast(session, world)
    bal = client.get(
        "/api/analytics/balances", params={"group_id": world["joint"], "end": TODAY.isoformat()}
    ).json()
    assert f.start_balance_cents == bal["net_worth"][-1]["balance_cents"]
    assert (f.start_date, f.days) == (TODAY, 60)


def test_entries_per_source(session: Session, world: dict[str, int]) -> None:
    f = _forecast(session, world)
    got = _by_source(f)
    assert got["recurring"] == [(date(2026, 10, 7), -9000), (date(2026, 11, 7), -9000)]
    assert got["income"] == [
        (date(2026, 10, 9), 200000),
        (date(2026, 10, 23), 200000),
        (date(2026, 11, 6), 200000),
        (date(2026, 11, 20), 200000),
    ]
    # the allowance was due 1 Oct: overdue, so tomorrow (late), then monthly
    assert got["moved"] == [
        (date(2026, 10, 4), -30000),
        (date(2026, 11, 1), -30000),
        (date(2026, 12, 1), -30000),
    ]
    assert [e.late for e in f.entries if e.source == "moved"] == [True, False, False]
    assert got["pending"] == [(date(2026, 10, 4), -1200)]
    assert all(TODAY < e.date <= TODAY + timedelta(days=60) for e in f.entries)
    assert len({e.key for e in f.entries}) == len(f.entries)


def test_everyday_band_leaves_out_recurring_and_moved(
    session: Session, world: dict[str, int]
) -> None:
    f = _forecast(session, world)
    # groceries in the last 90 days (5 Jul .. 3 Oct): 12 x 45.00 = 540.00 / 90 days
    assert f.daily_spend_cents == -600


def test_everyday_band_averages_only_the_days_with_data(
    session: Session, world: dict[str, int]
) -> None:
    # BUG-0017: data starts 1 Jun; on 31 Jul that is 61 days, holding 4 grocery runs.
    g = load_group(session, world["joint"])
    assert g is not None
    f = service.forecast(session, g.members, None, g.id, 30, date(2026, 7, 31))
    assert f.band_days == 61
    assert f.daily_spend_cents == int(-18000 / 61)
    assert _forecast(session, world).band_days == 90


def test_single_account_projects_its_own_transfers_and_no_planned_items(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    # BUG-0017: checking 0001 alone still sends the allowance to 0003 every month.
    soon = (TODAY + timedelta(days=10)).isoformat()
    for gid in (None, world["joint"]):
        client.post(
            "/api/forecast/items", json={"group_id": gid, "date": soon, "amount_cents": -100}
        )
    f = service.forecast(session, None, world["j1"], None, 60, TODAY)
    got = _by_source(f)
    assert got["moved"] == [
        (date(2026, 10, 4), -30000),
        (date(2026, 11, 1), -30000),
        (date(2026, 12, 1), -30000),
    ]
    assert "planned" not in got
    assert "planned" in _by_source(service.forecast(session, None, None, None, 60, TODAY))


def test_ranges_follow_the_series(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    client.patch(f"/api/recurring/{world['gas']}", json={"min_cents": -14000, "max_cents": -6000})
    f = _forecast(session, world)
    gas = [e for e in f.entries if e.series_id == world["gas"]]
    assert {(e.amount_cents, e.min_cents, e.max_cents) for e in gas} == {(-10000, -14000, -6000)}
    pay = next(e for e in f.entries if e.series_id == world["pay"])
    assert pay.min_cents == pay.max_cents == pay.amount_cents


def test_all_accounts_projects_no_internal_transfers(
    session: Session, world: dict[str, int]
) -> None:
    f = service.forecast(session, None, None, None, 60, TODAY)
    assert "moved" not in _by_source(f)


def test_planned_items_and_api(client: TestClient, world: dict[str, int]) -> None:
    q = {"group_id": world["joint"]}
    soon = (date.today() + timedelta(days=20)).isoformat()  # stays clear of the 7-day expiry
    r = client.post(
        "/api/forecast/items",
        json={
            "group_id": world["joint"],
            "date": soon,
            "amount_cents": -50000,
            "note": "Property tax",
        },
    )
    assert r.status_code == 201, r.text
    old = client.post(
        "/api/forecast/items",
        json={"group_id": world["joint"], "date": "2020-01-01", "amount_cents": -1, "note": "old"},
    ).json()
    assert [i["note"] for i in client.get("/api/forecast/items", params=q).json()] == [
        "old",
        "Property tax",
    ]
    f = client.get("/api/forecast", params=q | {"days": 60}).json()
    assert (
        any(e["source"] == "planned" and e["amount_cents"] == -50000 for e in f["entries"])
        or f["start_date"] > soon
    )
    # items more than 7 days past are removed when a forecast is read
    assert all(i["id"] != old["id"] for i in client.get("/api/forecast/items", params=q).json())
    assert client.get("/api/forecast", params=q | {"days": 45}).status_code == 422
    both = {"group_id": world["joint"], "account_id": world["j1"]}
    assert client.get("/api/forecast", params=both).status_code == 422
    assert client.delete(f"/api/forecast/items/{r.json()['id']}").status_code == 204


def test_warning_level_round_trip(client: TestClient, world: dict[str, int]) -> None:
    r = client.patch(
        f"/api/account-groups/{world['joint']}", json={"forecast_warning_cents": 50000}
    )
    assert r.json()["forecast_warning_cents"] == 50000
    f = client.get("/api/forecast", params={"group_id": world["joint"]}).json()
    assert f["warning_cents"] == 50000


def test_a_pending_charge_is_not_counted_again_as_its_bill(
    client: TestClient, session: Session, world: dict[str, int]
) -> None:
    # Review: the pending gas charge and its due occurrence were both projected.
    _import(
        client,
        "Chase0001_Activity_b.csv",
        bank_line("10/02/2026", "CITY GAS", "-90.00", "ACH_DEBIT"),
    )
    f = _forecast(session, world)
    assert [d for d, _ in _by_source(f)["recurring"]] == [
        date(2026, 11, 7)
    ]  # 7 Oct is the pending one


def test_month_end_bills_keep_their_day() -> None:
    # Review: a bill on the 31st drifted to the 28th after February.
    got = service.schedule(
        date(2026, 2, 28), "monthly", None, date(2026, 2, 1), date(2026, 5, 31), anchor_day=31
    )
    assert [d for d, _ in got] == [
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
        date(2026, 5, 31),
    ]


# --- loan payments stay a cash outflow (FEAT-0018 review) --------------------------------

LOAN_KEY = "example cu transfer"
LOAN_DESC = "EXAMPLE CU TRANSFER TEST BORROWER"


def _loan(client: TestClient, key: str | None) -> int:
    res = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    )
    assert res.status_code == 201, res.text
    acct = int(res.json()["id"])
    if key is not None:
        _set_key(client, acct, key)
    return acct


def _set_key(client: TestClient, acct: int, key: str) -> None:
    res = client.patch(f"/api/accounts/{acct}", json={"payment_match_key": key})
    assert res.status_code == 200, res.text


def _payments(months: range) -> list[str]:
    return _with_balances(
        [(date(2026, m, 5), LOAN_DESC, "-300.00", "ACH_DEBIT") for m in months], 5000.0
    )


def _loan_series(client: TestClient) -> dict:  # type: ignore[type-arg]
    [s] = [s for s in client.get("/api/recurring").json()["series"] if s["name"] == LOAN_DESC]
    return s  # type: ignore[no-any-return]


def _loan_entries(f: service.Forecast) -> list[tuple[date, int, str]]:
    return [(e.date, e.amount_cents, e.source) for e in f.entries if e.amount_cents == -30000]


def test_linked_loan_payments_keep_their_series_advancing(
    client: TestClient, session: Session
) -> None:
    chk = make_account(client, "0001")
    loan = _loan(client, None)
    _import(client, "Chase0001_Activity_a.csv", *_payments(range(3, 10)))  # Mar..Sep
    s = _loan_series(client)
    assert (s["count"], s["last_date"]) == (7, "2026-09-05")
    client.post(f"/api/recurring/{s['id']}/state", json={"state": "confirmed"})
    _set_key(client, loan, LOAN_KEY)  # the seven payments link to the loan
    _import(client, "Chase0001_Activity_b.csv", *_payments(range(3, 11)))  # + 5 Oct
    s2 = _loan_series(client)
    assert (s2["id"], s2["state"], s2["count"]) == (s["id"], "confirmed", 8)
    assert (s2["last_date"], s2["next_expected_date"]) == ("2026-10-05", "2026-11-05")
    assert not s2["ended"] and s2["late_days"] is None and not s2["missed"]
    today = date(2026, 10, 6)
    # One account is a group of one (BUG-0017): the payment is money moved out, once.
    for account_id, source in ((None, "recurring"), (chk, "moved")):
        f = service.forecast(session, None, account_id, None, 60, today)
        assert _loan_entries(f) == [
            (date(2026, 11, 5), -30000, source),
            (date(2026, 12, 5), -30000, source),
        ]
    # still a transfer: never spending
    summary = client.get("/api/analytics/summary").json()
    assert summary["spending_cents"] == 0


def test_loan_keyed_before_detection_is_detected_and_forecast(
    client: TestClient, session: Session
) -> None:
    chk = make_account(client, "0001")
    _loan(client, LOAN_KEY)
    _import(client, "Chase0001_Activity_a.csv", *_payments(range(3, 10)))
    s = _loan_series(client)
    assert s["count"] == 7
    client.post(f"/api/recurring/{s['id']}/state", json={"state": "confirmed"})
    today = date(2026, 9, 20)
    for account_id, source in ((None, "recurring"), (chk, "moved")):
        f = service.forecast(session, None, account_id, None, 30, today)
        assert _loan_entries(f) == [(date(2026, 10, 5), -30000, source)]


def test_group_scope_schedules_a_loan_payment_once(client: TestClient, session: Session) -> None:
    chk = make_account(client, "0001")
    _loan(client, LOAN_KEY)
    _import(client, "Chase0001_Activity_a.csv", *_payments(range(3, 10)))
    s = _loan_series(client)
    client.post(f"/api/recurring/{s['id']}/state", json={"state": "confirmed"})
    g = client.post("/api/account-groups", json={"name": "Mine", "account_ids": [chk]}).json()
    scope = load_group(session, g["id"])
    assert scope is not None
    f = service.forecast(session, scope.members, None, scope.id, 30, date(2026, 9, 20))
    assert _loan_entries(f) == [(date(2026, 10, 5), -30000, "moved")]
