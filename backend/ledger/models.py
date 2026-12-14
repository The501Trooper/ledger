"""ORM models. See docs/DATA_MODEL.md. Money is integer cents; dates are ISO dates."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ledger.db import Base

ACCOUNT_KINDS = ("checking", "savings", "credit", "external", "liability")
TXN_STATUSES = ("pending", "posted")
TRANSFER_METHODS = ("txn_id", "amount_date", "external", "manual", "loan")
LABEL_STATES = ("unprocessed", "auto", "reviewed")
CATEGORY_KINDS = ("expense", "income")
RULE_FIELDS = ("normalized_key", "raw_description")
RULE_OPS = ("contains", "starts_with", "equals", "regex")


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class Account(TimestampMixin, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('checking','savings','credit','external','liability')",
            name="ck_accounts_kind",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Null for liability accounts (loans have no card number); SQLite allows many NULLs.
    last4: Mapped[str | None] = mapped_column(String(4), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(16))
    is_tracked: Mapped[bool] = mapped_column(default=True)
    opening_balance_cents: Mapped[int] = mapped_column(default=0)
    opening_balance_date: Mapped[date | None]
    archived: Mapped[bool] = mapped_column(default=False)
    # Loan details (FEAT-0018); only meaningful on liability accounts. The rate is basis
    # points (649 = 6.49%), display only.
    subtype: Mapped[str | None] = mapped_column(String(32))
    original_amount_cents: Mapped[int | None]
    opened_on: Mapped[date | None]
    interest_rate_bps: Mapped[int | None]
    # Text that marks a checking payment as going to this loan (FEAT-0018).
    payment_match_key: Mapped[str | None] = mapped_column(String(100))


class Import(Base):
    __tablename__ = "imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    parser: Mapped[str] = mapped_column(String(32))
    min_date: Mapped[date | None]
    max_date: Mapped[date | None]
    rows_total: Mapped[int] = mapped_column(default=0)
    rows_new: Mapped[int] = mapped_column(default=0)
    rows_duplicate: Mapped[int] = mapped_column(default=0)
    rows_pending_updated: Mapped[int] = mapped_column(default=0)
    rows_pending_unmatched: Mapped[int] = mapped_column(default=0)
    transfers_matched: Mapped[int] = mapped_column(default=0)
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    imported_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Transaction(TimestampMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("status IN ('pending','posted')", name="ck_transactions_status"),
        CheckConstraint(
            "label_state IN ('unprocessed','auto','reviewed')", name="ck_transactions_label_state"
        ),
        Index("ix_transactions_account_dedupe", "account_id", "dedupe_key"),
        Index("ix_transactions_account_date", "account_id", "posted_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    import_id: Mapped[int] = mapped_column(ForeignKey("imports.id"), index=True)
    # Raw bank data (immutable except pending reconciliation)
    posted_date: Mapped[date]
    txn_date: Mapped[date | None]
    raw_description: Mapped[str] = mapped_column(String(500))
    amount_cents: Mapped[int]
    bank_details: Mapped[str | None] = mapped_column(String(16))
    bank_type: Mapped[str | None] = mapped_column(String(32))
    balance_cents: Mapped[int | None]
    check_no: Mapped[str | None] = mapped_column(String(32))
    bank_category: Mapped[str | None] = mapped_column(String(64))
    row_index: Mapped[int] = mapped_column(default=0)
    # Derived
    dedupe_key: Mapped[str] = mapped_column(String(600))
    normalized_key: Mapped[str] = mapped_column(String(500), index=True)
    status: Mapped[str] = mapped_column(String(8), default="posted")
    pending_unmatched: Mapped[bool] = mapped_column(default=False)
    # Review › Pending "Dismiss" (FEAT-0012): hidden everywhere, kept so a re-imported file
    # still counts it as a duplicate. Only ever set on pending rows.
    dismissed_at: Mapped[datetime | None]
    # Transfer handling by the owner (M2). The transfer itself lives in `transfers`.
    not_transfer: Mapped[bool] = mapped_column(default=False, server_default="0")
    transfer_manual: Mapped[bool] = mapped_column(default=False, server_default="0")
    # Labels (M3). Rules own payee/category/tags of non-reviewed rows; never the note.
    payee_id: Mapped[int | None] = mapped_column(
        ForeignKey("payees.id", ondelete="SET NULL"), index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    note: Mapped[str | None] = mapped_column(String(1000))
    label_state: Mapped[str] = mapped_column(
        String(12), default="unprocessed", server_default="unprocessed", index=True
    )
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("rules.id", ondelete="SET NULL"))


class Transfer(Base):
    """Money moving between the owner's accounts. "from" = money-out side (negative
    amount), "to" = money-in side. One-sided external transfers set only the tracked side
    plus external_account_id. A transaction is in at most one transfer (unique FKs)."""

    __tablename__ = "transfers"
    __table_args__ = (
        CheckConstraint(
            "from_txn_id IS NOT NULL OR to_txn_id IS NOT NULL", name="ck_transfers_side"
        ),
        CheckConstraint(
            "method IN ('txn_id','amount_date','external','manual','loan')",
            name="ck_transfers_method",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    from_txn_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), unique=True
    )
    to_txn_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), unique=True
    )
    external_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    method: Mapped[str] = mapped_column(String(16))
    bank_ref: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TransferRejection(Base):
    """A pair the owner unlinked: the matcher never links these two again, even after an
    import delete frees both sides (BUG-0003). Stored with txn_a_id < txn_b_id."""

    __tablename__ = "transfer_rejections"
    __table_args__ = (CheckConstraint("txn_a_id < txn_b_id", name="ck_transfer_rejections_order"),)

    txn_a_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE", name="fk_transfer_rejections_txn_a_id"),
        primary_key=True,
    )
    txn_b_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE", name="fk_transfer_rejections_txn_b_id"),
        primary_key=True,
        index=True,
    )


class TransferExternalRejection(Base):
    """A one-sided link to an external account the owner unlinked: the matcher never links
    that row to that account again (BUG-0015)."""

    __tablename__ = "transfer_external_rejections"

    txn_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE", name="fk_transfer_ext_rej_txn_id"),
        primary_key=True,
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_transfer_ext_rej_account_id"),
        primary_key=True,
    )


class ForecastItem(Base):
    """A planned one-off for the cash-flow forecast (FEAT-0009), e.g. a property tax
    payment. `group_id` null = the All accounts scope."""

    __tablename__ = "forecast_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("account_groups.id", ondelete="CASCADE", name="fk_forecast_items_group_id"),
        index=True,
    )
    date: Mapped[date]
    amount_cents: Mapped[int]
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RuleSuggestionDismissal(Base):
    """A rule suggestion the owner dismissed (FEAT-0010); it never comes back."""

    __tablename__ = "rule_suggestion_dismissals"

    match_field: Mapped[str] = mapped_column(String(16), primary_key=True)
    match_op: Mapped[str] = mapped_column(String(12), primary_key=True)
    match_value: Mapped[str] = mapped_column(String(300), primary_key=True)
    dismissed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class BankCategoryMap(Base):
    """The owner's mapping of a bank's own category (Chase card exports) to one of theirs,
    used by rule suggestions (FEAT-0010). `category_id` null = ignore that bank category."""

    __tablename__ = "bank_category_map"

    bank_category: Mapped[str] = mapped_column(String(64), primary_key=True)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL", name="fk_bank_category_map_category_id")
    )


class TransactionSplit(Base):
    """One part of a split charge (FEAT-0007): its own amount, category and note. The parts
    of a charge add up to its amount; the charge's own category is cleared while it is
    split. Payee, tags and the charge's note stay on the charge."""

    __tablename__ = "transaction_splits"
    __table_args__ = (CheckConstraint("amount_cents != 0", name="ck_transaction_splits_amount"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey(
            "transactions.id", ondelete="CASCADE", name="fk_transaction_splits_transaction_id"
        ),
        index=True,
    )
    amount_cents: Mapped[int]
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL", name="fk_transaction_splits_category_id")
    )
    note: Mapped[str] = mapped_column(String(200), default="", server_default="")
    sort: Mapped[int] = mapped_column(default=0, server_default="0")


class AccountValuation(Base):
    """A dated balance the owner entered for an account with no statement feed (FEAT-0018).
    A liability's value is stored negative, like a card balance."""

    __tablename__ = "account_valuations"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_account_valuations_account_id"),
        primary_key=True,
    )
    as_of: Mapped[date] = mapped_column(primary_key=True)
    value_cents: Mapped[int]
    note: Mapped[str | None] = mapped_column(String(200))


class TransactionLoanParts(Base):
    """Principal / interest / fees of one loan payment row, written by the parser at insert
    and immutable (FEAT-0018, FEAT-0019). Signed like the row: they add up to its amount."""

    __tablename__ = "transaction_loan_parts"

    transaction_id: Mapped[int] = mapped_column(
        ForeignKey(
            "transactions.id", ondelete="CASCADE", name="fk_transaction_loan_parts_transaction_id"
        ),
        primary_key=True,
    )
    principal_cents: Mapped[int]
    interest_cents: Mapped[int]
    fees_cents: Mapped[int | None]


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(1000))


class CategoryGroup(TimestampMixin, Base):
    __tablename__ = "category_groups"
    __table_args__ = (
        CheckConstraint("kind IN ('expense','income')", name="ck_category_groups_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    sort: Mapped[int] = mapped_column(default=0)
    kind: Mapped[str] = mapped_column(String(8), default="expense")


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("group_id", "name", name="uq_categories_group_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("category_groups.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    sort: Mapped[int] = mapped_column(default=0)
    archived: Mapped[bool] = mapped_column(default=False)


class Payee(TimestampMixin, Base):
    __tablename__ = "payees"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    default_category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL")
    )


class Tag(TimestampMixin, Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)


class TransactionTag(Base):
    __tablename__ = "transaction_tags"

    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Rule(TimestampMixin, Base):
    """First enabled rule by (priority, id) whose match and conditions hold labels a
    non-reviewed row. See ledger/labels/rules.py."""

    __tablename__ = "rules"
    __table_args__ = (
        CheckConstraint(
            "match_field IN ('normalized_key','raw_description')", name="ck_rules_match_field"
        ),
        CheckConstraint(
            "match_op IN ('contains','starts_with','equals','regex')", name="ck_rules_match_op"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    priority: Mapped[int] = mapped_column(default=0, index=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    match_field: Mapped[str] = mapped_column(String(16), default="normalized_key")
    match_op: Mapped[str] = mapped_column(String(12), default="starts_with")
    match_value: Mapped[str] = mapped_column(String(300), default="")
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    bank_type: Mapped[str | None] = mapped_column(String(32))
    amount_min_cents: Mapped[int | None]
    amount_max_cents: Mapped[int | None]
    # Transfer rules (FEAT-0023): when either is set the rule matches only transfer sides
    # moving money from / to these accounts (both sides of a pair), and the amount
    # conditions compare the transfer's size (always positive).
    transfer_from_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_rules_transfer_from_account_id")
    )
    transfer_to_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_rules_transfer_to_account_id")
    )
    set_payee_id: Mapped[int | None] = mapped_column(ForeignKey("payees.id", ondelete="SET NULL"))
    set_category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL")
    )
    add_tag_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    last_applied_at: Mapped[datetime | None]


class AccountGroup(TimestampMixin, Base):
    """A named set of accounts that scopes the analytics (FEAT-0016). At most one is the
    default, which the pages use until another scope is picked."""

    __tablename__ = "account_groups"
    __table_args__ = (
        Index(
            "uq_account_groups_default",
            "is_default",
            unique=True,
            sqlite_where=text("is_default = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    is_default: Mapped[bool] = mapped_column(default=False, server_default="0")
    sort: Mapped[int] = mapped_column(default=0, server_default="0")
    # Cash-flow forecast: warn when the projected balance drops below this (FEAT-0009).
    forecast_warning_cents: Mapped[int] = mapped_column(default=0, server_default="0")


class AccountGroupMember(Base):
    __tablename__ = "account_group_members"

    group_id: Mapped[int] = mapped_column(
        ForeignKey(
            "account_groups.id", ondelete="CASCADE", name="fk_account_group_members_group_id"
        ),
        primary_key=True,
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_account_group_members_account_id"),
        primary_key=True,
        index=True,
    )


class Budget(TimestampMixin, Base):
    """Monthly spending budget for one expense category (spec §4, plan M6)."""

    __tablename__ = "budgets"
    __table_args__ = (
        # One budget per (scope, target, month). SQLite treats NULLs as distinct in a
        # plain unique constraint, hence the coalesce expression index (FEAT-0016).
        Index(
            "uq_budgets_scope_target_month",
            text("coalesce(group_id, 0)"),
            text("coalesce(category_id, 0)"),
            text("coalesce(moved_to_account_id, 0)"),
            "month",
            unique=True,
        ),
        CheckConstraint("amount_cents >= 0", name="ck_budgets_amount"),
        CheckConstraint(
            "(category_id IS NULL) != (moved_to_account_id IS NULL)", name="ck_budgets_target"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE", name="fk_budgets_category_id"),
        index=True,
    )
    # null = the "All accounts" scope (FEAT-0016)
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("account_groups.id", ondelete="CASCADE", name="fk_budgets_group_id"),
        index=True,
    )
    # A budget for money moved out of the group to this account (an allowance), instead
    # of a category.
    moved_to_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE", name="fk_budgets_moved_to_account_id"),
        index=True,
    )
    month: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM
    amount_cents: Mapped[int]


class RecurringSeries(TimestampMixin, Base):
    """A detected or confirmed recurring charge or income (spec §4, plan M7, FEAT-0009),
    or one the owner added by hand (`source = 'manual'`, never touched by detection). The
    `*_override` columns hold the owner's edits; detection never writes them."""

    __tablename__ = "recurring_series"
    __table_args__ = (
        CheckConstraint(
            "cadence IN ('weekly','biweekly','semimonthly','monthly','quarterly','yearly')",
            name="ck_recurring_series_cadence",
        ),
        CheckConstraint("source IN ('detected','manual')", name="ck_recurring_series_source"),
        CheckConstraint(
            "state IN ('detected','confirmed','dismissed')", name="ck_recurring_series_state"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    payee_id: Mapped[int | None] = mapped_column(
        ForeignKey("payees.id", ondelete="SET NULL", name="fk_recurring_series_payee_id")
    )
    normalized_key: Mapped[str | None] = mapped_column(String(500))
    cadence: Mapped[str] = mapped_column(String(12))
    # Semi-monthly: the two days of the month, e.g. "1,15".
    anchor_days: Mapped[str | None] = mapped_column(String(8))
    expected_amount_cents: Mapped[int]
    source: Mapped[str] = mapped_column(String(10), default="detected", server_default="detected")
    name: Mapped[str | None] = mapped_column(String(100))  # manual items
    account_id: Mapped[int | None] = mapped_column(  # manual items
        ForeignKey("accounts.id", ondelete="SET NULL", name="fk_recurring_series_account_id")
    )
    amount_override_cents: Mapped[int | None]  # typical
    amount_min_override_cents: Mapped[int | None]  # a range: both or neither
    amount_max_override_cents: Mapped[int | None]
    cadence_override: Mapped[str | None] = mapped_column(String(12))
    next_date_override: Mapped[date | None]
    amount_tolerance_pct: Mapped[int] = mapped_column(default=15)
    first_date: Mapped[date]
    last_date: Mapped[date]
    next_expected_date: Mapped[date]
    state: Mapped[str] = mapped_column(String(10), default="detected", index=True)


class RecurringMember(Base):
    __tablename__ = "recurring_members"

    series_id: Mapped[int] = mapped_column(
        ForeignKey(
            "recurring_series.id", ondelete="CASCADE", name="fk_recurring_members_series_id"
        ),
        primary_key=True,
    )
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey(
            "transactions.id", ondelete="CASCADE", name="fk_recurring_members_transaction_id"
        ),
        primary_key=True,
        unique=True,
    )
