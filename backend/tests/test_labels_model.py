"""M3 schema: labeling tables, seeds, and the normalized-key refresh."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ledger.config import Settings
from ledger.labels.keys import refresh_if_stale
from ledger.main import create_app
from ledger.models import AppSetting, Category, CategoryGroup, Payee, Rule, Transaction
from ledger.normalize import NORMALIZER_VERSION
from tests.helpers import bank_csv, bank_line, commit, make_account, preview


def _import(client: TestClient, *lines: str) -> None:
    [p] = preview(client, ("Chase0001_Activity_a.csv", bank_csv(*lines)))
    [r] = commit(client, (p["token"], None))
    assert r["ok"], r


def test_seeded_categories(session: Session) -> None:
    rows = session.execute(
        select(CategoryGroup.name, CategoryGroup.kind, Category.name).join(
            Category, Category.group_id == CategoryGroup.id
        )
    ).all()
    names = {(g, c) for g, _, c in rows}
    assert ("Income", "Paycheck") in names
    assert ("Food", "Groceries") in names
    assert ("Fees", "Fees") in names
    assert {k for g, k, _ in rows if g == "Income"} == {"income"}
    assert len(rows) == 18


def test_seeded_rules_point_at_categories(session: Session) -> None:
    rules = session.scalars(select(Rule).order_by(Rule.priority)).all()
    assert [r.name for r in rules] == ["Payroll", "Interest", "Monthly service fee", "Bank fees"]
    paycheck = session.scalar(select(Category).where(Category.name == "Paycheck"))
    assert paycheck is not None and rules[0].set_category_id == paycheck.id
    assert rules[0].bank_type == "ACH_CREDIT"
    assert all(r.enabled for r in rules)


def test_label_state_is_checked(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    _import(client, bank_line("03/02/2026", "FRESH MART", "-5.00", balance="1.00"))
    with pytest.raises(IntegrityError):
        session.execute(update(Transaction).values(label_state="bogus"))
        session.flush()


def test_deleting_payee_clears_rows(client: TestClient, session: Session) -> None:
    make_account(client, "0001")
    _import(client, bank_line("03/02/2026", "FRESH MART", "-5.00", balance="1.00"))
    payee = Payee(name="Fresh Mart")
    session.add(payee)
    session.flush()
    session.execute(update(Transaction).values(payee_id=payee.id))
    session.delete(payee)
    session.commit()
    assert session.scalar(select(Transaction.payee_id)) is None


def test_stale_normalizer_version_recomputes_keys(client: TestClient, settings: Settings) -> None:
    make_account(client, "0001")
    _import(
        client,
        bank_line(
            "03/02/2026", "STEAMGAMES.COM 4259522 425-8899642 WA 08/15", "-5.00", balance="1"
        ),
    )
    app = client.app
    with app.state.sessionmaker() as s:  # type: ignore[attr-defined]
        s.execute(update(Transaction).values(normalized_key="WA"))
        s.execute(text("UPDATE app_settings SET value='1' WHERE key='normalizer_version'"))
        s.commit()
    fresh = create_app(settings)
    with fresh.state.sessionmaker() as s:
        assert s.scalar(select(Transaction.normalized_key)) == "STEAMGAMES"
        assert s.get(AppSetting, "normalizer_version").value == str(NORMALIZER_VERSION)  # type: ignore[union-attr]
        assert refresh_if_stale(s) == 0


def test_startup_applies_rules_to_existing_rows(client: TestClient, settings: Settings) -> None:
    make_account(client, "0001")
    _import(client, bank_line("03/31/2026", "INTEREST PAYMENT", "0.12", "MISC_CREDIT", "1.00"))
    with client.app.state.sessionmaker() as s:  # type: ignore[attr-defined]
        s.execute(update(Transaction).values(label_state="unprocessed", category_id=None))
        s.commit()
    fresh = create_app(settings)
    with fresh.state.sessionmaker() as s:
        assert s.scalar(select(Transaction.label_state)) == "auto"


def test_normalizer_bump_renormalizes_loan_match_keys(session: Session) -> None:
    from ledger.models import Account

    loan = Account(name="Car loan", kind="liability", payment_match_key=" example  cu ")
    session.add(loan)
    setting = session.get(AppSetting, "normalizer_version")
    if setting is None:
        session.add(AppSetting(key="normalizer_version", value="1"))
    else:
        setting.value = "1"
    session.commit()
    refresh_if_stale(session)
    session.refresh(loan)
    assert loan.payment_match_key == "EXAMPLE CU"
