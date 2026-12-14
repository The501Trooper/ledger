from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from ledger.normalize import normalize_match_key

AccountKind = Literal["checking", "savings", "credit", "external", "liability"]
# Names are trimmed and must not be blank (BUG-0004).
Name64 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Name100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Name200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Bulk label/restore requests and Grid select-all share one limit (FEAT-0013).
MAX_BULK_IDS = 10_000
TransferMethod = Literal["txn_id", "amount_date", "external", "manual", "loan"]
LabelState = Literal["unprocessed", "auto", "reviewed"]
CategoryKind = Literal["expense", "income"]
RuleField = Literal["normalized_key", "raw_description"]
RuleOp = Literal["contains", "starts_with", "equals", "regex"]
ImpactBucket = Literal["new_label", "already_same", "reviewed_different", "earlier_rule"]


class AccountIn(BaseModel):
    last4: str | None = Field(default=None, pattern=r"^\d{4}$")
    name: Name100
    kind: AccountKind
    subtype: str | None = Field(default=None, max_length=32)
    opening_balance_cents: int = 0
    opening_balance_date: date | None = None

    @model_validator(mode="after")
    def _last4_required(self) -> "AccountIn":
        if self.last4 is None and self.kind != "liability":
            raise ValueError("last4 is required")
        return self


class AccountUpdate(BaseModel):
    name: Name100 | None = None
    kind: AccountKind | None = None
    opening_balance_cents: int | None = None
    opening_balance_date: date | None = None
    archived: bool | None = None
    # Loan details (FEAT-0018): nullable, liability accounts only.
    subtype: str | None = Field(default=None, max_length=32)
    original_amount_cents: int | None = Field(default=None, gt=0)
    opened_on: date | None = None
    interest_rate_bps: int | None = Field(default=None, ge=0, le=10000)
    payment_match_key: str | None = None

    @field_validator("payment_match_key")
    @classmethod
    def _key(cls, v: str | None) -> str | None:
        if v is None:
            return None
        key = normalize_match_key(v)
        if not 4 <= len(key) <= 100:
            raise ValueError("payment_match_key must be 4 to 100 characters once normalized")
        return key


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    last4: str | None
    name: str
    kind: AccountKind
    is_tracked: bool
    opening_balance_cents: int
    opening_balance_date: date | None
    archived: bool
    subtype: str | None
    original_amount_cents: int | None
    opened_on: date | None
    interest_rate_bps: int | None
    payment_match_key: str | None


class LinkedOut(BaseModel):
    total_cents: int
    count: int
    first_date: date | None
    last_date: date | None


class PartsOut(BaseModel):
    principal_cents: int
    interest_cents: int
    fees_cents: int


class LoanPaymentOut(BaseModel):
    date: date
    amount_cents: int
    txn_id: int
    from_account_id: int | None
    method: str | None
    principal_cents: int | None
    interest_cents: int | None


class LoanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    account: AccountOut
    points: list[tuple[date, int]]
    current_cents: int | None
    current_as_of: date | None
    original_cents: int | None
    paid_off_pct: float | None
    paid_off_on: date | None
    linked: LinkedOut
    parts: PartsOut | None
    payments: list[LoanPaymentOut]


class ValuationIn(BaseModel):
    as_of: date
    value_cents: int
    note: str | None = Field(default=None, max_length=200)


class ValuationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    as_of: date
    value_cents: int
    note: str | None


class MatchPreviewOut(BaseModel):
    count: int
    samples: list[str]


class FilePreviewOut(BaseModel):
    token: str
    filename: str
    sha256: str
    parser: str | None
    last4: str | None
    account_id: int | None
    suggested_kind: AccountKind | None
    already_imported: bool
    min_date: date | None
    max_date: date | None
    rows_total: int
    rows_new: int
    rows_duplicate: int
    rows_pending_updated: int
    rows_pending_unmatched: int
    error: str | None
    notices: list[str] = []


class RepreviewIn(BaseModel):
    token: str
    account_id: int | None


class CommitItem(BaseModel):
    token: str
    account_id: int | None = None


class CommitIn(BaseModel):
    items: list[CommitItem]


class ImportOut(BaseModel):
    id: int
    account_id: int
    account_last4: str | None
    account_name: str
    original_filename: str
    parser: str
    min_date: date | None
    max_date: date | None
    rows_total: int
    rows_new: int
    rows_duplicate: int
    rows_pending_updated: int
    rows_pending_unmatched: int
    transfers_matched: int
    warnings: list[str]
    imported_at: datetime


class CommitResultOut(BaseModel):
    token: str
    ok: bool
    error: str | None = None
    import_: ImportOut | None = Field(default=None, alias="import")

    model_config = ConfigDict(populate_by_name=True)


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_id: int
    import_id: int
    posted_date: date
    txn_date: date | None
    raw_description: str
    normalized_key: str
    amount_cents: int
    bank_details: str | None
    bank_type: str | None
    balance_cents: int | None
    check_no: str | None
    bank_category: str | None
    status: Literal["pending", "posted"]
    pending_unmatched: bool
    not_transfer: bool
    transfer_id: int | None = None
    transfer_method: TransferMethod | None = None
    payee_id: int | None
    category_id: int | None
    note: str | None
    label_state: LabelState
    rule_id: int | None
    tag_ids: list[int] = []
    splits: list["SplitPartOut"] = []  # FEAT-0007: the parts of a split charge


class TotalsOut(BaseModel):
    """Sums over the whole filtered set. Income/spending exclude transfers and pending
    rows and split by category kind (refunds net against their category, uncategorized by
    sign) like the analytics pages; `transfers_cents` is the money moved out (outflow
    sides only, so a transfer isn't counted twice)."""

    count: int
    pending_count: int
    pending_cents: int = 0  # not counted; shown so the footer reconciles (BUG-0004)
    income_cents: int
    spending_cents: int
    transfers_cents: int
    transfers_count: int = 0  # rows that are a side of a transfer (BUG-0005)
    net_cents: int


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    total: int
    totals: TotalsOut
    # Every id matching the filters (with_ids=true; capped), for select-all (FEAT-0013).
    all_ids: list[int] | None = None
    all_ids_capped: bool = False  # with_ids asked, but more rows match than the cap


class DateRangeOut(BaseModel):
    start: date
    end: date


class CoverageOut(BaseModel):
    account_id: int
    ranges: list[DateRangeOut]
    gaps: list[DateRangeOut]
    next_export_from: date | None = None


class TransferOut(BaseModel):
    id: int
    method: TransferMethod
    bank_ref: str | None
    external_account_id: int | None
    from_txn: TransactionOut | None
    to_txn: TransactionOut | None


class SuggestionOut(BaseModel):
    txn: TransactionOut
    days: int
    reason: str
    unlinked: bool = False  # the owner unlinked this pair before: never the L default


class UnpairedOut(BaseModel):
    txn: TransactionOut
    suggestions: list[SuggestionOut]


class LinkIn(BaseModel):
    txn_id: int
    counterpart_id: int | None = None
    external_account_id: int | None = None


class NotTransferIn(BaseModel):
    value: bool


class RematchOut(BaseModel):
    created: int


class BeforeHistoryOut(BaseModel):
    """Unpaired rows naming a tracked account (\"...8101\") dated before that account's
    first row: their other side was never imported (FEAT-0022)."""

    account_id: int
    first_date: date
    count: int


class TransferPatternOut(BaseModel):
    """Transfers repeating between two accounts for one amount (FEAT-0023)."""

    from_account_id: int | None
    to_account_id: int | None
    amount_cents: int  # the transfer's size, positive
    count: int
    last_date: date | None
    rule_id: int | None  # the transfer rule labelling them


class TransferSummaryOut(BaseModel):
    linked: int
    unpaired: int
    before_history: list[BeforeHistoryOut] = []


# --------------------------------------------------------------------- labels (M3)


class PayeeIn(BaseModel):
    name: Name200
    default_category_id: int | None = None


class PayeeUpdate(BaseModel):
    name: Name200 | None = None
    default_category_id: int | None = None


class PayeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    default_category_id: int | None
    usage: int = 0


class CategoryGroupIn(BaseModel):
    name: Name100
    kind: CategoryKind = "expense"


class CategoryGroupUpdate(BaseModel):
    name: Name100 | None = None
    kind: CategoryKind | None = None
    sort: int | None = None


class CategoryIn(BaseModel):
    group_id: int
    name: Name100


class CategoryUpdate(BaseModel):
    group_id: int | None = None
    name: Name100 | None = None
    sort: int | None = None
    archived: bool | None = None


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    group_id: int
    name: str
    sort: int
    archived: bool
    usage: int = 0


class CategoryGroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: CategoryKind
    sort: int
    categories: list[CategoryOut] = []


class TagIn(BaseModel):
    name: Name64


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    usage: int = 0


class LabelIn(BaseModel):
    """Bulk label. Omitted payee_id/category_id are left alone; an explicit null clears.
    Any label change marks rows reviewed. state=reviewed confirms current labels;
    state=unprocessed hands rows back to the rules."""

    ids: list[int] = Field(min_length=1, max_length=MAX_BULK_IDS)
    payee_id: int | None = None
    category_id: int | None = None
    add_tag_ids: list[int] = []
    remove_tag_ids: list[int] = []
    state: Literal["reviewed", "unprocessed"] | None = None


class SnapshotModel(BaseModel):
    id: int
    payee_id: int | None
    category_id: int | None
    label_state: LabelState
    rule_id: int | None
    tag_ids: list[int]


class LabelOut(BaseModel):
    before: list[SnapshotModel]
    skipped_split: int = 0  # split rows that kept their parts' categories (BUG-0018)


class RestoreIn(BaseModel):
    before: list[SnapshotModel] = Field(max_length=MAX_BULK_IDS)


class NoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class VariantOut(BaseModel):
    text: str
    count: int
    sum_cents: int
    ids: list[int]


class GroupSuggestionOut(BaseModel):
    payee_id: int | None
    category_id: int | None
    count: int
    # Every labelled reviewed row of the key has this label (FEAT-0022 "seen before").
    consistent: bool = False


class GroupMonthOut(BaseModel):
    month: str
    cents: int
    count: int


class RuleSuggestionOut(BaseModel):
    """A proposed rule (FEAT-0010): computed on each read, never stored."""

    match_field: Literal["normalized_key", "raw_description"]
    match_op: Literal["equals", "starts_with"]
    match_value: str
    payee_id: int | None
    payee_name: str | None  # a new payee, created on accept
    category_id: int | None
    source: Literal["history", "prefix", "bank", "starter"]
    reason: str
    count: int
    sum_cents: int
    keys: list[str]
    reviewed_different: int


class GroupOut(BaseModel):
    key: str
    count: int
    sum_cents: int
    first_date: date
    last_date: date
    account_ids: list[int]
    transfer_like: bool
    variants: list[VariantOut]
    suggestion: GroupSuggestionOut | None
    monthly: list[GroupMonthOut] = []
    rule_suggestion: RuleSuggestionOut | None = None  # FEAT-0010: a rule covering this key


class ProgressCounts(BaseModel):
    total: int
    reviewed: int
    auto: int
    unprocessed: int
    transfers: int
    processed: int


class AccountProgressOut(ProgressCounts):
    account_id: int


class ProgressOut(ProgressCounts):
    accounts: list[AccountProgressOut]
    # Rows Review › Groups lists: unprocessed minus unpaired transfers and loan rows.
    in_groups: int = 0


# ---------------------------------------------------------------------- rules (M3)


class RuleBase(BaseModel):
    match_field: RuleField = "normalized_key"
    match_op: RuleOp = "starts_with"
    match_value: str = Field(default="", max_length=300)
    account_id: int | None = None
    bank_type: str | None = Field(default=None, max_length=32)
    amount_min_cents: int | None = None
    amount_max_cents: int | None = None
    # Transfer rule (FEAT-0023): match transfer sides moving money from / to these accounts;
    # the amount conditions then compare the transfer's size (positive).
    transfer_from_account_id: int | None = None
    transfer_to_account_id: int | None = None
    set_payee_id: int | None = None
    set_category_id: int | None = None
    add_tag_ids: list[int] = []


class RuleIn(RuleBase):
    name: Name100
    priority: int | None = None  # None = after every existing rule
    enabled: bool = True
    overwrite_reviewed: bool = False


class RuleUpdate(BaseModel):
    name: Name100 | None = None
    enabled: bool | None = None
    match_field: RuleField | None = None
    match_op: RuleOp | None = None
    match_value: str | None = Field(default=None, max_length=300)
    account_id: int | None = None
    bank_type: str | None = Field(default=None, max_length=32)
    amount_min_cents: int | None = None
    amount_max_cents: int | None = None
    transfer_from_account_id: int | None = None
    transfer_to_account_id: int | None = None
    set_payee_id: int | None = None
    set_category_id: int | None = None
    add_tag_ids: list[int] | None = None
    overwrite_reviewed: bool = False


class RuleOut(RuleBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    priority: int
    enabled: bool
    last_applied_at: datetime | None
    match_count: int = 0
    last_matched: date | None = None


class RulePreviewIn(RuleBase):
    rule_id: int | None = None
    priority: int | None = None


class ImpactRowOut(BaseModel):
    txn: TransactionOut
    bucket: ImpactBucket
    field_text: str
    span: list[int] | None


class ImpactOut(BaseModel):
    count: int
    sum_cents: int
    new_label: int
    already_same: int
    reviewed_different: int
    earlier_rule_wins: int
    sample: list[ImpactRowOut]


class RuleOrderIn(BaseModel):
    ids: list[int]


class RuleOrderOut(BaseModel):
    rules: list[RuleOut]
    changed: int  # rows whose labels changed because of the new order


class ApplyOut(BaseModel):
    changed: int


class SuggestionMatch(BaseModel):
    match_field: RuleField = "normalized_key"
    match_op: Literal["equals", "starts_with"]
    match_value: str = Field(min_length=1, max_length=300)


class SuggestionAcceptIn(SuggestionMatch):
    payee_id: int | None = None
    payee_name: str | None = Field(default=None, max_length=200)
    category_id: int | None = None


class SuggestionAcceptOut(BaseModel):
    rule_id: int
    created_payee_id: int | None
    changed: int


class SuggestionUndoIn(BaseModel):
    rule_id: int
    created_payee_id: int | None = None


class KnownApplyIn(BaseModel):
    """Merchant keys from Review › Groups' "Seen before" step (FEAT-0022)."""

    keys: list[str] = Field(min_length=1)


class KnownApplyOut(BaseModel):
    rule_ids: list[int]
    changed: int
    # Keys left alone: no consistent history any more, or a rule already matches them.
    skipped: list[str]


class KnownUndoIn(BaseModel):
    rule_ids: list[int]


class BankCategoryOut(BaseModel):
    bank_category: str
    rows: int
    mapped: bool  # mapped to a category or ignored; false = not decided yet
    category_id: int | None  # null with mapped = ignored


class BankCategoryIn(BaseModel):
    bank_category: str = Field(min_length=1, max_length=64)
    mapped: bool  # false removes the mapping
    category_id: int | None = None  # null with mapped = ignore it


# ------------------------------------------------------------------- analytics (M4)


class SummaryOut(BaseModel):
    income_cents: int
    spending_cents: int
    net_cents: int
    savings_rate: float | None
    count: int
    uncategorized_count: int
    uncategorized_cents: int
    transfers_count: int
    transfers_out_cents: int
    pending_count: int
    pending_cents: int
    # Under an account group (FEAT-0016): money that crossed its boundary (positive),
    # already inside income_cents / spending_cents. 0 otherwise.
    moved_in_cents: int = 0
    moved_out_cents: int = 0


class MonthOut(SummaryOut):
    month: str


class NodeOut(BaseModel):
    name: str
    kind: Literal["group", "category", "payee", "merchant", "uncategorized", "moved_out", "account"]
    id: int | None
    amount_cents: int
    prev_cents: int
    count: int
    children: list["NodeOut"] = []


class PayeeTotalOut(BaseModel):
    name: str
    kind: Literal["payee", "merchant", "moved"]
    id: int | None
    amount_cents: int
    count: int


class TagTotalOut(BaseModel):
    id: int
    name: str
    amount_cents: int
    count: int


class BreakdownOut(BaseModel):
    total_cents: int
    prev_total_cents: int
    count: int
    nodes: list[NodeOut]
    top_payees: list[PayeeTotalOut]
    other_cents: int
    other_count: int
    tags: list[TagTotalOut]


class TrendPointOut(BaseModel):
    month: str
    group: str
    group_id: int | None
    amount_cents: int
    kind: Literal["group", "uncategorized", "moved_out"] = "group"  # FEAT-0016


class BalancePointOut(BaseModel):
    date: date
    balance_cents: int


class AccountBalanceOut(BaseModel):
    account_id: int
    last4: str | None
    name: str
    kind: AccountKind
    archived: bool
    source: Literal["bank", "running", "loan", "valuation"]
    opening_cents: int
    opening_set: bool
    start_cents: int
    end_cents: int
    pending_cents: int
    first_date: date | None
    last_date: date | None
    points: list[BalancePointOut]


class ExternalFlowOut(BaseModel):
    account_id: int
    last4: str
    name: str
    sent_cents: int
    received_cents: int


class BalancesOut(BaseModel):
    start: date | None
    end: date | None
    accounts: list[AccountBalanceOut]
    net_worth: list[BalancePointOut]
    external: list[ExternalFlowOut]


class BudgetAmountIn(BaseModel):
    amount_cents: int = Field(le=10**12)  # $10bn; larger overflows SQLite (BUG-0007)


class BudgetOut(BaseModel):
    category_id: int | None  # null for a moved-out budget
    month: str
    amount_cents: int
    group_id: int | None = None  # null = All accounts (FEAT-0016)
    moved_to_account_id: int | None = None


class BudgetRowOut(BaseModel):
    category_id: int
    category: str
    group_id: int
    group: str
    archived: bool
    budget_cents: int | None
    spent_cents: int
    state: Literal["under", "warn", "over", "unbudgeted"]


class MovedBudgetRowOut(BaseModel):
    """Money moved out of the group to one account (FEAT-0016)."""

    account_id: int
    account: str
    budget_cents: int | None
    spent_cents: int
    state: Literal["under", "warn", "over", "unbudgeted"]


class BudgetMonthOut(BaseModel):
    month: str
    rows: list[BudgetRowOut]
    moved: list[MovedBudgetRowOut] = []
    budgeted_cents: int
    budgeted_spent_cents: int
    unbudgeted_cents: int
    uncategorized_cents: int
    total_spent_cents: int
    over_count: int
    copy_count: int
    copy_cents: int


class BudgetCopyOut(BaseModel):
    copied: int


class BudgetHistoryPointOut(BaseModel):
    month: str
    budget_cents: int
    spent_cents: int


RecurringState = Literal["detected", "confirmed", "dismissed"]


class RecurringStateIn(BaseModel):
    state: RecurringState


Cadence = Literal["weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly"]


class RecurringEditIn(BaseModel):
    """Owner edits (FEAT-0009). A field set to null clears that edit; omitted fields stay.
    An exact amount, or a range (min and max, optional typical amount)."""

    amount_cents: int | None = None
    min_cents: int | None = None
    max_cents: int | None = None
    cadence: str | None = None
    next_date: date | None = None


class RecurringManualIn(BaseModel):
    """An item added by hand: never changed by detection."""

    name: Name100
    account_id: int
    amount_cents: int | None = None
    min_cents: int | None = None
    max_cents: int | None = None
    cadence: str
    next_date: date


class RecurringSeriesOut(BaseModel):
    id: int
    name: str
    payee_id: int | None
    normalized_key: str | None
    cadence: Literal["weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly"]
    state: RecurringState
    expected_cents: int
    typical_cents: int
    annual_cents: int
    monthly_cents: int
    count: int
    first_date: date
    last_date: date
    next_expected_date: date
    horizon: date | None
    price_change_from: int | None
    price_change_to: int | None
    late_days: int | None
    missed: bool
    ended: bool
    account_id: int | None = None
    in_scope: bool = True  # counts in the requested group's totals (FEAT-0016)
    kind: Literal["charge", "income"] = "charge"
    source: Literal["detected", "manual"] = "detected"
    min_cents: int = 0
    max_cents: int = 0
    overridden: bool = False
    detected_cents: int = 0
    detected_next: date | None = None
    detected_cadence: str = ""
    anchor_days: str | None = None
    anchor_day: int = 1
    pending_matched: bool = False


class RecurringListOut(BaseModel):
    series: list[RecurringSeriesOut]
    confirmed_monthly_cents: int  # charges only
    confirmed_annual_cents: int
    confirmed_income_monthly_cents: int = 0  # FEAT-0009
    late_count: int
    counts: dict[str, int]


class RecurringDetailOut(BaseModel):
    series: RecurringSeriesOut
    members: list[TransactionOut]


class RecurringDetectOut(BaseModel):
    created: int
    updated: int
    removed: int


class BackupOut(BaseModel):
    name: str
    created: datetime
    reason: str
    kind: Literal["nightly", "manual", "safety"]
    size: int


class BackupListOut(BaseModel):
    backups: list[BackupOut]
    keep: int
    nightly_hour: int | None
    last_nightly: datetime | None
    mirror: str | None
    last_error: str | None = None
    last_error_at: datetime | None = None
    mirror_error: str | None = None


class PendingRowOut(BaseModel):
    id: int
    account_id: int
    account_last4: str | None
    account_kind: AccountKind
    account_name: str = ""
    posted_date: date
    raw_description: str
    amount_cents: int
    age_days: int
    dismissed_at: datetime | None = None


class PendingIdsIn(BaseModel):
    ids: list[int] = Field(min_length=1)


class PendingIdsOut(BaseModel):
    ids: list[int]


class CategoryGroupImpactOut(BaseModel):
    """What deleting a category group changes (FEAT-0017)."""

    categories: int
    transactions: int
    rules: int
    budgets: int


class AccountGroupIn(BaseModel):
    """FEAT-0016: a named set of accounts that scopes the analytics."""

    name: Name100
    account_ids: list[int] = []
    is_default: bool = False


class AccountGroupUpdate(BaseModel):
    name: Name100 | None = None
    account_ids: list[int] | None = None
    is_default: bool | None = None
    sort: int | None = None
    forecast_warning_cents: int | None = None  # FEAT-0009


class AccountGroupOut(BaseModel):
    id: int
    name: str
    is_default: bool
    sort: int
    account_ids: list[int]
    forecast_warning_cents: int = 0  # FEAT-0009


class AccountGroupImpactOut(BaseModel):
    budgets: int


class ForecastEntryOut(BaseModel):
    """One dated item in the cash-flow forecast (FEAT-0009)."""

    key: str
    date: date
    amount_cents: int
    min_cents: int
    max_cents: int
    source: Literal["recurring", "income", "moved", "planned", "pending"]
    label: str
    series_id: int | None = None
    item_id: int | None = None
    late: bool = False


class ForecastOut(BaseModel):
    start_date: date
    start_balance_cents: int
    days: int
    daily_spend_cents: int
    band_days: int
    warning_cents: int
    entries: list[ForecastEntryOut]


class ForecastItemIn(BaseModel):
    group_id: int | None = None
    date: date
    amount_cents: int
    note: str = Field("", max_length=200)

    @field_validator("amount_cents")
    @classmethod
    def _nonzero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("An amount can't be zero")
        return v


class ForecastItemOut(ForecastItemIn):
    id: int


class SplitPartIn(BaseModel):
    amount_cents: int
    category_id: int | None = None
    note: str = Field("", max_length=200)


class SplitPartOut(SplitPartIn):
    pass


class SplitIn(BaseModel):
    """The parts of a split charge (FEAT-0007): at least two, adding up to the charge."""

    parts: list[SplitPartIn]


TransactionOut.model_rebuild()
