"""Editing recurring series, items added by hand, and income kept apart (FEAT-0009)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from ledger.recurring import service
from tests.helpers import bank_csv, bank_line, commit, make_account, preview

CARD_HEADER = b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\r\n"


def _import(client: TestClient, name: str, data: bytes) -> None:
    [p] = preview(client, (name, data))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


@pytest.fixture
def series(client: TestClient) -> dict[str, int]:
    """A variable gas bill (monthly, card) and a monthly paycheck (checking)."""
    card = make_account(client, "0009", kind="credit")
    chk = make_account(client, "0001")
    gas = [
        ("01/07/2026", "-80.00"),
        ("02/07/2026", "-92.00"),
        ("03/07/2026", "-85.00"),
        ("04/07/2026", "-95.00"),
    ]
    _import(
        client,
        "Chase0009_Activity_a.csv",
        CARD_HEADER + b"".join(f"{d},{d},CITY GAS,Bills,Sale,{a},\r\n".encode() for d, a in gas),
    )
    lines, bal = [], 1000.0
    for m in (1, 2, 3, 4):
        bal += 3000
        lines.append(
            bank_line(f"{m:02d}/20/2026", "ACME PAYROLL", "3000.00", "ACH_CREDIT", f"{bal:.2f}")
        )
    _import(client, "Chase0001_Activity_a.csv", bank_csv(*reversed(lines)))
    by = {s["name"]: s for s in client.get("/api/recurring").json()["series"]}
    return {"gas": by["CITY GAS"]["id"], "pay": by["ACME PAYROLL"]["id"], "card": card, "chk": chk}


def _get(client: TestClient, sid: int) -> dict:  # type: ignore[type-arg]
    return client.get(f"/api/recurring/{sid}").json()["series"]  # type: ignore[no-any-return]


def test_detected_variable_bill_reports_its_range_and_kind(
    client: TestClient, series: dict[str, int]
) -> None:
    gas, pay = _get(client, series["gas"]), _get(client, series["pay"])
    assert (gas["kind"], gas["min_cents"], gas["max_cents"]) == ("charge", -9500, -8000)
    assert (pay["kind"], pay["min_cents"], pay["max_cents"]) == ("income", 300000, 300000)
    assert gas["source"] == "detected" and not gas["overridden"]


def test_edits_survive_redetection_and_reset_restores(
    client: TestClient, session: Session, series: dict[str, int]
) -> None:
    sid = series["gas"]
    r = client.patch(
        f"/api/recurring/{sid}",
        json={
            "min_cents": -15000,
            "max_cents": -7000,
            "cadence": "monthly",
            "next_date": "2026-05-09",
        },
    )
    assert r.status_code == 200, r.text
    v = r.json()
    assert (v["min_cents"], v["max_cents"], v["expected_cents"]) == (
        -15000,
        -7000,
        -11000,
    )  # midpoint
    assert (v["next_expected_date"], v["overridden"]) == ("2026-05-09", True)
    service.detect_all(session)
    session.commit()
    assert _get(client, sid)["min_cents"] == -15000  # kept
    exact = client.patch(
        f"/api/recurring/{sid}", json={"min_cents": None, "max_cents": None, "amount_cents": -9000}
    )
    assert (
        exact.json()["min_cents"],
        exact.json()["max_cents"],
        exact.json()["expected_cents"],
    ) == (-9000, -9000, -9000)
    back = client.post(f"/api/recurring/{sid}/reset").json()
    assert (back["overridden"], back["expected_cents"], back["detected_cents"]) == (
        False,
        -9500,
        -9500,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"min_cents": -100},
        {"min_cents": -100, "max_cents": 100},
        {"amount_cents": 0},
        {"cadence": "daily"},
    ],
)
def test_edit_validation(
    client: TestClient, series: dict[str, int], body: dict[str, object]
) -> None:
    assert client.patch(f"/api/recurring/{series['gas']}", json=body).status_code == 422


def test_manual_items(client: TestClient, series: dict[str, int]) -> None:
    body = {
        "name": "Allowance",
        "account_id": series["chk"],
        "amount_cents": -10000,
        "cadence": "semimonthly",
        "next_date": "2026-05-01",
    }
    r = client.post("/api/recurring", json=body)
    assert r.status_code == 201, r.text
    m = r.json()
    assert (m["source"], m["state"], m["name"], m["account_id"], m["kind"]) == (
        "manual",
        "confirmed",
        "Allowance",
        series["chk"],
        "charge",
    )
    assert (m["min_cents"], m["max_cents"]) == (-10000, -10000)
    ranged = client.post(
        "/api/recurring",
        json=body | {"name": "Water", "amount_cents": None, "min_cents": -4000, "max_cents": -9000},
    )
    assert (
        ranged.json()["min_cents"],
        ranged.json()["max_cents"],
        ranged.json()["expected_cents"],
    ) == (-9000, -4000, -6500)
    assert client.post("/api/recurring", json=body | {"account_id": 999}).status_code == 404
    assert (
        client.delete(f"/api/recurring/{series['gas']}").status_code == 409
    )  # detected: dismiss instead
    assert client.delete(f"/api/recurring/{m['id']}").status_code == 204


def test_income_is_kept_out_of_the_charge_totals(
    client: TestClient, series: dict[str, int]
) -> None:
    for sid in (series["gas"], series["pay"]):
        client.post(f"/api/recurring/{sid}/state", json={"state": "confirmed"})
    lst = client.get("/api/recurring").json()
    assert lst["confirmed_monthly_cents"] == -9500  # the gas bill only (latest charge)
    assert lst["confirmed_income_monthly_cents"] == 300000


def test_manual_items_move_forward_and_are_never_late(
    client: TestClient, series: dict[str, int]
) -> None:
    # Review: a hand-added item stayed on its first date, read late, then ended.
    body = {
        "name": "Rent",
        "account_id": series["chk"],
        "amount_cents": -150000,
        "cadence": "monthly",
        "next_date": "2026-01-01",
    }
    m = client.post("/api/recurring", json=body).json()
    # the checking account's data runs to 20 Apr: the next rent is 1 May
    assert (m["next_expected_date"], m["late_days"], m["missed"], m["ended"]) == (
        "2026-05-01",
        None,
        False,
        False,
    )


def test_a_next_date_edit_gives_way_once_the_charge_arrives(
    client: TestClient, session: Session, series: dict[str, int]
) -> None:
    # Review: an edited next date stuck after the real charge came, reading late.
    client.patch(
        f"/api/recurring/{series['gas']}", json={"next_date": "2026-03-07"}
    )  # before the last charge (7 Apr)
    v = _get(client, series["gas"])
    assert (v["next_expected_date"], v["late_days"]) == ("2026-05-07", None)


def test_typical_amount_must_sit_in_the_range(client: TestClient, series: dict[str, int]) -> None:
    r = client.patch(
        f"/api/recurring/{series['gas']}",
        json={"min_cents": -1000, "max_cents": -2000, "amount_cents": -5000},
    )
    assert r.status_code == 422
