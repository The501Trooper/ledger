from datetime import date

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ledger.config import Settings
from ledger.db import Base
from ledger.models import (
    Account,
    AccountGroup,
    AccountValuation,
    Budget,
    Category,
    CategoryGroup,
    ForecastItem,
    Import,
    RecurringSeries,
    Transaction,
    TransactionLoanParts,
    Transfer,
)


def test_migrations_match_models(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_health_reports_schema_version(client: TestClient) -> None:
    assert client.get("/api/health").json()["schema_version"] == "0015"


def test_roundtrip_account_import_transaction(session: Session) -> None:
    acct = Account(last4="0001", name="Test checking", kind="checking")
    session.add(acct)
    session.flush()
    imp = Import(
        account_id=acct.id,
        original_filename="f.csv",
        stored_path="uploads/f.csv",
        sha256="a" * 64,
        parser="chase_bank",
        min_date=date(2026, 3, 1),
        max_date=date(2026, 3, 5),
        rows_total=1,
        rows_new=1,
    )
    session.add(imp)
    session.flush()
    txn = Transaction(
        account_id=acct.id,
        import_id=imp.id,
        posted_date=date(2026, 3, 1),
        raw_description="CHECK 101",
        amount_cents=-10000,
        status="posted",
        dedupe_key="2026-03-01|-10000|CHECK 101",
        normalized_key="CHECK",
        row_index=0,
    )
    session.add(txn)
    session.commit()
    got = session.get(Transaction, txn.id)
    assert got is not None
    assert got.amount_cents == -10000
    assert got.pending_unmatched is False
    assert imp.warnings == []
    assert acct.is_tracked is True


def _txn(session: Session, amount: int) -> Transaction:
    acct = Account(last4=f"{abs(amount) % 10000:04d}", name="A", kind="checking")
    session.add(acct)
    session.flush()
    imp = Import(
        account_id=acct.id,
        original_filename="f.csv",
        stored_path="u/f.csv",
        sha256=f"{abs(amount):064d}",
        parser="chase_bank",
    )
    session.add(imp)
    session.flush()
    t = Transaction(
        account_id=acct.id,
        import_id=imp.id,
        posted_date=date(2026, 3, 1),
        raw_description="X",
        amount_cents=amount,
        dedupe_key="k",
        normalized_key="X",
    )
    session.add(t)
    session.flush()
    return t


def test_one_sided_external_transfer_roundtrip(session: Session) -> None:
    t = _txn(session, -5000)
    ext = Account(last4="8106", name="Ext", kind="external", is_tracked=False)
    session.add(ext)
    session.flush()
    tr = Transfer(from_txn_id=t.id, external_account_id=ext.id, method="external")
    session.add(tr)
    session.commit()
    assert tr.to_txn_id is None and tr.bank_ref is None
    assert t.not_transfer is False and t.transfer_manual is False


def test_transfer_needs_a_side(session: Session) -> None:
    session.add(Transfer(method="manual"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_txn_in_at_most_one_transfer(session: Session) -> None:
    t = _txn(session, -5000)
    session.add_all(
        [Transfer(from_txn_id=t.id, method="manual"), Transfer(from_txn_id=t.id, method="manual")]
    )
    with pytest.raises(IntegrityError):
        session.commit()


def test_budget_scope_uniqueness(session: Session) -> None:
    # FEAT-0016: one budget per (scope, target, month); NULL scopes must still collide.
    g = AccountGroup(name="Joint", is_default=True, sort=0)
    grp = CategoryGroup(name="Bills", kind="expense", sort=9)
    session.add_all([g, grp])
    session.flush()
    cat = Category(group_id=grp.id, name="Power", sort=0)
    session.add(cat)
    session.flush()
    session.add_all(
        [
            Budget(category_id=cat.id, month="2026-01", amount_cents=1),
            Budget(category_id=cat.id, month="2026-01", amount_cents=2, group_id=g.id),
        ]
    )
    session.flush()  # different scopes: fine
    session.add(Budget(category_id=cat.id, month="2026-01", amount_cents=3))
    with pytest.raises(IntegrityError):
        session.flush()


def test_budget_needs_exactly_one_target(session: Session) -> None:
    session.add(Budget(month="2026-01", amount_cents=1))
    with pytest.raises(IntegrityError):
        session.flush()


def test_one_default_group(session: Session) -> None:
    session.add_all(
        [
            AccountGroup(name="A", is_default=True, sort=0),
            AccountGroup(name="B", is_default=True, sort=1),
        ]
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_manual_semimonthly_series_and_overrides_save(session: Session) -> None:
    # FEAT-0009: hand-added items, a semi-monthly cadence and owner overrides (incl. a range).
    acct = Account(last4="0001", name="Checking", kind="checking")
    session.add(acct)
    session.flush()
    s = RecurringSeries(
        source="manual",
        name="Paycheck",
        account_id=acct.id,
        cadence="semimonthly",
        anchor_days="1,15",
        expected_amount_cents=250000,
        first_date=date(2026, 10, 1),
        last_date=date(2026, 10, 1),
        next_expected_date=date(2026, 10, 15),
        state="confirmed",
        amount_min_override_cents=-14100,
        amount_max_override_cents=-6200,
        cadence_override="monthly",
        next_date_override=date(2026, 11, 3),
    )
    session.add(s)
    session.flush()
    assert s.id is not None and s.source == "manual"


def test_forecast_item_goes_with_its_group(session: Session) -> None:
    g = AccountGroup(name="Joint", is_default=False, sort=0)
    session.add(g)
    session.flush()
    session.add(
        ForecastItem(group_id=g.id, date=date(2026, 11, 1), amount_cents=-50000, note="Tax")
    )
    session.flush()
    session.delete(g)
    session.flush()
    session.expire_all()
    assert session.scalars(select(ForecastItem)).all() == []


def test_liability_account_without_last4(session: Session) -> None:
    session.add_all(
        [
            Account(last4=None, name="Car loan", kind="liability", is_tracked=False),
            Account(last4=None, name="Student loan", kind="liability", is_tracked=False),
        ]
    )
    session.commit()
    assert len(session.scalars(select(Account).where(Account.kind == "liability")).all()) == 2


def test_loan_method_allowed(session: Session) -> None:
    t = _txn(session, -30000)
    loan = Account(last4=None, name="Car loan", kind="liability", is_tracked=False)
    session.add(loan)
    session.flush()
    tr = Transfer(from_txn_id=t.id, external_account_id=loan.id, method="loan")
    session.add(tr)
    session.commit()
    assert tr.method == "loan"


def test_valuation_and_parts_cascade(session: Session) -> None:
    t = _txn(session, -30000)
    loan = Account(last4=None, name="Car loan", kind="liability", is_tracked=False)
    session.add(loan)
    session.flush()
    session.add(AccountValuation(account_id=loan.id, as_of=date(2026, 10, 1), value_cents=-900000))
    session.add(
        TransactionLoanParts(
            transaction_id=t.id, principal_cents=25000, interest_cents=5000, fees_cents=None
        )
    )
    session.commit()
    session.delete(t)
    session.commit()
    assert session.scalars(select(TransactionLoanParts)).all() == []
    session.delete(loan)
    session.commit()
    assert session.scalars(select(AccountValuation)).all() == []
