"""Recurring series over imported data (spec §7, plan M7 rulings 1, 5–7)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.labels import service as labels
from ledger.models import Payee, RecurringSeries, Transaction
from ledger.recurring import service
from tests.helpers import add_rows, bank_csv, bank_line, commit, make_account, preview

CARD_HEADER = b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"


def _card(*rows: tuple[str, str, str]) -> bytes:
    return CARD_HEADER + b"".join(
        f"{d},{d},{desc},Shopping,Sale,{amt},\r\n".encode() for d, desc, amt in rows
    )


def _import(client: TestClient, name: str, data: bytes) -> dict:  # type: ignore[type-arg]
    [p] = preview(client, (name, data))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r
    return r["import"]  # type: ignore[no-any-return]


def _monthly(
    desc: str, amount: str, months: list[int], day: int = 7, year: int = 2026
) -> list[tuple[str, str, str]]:
    return [(f"{m:02d}/{day:02d}/{year}", desc, amount) for m in months]


def _names(session: Session) -> dict[str, tuple[str, str, int]]:
    return {s.name: (s.cadence, s.state, s.count) for s in service.list_series(session).series}


@pytest.fixture
def card(client: TestClient) -> int:
    return make_account(client, "0009", kind="credit")


def test_import_detects_charges_and_income_and_ignores_transfers(
    client: TestClient, session: Session, card: int
) -> None:
    make_account(client, "0001")
    make_account(client, "0002", kind="savings")
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3, 4]),
            *_monthly("REFUND CO", "15.49", [1, 2, 3, 4], day=9),  # income (FEAT-0009)
        ),
    )
    out = [
        bank_line(
            f"{m:02d}/03/2026",
            f"Online Transfer to SAV ...0002 transaction#: {70 + m} {m:02d}/03",
            "-100.00",
            "ACCT_XFER",
            "900.00",
        )
        for m in (1, 2, 3, 4)
    ]
    _import(client, "Chase0001_Activity_a.csv", bank_csv(*out))
    ins = [
        bank_line(
            f"{m:02d}/03/2026",
            f"Online Transfer from CHK ...0001 transaction#: {70 + m}",
            "100.00",
            "ACCT_XFER",
            "100.00",
        )
        for m in (1, 2, 3, 4)
    ]
    _import(client, "Chase0002_Activity_a.csv", bank_csv(*ins))
    assert _names(session) == {
        "STREAMFLIX": ("monthly", "detected", 4),
        "REFUND": ("monthly", "detected", 4),  # the normalized merchant key
    }


def test_dismissed_is_never_resuggested_and_confirmed_survives(
    client: TestClient, session: Session, card: int
) -> None:
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3]),
            *_monthly("GYMCO", "-40.00", [1, 2, 3], day=12),
        ),
    )
    by = {s.name: s.id for s in service.list_series(session).series}
    service.set_state(session, by["STREAMFLIX"], "dismissed")
    service.set_state(session, by["GYMCO"], "confirmed")
    _import(
        client,
        "Chase0009_Activity_b.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [4, 5]), *_monthly("GYMCO", "-40.00", [4, 5], day=12)
        ),
    )
    assert _names(session) == {
        "STREAMFLIX": ("monthly", "dismissed", 5),
        "GYMCO": ("monthly", "confirmed", 5),
    }
    assert service.detect_all(session).created == 0


def test_stale_detected_series_is_removed_but_confirmed_kept(
    client: TestClient, session: Session, card: int
) -> None:
    imp = _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3]),
            *_monthly("GYMCO", "-40.00", [1, 2, 3], day=12),
        ),
    )
    by = {s.name: s.id for s in service.list_series(session).series}
    service.set_state(session, by["GYMCO"], "confirmed")
    assert client.delete(f"/api/imports/{imp['id']}").status_code == 204
    session.expire_all()
    service.detect_all(session)
    names = _names(session)
    assert "STREAMFLIX" not in names
    assert names["GYMCO"][:2] == ("monthly", "confirmed")


def test_payee_groups_two_merchant_keys(client: TestClient, session: Session, card: int) -> None:
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 3]),
            *_monthly("STREAMFLIX.COM HELP", "-15.49", [2, 4]),
        ),
    )
    assert _names(session) == {}
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    ids = list(session.scalars(select(Transaction.id)))
    labels.label(session, ids, payee_id=p.id)
    session.commit()
    service.detect_all(session)
    assert _names(session) == {"Streamflix": ("monthly", "detected", 4)}


def test_late_missed_and_totals(client: TestClient, session: Session, card: int) -> None:
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3]),
            *_monthly("GYMCO", "-40.00", [1, 2, 3, 4, 5], day=2),
            ("05/20/2026", "CORNER STORE", "-3.00"),  # the data horizon: 05-20
        ),
    )
    lst = service.list_series(session)
    by = {s.name: s for s in lst.series}
    stream, gym = by["STREAMFLIX"], by["GYMCO"]
    assert stream.next_expected_date == date(2026, 4, 7)
    assert stream.missed and stream.late_days == 43
    assert gym.late_days is None and not gym.missed
    assert gym.annual_cents == -48000 and gym.monthly_cents == -4000
    assert (lst.confirmed_annual_cents, lst.late_count) == (0, 1)
    service.set_state(session, gym.id, "confirmed")
    lst = service.list_series(session)
    assert (lst.confirmed_monthly_cents, lst.confirmed_annual_cents) == (-4000, -48000)
    with pytest.raises(service.RecurringError):
        service.set_state(session, gym.id, "bogus")


def test_redetect_drops_members_the_series_no_longer_has(
    client: TestClient, session: Session, card: int
) -> None:
    # Review: relabeling the two oldest charges with a payee moves them out of the series.
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3, 4, 5, 6])),
    )
    [s] = service.list_series(session).series
    service.set_state(session, s.id, "confirmed")
    p = Payee(name="Other")
    session.add(p)
    session.flush()
    oldest = list(
        session.scalars(select(Transaction.id).order_by(Transaction.posted_date).limit(2))
    )
    labels.label(session, oldest, payee_id=p.id)
    session.commit()
    service.detect_all(session)
    [s] = service.list_series(session).series
    assert (s.state, s.count, s.first_date) == ("confirmed", 4, date(2026, 3, 7))


def test_series_absorbed_by_a_merge_is_ended_and_out_of_totals(
    client: TestClient, session: Session, card: int
) -> None:
    # Review: two confirmed series merged under one payee; the empty one must not linger.
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3]),
            *_monthly("STREAMFLIX.COM HELP", "-15.49", [4, 5, 6]),
            ("07/10/2026", "CORNER STORE", "-3.00"),  # horizon: 07-10
        ),
    )
    for s in service.list_series(session).series:
        service.set_state(session, s.id, "confirmed")
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    ids = list(
        session.scalars(
            select(Transaction.id).where(Transaction.normalized_key.like("STREAMFLIX%"))
        )
    )
    labels.label(session, ids, payee_id=p.id)
    session.commit()
    service.detect_all(session)
    lst = service.list_series(session)
    # BUG-0008: the emptied series hands its state to the one that absorbed its charges
    # and goes away, instead of lingering as an "ended" ghost.
    assert [(s.name, s.count, s.state) for s in lst.series] == [("Streamflix", 6, "confirmed")]
    assert lst.confirmed_annual_cents == -1549 * 12


def test_detection_scales_on_a_long_dense_history() -> None:
    # Review: 2,000 rows from one merchant took ~10 s; detection runs on every import.
    import random
    import time
    from datetime import timedelta

    from ledger.recurring.detect import Occ, find_series

    rnd = random.Random(3)
    d = date(2016, 1, 1)
    occs = []
    for i in range(2000):
        d += timedelta(days=rnd.randint(0, 3))
        occs.append(Occ(i, d, -rnd.randint(300, 9000)))
    t = time.perf_counter()
    find_series(occs)
    assert time.perf_counter() - t < 1.5


def test_relabeling_redetects_on_the_next_read(
    client: TestClient, session: Session, card: int
) -> None:
    # BUG-0008: group keys change on relabel, but detection waited for the next import.
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 3]),
            *_monthly("STREAMFLIX.COM HELP", "-15.49", [2, 4]),
        ),
    )
    assert client.get("/api/recurring").json()["series"] == []
    payee = client.post("/api/payees", json={"name": "Streamflix"}).json()["id"]
    ids = [t["id"] for t in client.get("/api/transactions").json()["items"]]
    assert client.post("/api/labels", json={"ids": ids, "payee_id": payee}).status_code == 200
    [s] = client.get("/api/recurring").json()["series"]
    assert (s["name"], s["count"]) == ("Streamflix", 4)


def test_stale_flag_survives_a_failed_refresh(
    client: TestClient, session: Session, card: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review: the flag was cleared before the re-detect was saved, so a failure lost it.
    _import(client, "Chase0009_Activity_a.csv", _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3])))
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    labels.label(session, list(session.scalars(select(Transaction.id))), payee_id=p.id)
    session.commit()
    real = service.detect_all
    calls = {"n": 0}

    def flaky(s):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        return real(s)

    monkeypatch.setattr(service, "detect_all", flaky)
    with pytest.raises(RuntimeError):
        service.refresh_if_stale(session)
    session.rollback()
    service.refresh_if_stale(session)  # retried, not lost
    assert [s.name for s in service.list_series(session).series] == ["Streamflix"]


def test_relabel_marks_stale_only_once_committed(
    session: Session, client: TestClient, card: int
) -> None:
    # Review: a stale mark before commit let a concurrent read re-detect the old labels.
    _import(client, "Chase0009_Activity_a.csv", _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3])))
    service.refresh_if_stale(session)
    assert not service.is_stale()
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    labels.label(session, list(session.scalars(select(Transaction.id))), payee_id=p.id)
    assert not service.is_stale()  # not yet committed
    session.rollback()
    assert not service.is_stale()  # rolled back: nothing changed
    labels.label(session, list(session.scalars(select(Transaction.id))), payee_id=None)
    session.commit()
    assert service.is_stale()


def test_merge_keeps_a_confirmation_over_a_dismissal(
    client: TestClient, session: Session, card: int
) -> None:
    # Review: a confirmed series folded into a dismissed one silently lost the confirmation.
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("STREAMFLIX", "-15.49", [1, 2, 3]),
            *_monthly("STREAMFLIX.COM HELP", "-15.49", [4, 5, 6, 7]),
            ("07/10/2026", "CORNER STORE", "-3.00"),
        ),
    )
    by = {s.name: s.id for s in service.list_series(session).series}
    service.set_state(session, by["STREAMFLIX"], "confirmed")
    service.set_state(session, by["STREAMFLIX HELP"], "dismissed")
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    ids = list(
        session.scalars(
            select(Transaction.id).where(Transaction.normalized_key.like("STREAMFLIX%"))
        )
    )
    labels.label(session, ids, payee_id=p.id)
    session.commit()
    service.detect_all(session)
    session.commit()
    assert [(s.name, s.state) for s in service.list_series(session).series] == [
        ("Streamflix", "confirmed")
    ]


def _relabel_streamflix(client: TestClient, session: Session) -> int:
    _import(client, "Chase0009_Activity_a.csv", _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3])))
    sid = service.list_series(session).series[0].id
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    labels.label(session, list(session.scalars(select(Transaction.id))), payee_id=p.id)
    session.commit()
    assert service.is_stale()
    return sid


@pytest.mark.parametrize("reader", ["detail", "state", "grid"])
def test_every_series_reader_refreshes_first(
    client: TestClient, session: Session, card: int, reader: str
) -> None:
    # BUG-0014: only the list refreshed; a deep link right after relabelling was stale.
    # A stale reader still shows the merchant-keyed series ("STREAMFLIX"); refreshed, it
    # is re-keyed to the payee in place (BUG-0015: assert what the user sees).
    sid = _relabel_streamflix(client, session)
    if reader == "detail":
        got = client.get(f"/api/recurring/{sid}").json()["series"]
    elif reader == "state":
        got = client.post(f"/api/recurring/{sid}/state", json={"state": "confirmed"}).json()
    else:
        page = client.get("/api/transactions", params={"recurring_series_id": sid}).json()
        assert len(page["items"]) == 3
        assert not service.is_stale()  # the Grid read itself refreshed (the next call would too)
        got = client.get(f"/api/recurring/{sid}").json()["series"]
    assert (got["name"], got["payee_id"]) == ("Streamflix", session.scalar(select(Payee.id)))
    assert not service.is_stale()


def test_a_redetect_in_the_same_session_consumes_the_stale_mark(
    client: TestClient, session: Session, card: int
) -> None:
    # BUG-0014: import commit and startup apply rules (marking stale) and then re-detect
    # anyway, so the next list read re-detected a second time.
    _import(client, "Chase0009_Activity_a.csv", _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3])))
    p = Payee(name="Streamflix")
    session.add(p)
    session.flush()
    labels.label(session, list(session.scalars(select(Transaction.id))), payee_id=p.id)
    service.detect_all(session)
    session.commit()
    assert not service.is_stale()


def test_charges_and_refunds_of_one_merchant_never_mix(
    client: TestClient, session: Session, card: int
) -> None:
    # FEAT-0009: income detection runs apart from charges, so a merchant with monthly
    # charges and monthly refunds gets two series, never one mixed one.
    _import(
        client,
        "Chase0009_Activity_a.csv",
        _card(
            *_monthly("GYMCO", "-40.00", [1, 2, 3, 4]),
            *_monthly("GYMCO", "40.00", [1, 2, 3, 4], day=20),
        ),
    )
    got = sorted((s.expected_cents, s.count) for s in service.list_series(session).series)
    assert got == [(-4000, 4), (4000, 4)]


def test_semimonthly_income_stores_its_two_days(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    lines = []
    bal = 1000.0
    for m in range(3, 9):
        for d in (1, 15):
            bal += 2500
            lines.append(
                bank_line(
                    f"{m:02d}/{d:02d}/2026", "ACME PAYROLL", "2500.00", "ACH_CREDIT", f"{bal:.2f}"
                )
            )
    _import(client, "Chase0001_Activity_a.csv", bank_csv(*reversed(lines)))
    [s] = session.scalars(select(RecurringSeries)).all()
    assert (s.cadence, s.anchor_days, s.next_expected_date) == (
        "semimonthly",
        "1,15",
        date(2026, 9, 1),
    )


def test_detection_never_touches_manual_items(
    client: TestClient, session: Session, card: int
) -> None:
    manual = RecurringSeries(
        source="manual",
        name="Allowance",
        account_id=card,
        cadence="monthly",
        expected_amount_cents=-10000,
        first_date=date(2026, 1, 1),
        last_date=date(2026, 1, 1),
        next_expected_date=date(2026, 11, 1),
        state="confirmed",
    )
    session.add(manual)
    session.commit()
    _import(client, "Chase0009_Activity_a.csv", _card(*_monthly("STREAMFLIX", "-15.49", [1, 2, 3])))
    service.detect_all(session)
    session.commit()
    session.refresh(manual)
    assert (manual.source, manual.expected_amount_cents, manual.next_expected_date) == (
        "manual",
        -10000,
        date(2026, 11, 1),
    )


def test_recurring_ignores_loan_rows(client: TestClient, session: Session) -> None:
    loan = client.post(
        "/api/accounts", json={"last4": None, "name": "Car loan", "kind": "liability"}
    ).json()["id"]
    add_rows(
        session,
        loan,
        [(date(2026, m, 5), "Payment", 30000) for m in range(1, 13)],
        key="PAYMENT",
    )
    service.detect_all(session)
    session.commit()
    assert _names(session) == {}
