"""Import persistence: staging, preview, commit, delete. Logic lives in planner.py."""

import hashlib
import logging
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import Engine, and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ledger.config import Settings
from ledger.importers.base import ParseError, Parser, RawTxn
from ledger.importers.registry import decode_bytes, detect_parser, last4_from_filename
from ledger.ingest.balance import BalanceRow, check_balance_continuity
from ledger.ingest.planner import (
    PENDING_WINDOW_DAYS,
    ExistingTxn,
    ImportPlan,
    dedupe_key,
    plan_import,
)
from ledger.labels import service as labels
from ledger.locks import WRITE_LOCK
from ledger.models import Account, Import, Transaction, TransactionLoanParts, Transfer
from ledger.normalize import normalize_description
from ledger.ops.backup import backup
from ledger.recurring import service as recurring
from ledger.transfers import service as transfers

log = logging.getLogger("ledger.import")

_TOKEN = re.compile(r"^[0-9a-f]{32}$")
STAGING_TTL_SECONDS = 24 * 3600


class IngestError(Exception):
    pass


class ImportInUseError(IngestError):
    """Deleting the import would silently drop rows a newer import relies on."""


@dataclass
class FilePreview:
    token: str
    filename: str
    sha256: str
    parser: str | None = None
    last4: str | None = None
    account_id: int | None = None
    suggested_kind: str | None = None
    already_imported: bool = False
    min_date: date | None = None
    max_date: date | None = None
    rows_total: int = 0
    rows_new: int = 0
    rows_duplicate: int = 0
    rows_pending_updated: int = 0
    rows_pending_unmatched: int = 0
    error: str | None = None
    # Likely mistakes that don't block the commit (FEAT-0011).
    notices: list[str] = field(default_factory=list)


@dataclass
class _Analysis:
    preview: FilePreview
    path: Path
    parser: Parser | None
    account: Account | None
    plan: ImportPlan | None


def stage_upload(settings: Settings, filename: str, data: bytes) -> str:
    _cleanup_stale(settings)
    token = uuid.uuid4().hex
    folder = settings.staging_dir / token
    folder.mkdir(parents=True)
    try:
        # The original name drives last4 detection and what history shows; the staged
        # (and archived) copy uses a safe, short name.
        (folder / ORIGINAL_NAME).write_text(filename[:255], encoding="utf-8")
        try:
            (folder / safe_upload_name(filename)).write_bytes(data)
        except OSError:  # whatever the OS still refuses
            (folder / "upload.csv").write_bytes(data)
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return token


ORIGINAL_NAME = ".original-name"
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {
    f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)
}
MAX_NAME_BYTES = 64  # Chase names are ~35; short enough for Windows paths too


def safe_upload_name(filename: str) -> str:
    """A staging/archive-safe file name (BUG-0011). Keeps the start, where the account's
    last 4 digits are (`Chase<last4>_…`), and the extension."""
    name = Path(filename.replace("\\", "/")).name.strip().rstrip(". ")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if not name or name in (".", "..") or stem.lower() in _WINDOWS_RESERVED:
        return "upload.csv"
    suffix = f".{ext}" if ext else ""
    if len(suffix.encode()) > 16:  # an absurd "extension" is part of the name (BUG-0011)
        stem, suffix = name, ""
    while len((stem + suffix).encode()) > MAX_NAME_BYTES and stem:
        stem = stem[:-1]
    return (stem.rstrip(". ") + suffix) or "upload.csv"  # Windows drops a trailing dot


def _cleanup_stale(settings: Settings) -> None:
    cutoff = time.time() - STAGING_TTL_SECONDS
    for folder in settings.staging_dir.iterdir():
        if folder.is_dir() and folder.stat().st_mtime < cutoff:
            shutil.rmtree(folder, ignore_errors=True)


def _staged_path(settings: Settings, token: str) -> Path:
    if not _TOKEN.match(token):
        raise IngestError("Unknown upload token")
    folder = settings.staging_dir / token
    files = (
        [p for p in folder.iterdir() if p.is_file() and p.name != ORIGINAL_NAME]
        if folder.is_dir()
        else []
    )
    if len(files) != 1:
        raise IngestError("Unknown or expired upload token; upload the file again")
    return files[0]


def _analyze(session: Session, settings: Settings, token: str, account_id: int | None) -> _Analysis:
    path = _staged_path(settings, token)
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    original = path.parent / ORIGINAL_NAME
    name = original.read_text(encoding="utf-8") if original.is_file() else path.name
    pv = FilePreview(
        token=token, filename=Path(name.replace("\\", "/")).name or path.name, sha256=sha
    )
    pv.already_imported = session.scalar(select(Import.id).where(Import.sha256 == sha)) is not None
    pv.last4 = last4_from_filename(pv.filename)
    text = decode_bytes(data)
    parser = detect_parser(text)
    if parser is None:
        pv.error = "Unrecognized file format (not a known bank or loan export)"
        return _Analysis(pv, path, None, None, None)
    pv.parser = parser.name
    pv.suggested_kind = parser.default_kind
    try:
        rows = parser.parse(text)
    except ParseError as exc:
        pv.error = f"Could not parse file: {exc}"
        return _Analysis(pv, path, parser, None, None)

    account: Account | None = None
    if account_id is not None:
        account = session.get(Account, account_id)
        if account is None:
            pv.error = "Selected account does not exist"
            return _Analysis(pv, path, parser, None, None)
    elif pv.last4 is not None:
        account = session.scalar(select(Account).where(Account.last4 == pv.last4))
    pv.account_id = account.id if account else None
    if account is not None and account.kind == "external":
        pv.error = (
            f"{_acct_ref(account)} is an external account (a transfer target with no data "
            "file). Choose the account this file belongs to."
        )
        return _Analysis(pv, path, parser, None, None)

    existing = _load_existing(session, account.id, rows) if account else []
    plan = plan_import(rows, existing)
    pv.min_date, pv.max_date = plan.min_date, plan.max_date
    pv.rows_total = plan.rows_total
    pv.rows_new = len(plan.inserts)
    pv.rows_duplicate = plan.duplicates
    pv.rows_pending_updated = len(plan.pending_updates)
    pv.rows_pending_unmatched = len(plan.pending_unmatched_ids)
    if account is not None:
        pv.notices = _notices(pv, parser, account)
    return _Analysis(pv, path, parser, account, plan)


def _acct_ref(account: Account) -> str:
    """How a notice names an account: its last 4, or its name when it has none."""
    return f"··{account.last4}" if account.last4 else account.name


def _notices(pv: FilePreview, parser: Parser, account: Account) -> list[str]:
    out: list[str] = []
    if parser.default_kind == "liability":
        if account.kind != "liability":
            out.append(
                f"This is a loan export, but {_acct_ref(account)} is a {account.kind} account"
            )
    elif account.kind == "liability":
        what = "card" if parser.default_kind == "credit" else "bank"
        out.append(f"This is a {what} export, but {_acct_ref(account)} is a loan account")
    elif parser.default_kind == "credit" and account.kind in ("checking", "savings"):
        out.append(f"This is a card export, but {_acct_ref(account)} is a {account.kind} account")
    elif parser.default_kind != "credit" and account.kind == "credit":
        out.append(f"This is a bank export, but {_acct_ref(account)} is a credit card account")
    if pv.last4 is not None and pv.last4 != account.last4:
        out.append(
            f"The file name says ··{pv.last4}, but the chosen account is {_acct_ref(account)}"
        )
    if pv.rows_pending_unmatched:
        out.append(
            f"{pv.rows_pending_unmatched} pending row(s) will be flagged as never posted "
            "(Review › Pending)"
        )
    return out


def _load_existing(session: Session, account_id: int, rows: list[RawTxn]) -> list[ExistingTxn]:
    """Stored rows the planner needs: the file's range widened by the pending window on
    both sides, plus every stored pending row up to the file's last date."""
    if not rows:
        return []
    lo = min(r.posted_date for r in rows) - timedelta(days=PENDING_WINDOW_DAYS)
    hi = max(r.posted_date for r in rows)
    in_window = and_(
        Transaction.posted_date >= lo,
        Transaction.posted_date <= hi + timedelta(days=PENDING_WINDOW_DAYS),
    )
    older_pending = and_(Transaction.status == "pending", Transaction.posted_date <= hi)
    stmt = select(Transaction).where(
        Transaction.account_id == account_id, or_(in_window, older_pending)
    )
    return [
        ExistingTxn(
            id=t.id,
            posted_date=t.posted_date,
            amount_cents=t.amount_cents,
            dedupe_key=t.dedupe_key,
            normalized_key=t.normalized_key,
            pending=t.status == "pending",
            pending_unmatched=t.pending_unmatched,
        )
        for t in session.scalars(stmt)
    ]


def analyze(
    session: Session, settings: Settings, token: str, account_id: int | None
) -> FilePreview:
    return _analyze(session, settings, token, account_id).preview


def _apply_raw(t: Transaction, r: RawTxn) -> None:
    t.posted_date = r.posted_date
    t.txn_date = r.txn_date
    t.raw_description = r.description
    t.amount_cents = r.amount_cents
    t.bank_details = r.details
    t.bank_type = r.bank_type
    t.balance_cents = r.balance_cents
    t.check_no = r.check_no
    t.bank_category = r.bank_category
    t.row_index = r.row_index
    t.dedupe_key = dedupe_key(r.posted_date, r.amount_cents, r.description)
    t.normalized_key = normalize_description(r.description)
    t.status = "pending" if r.pending else "posted"


def _commit_staged(
    session: Session, settings: Settings, token: str, account_id: int | None
) -> Import:
    a = _analyze(session, settings, token, account_id)
    pv = a.preview
    if pv.error:
        raise IngestError(pv.error)
    if pv.already_imported:
        raise IngestError(f"{pv.filename} was already imported (identical file)")
    if a.account is None or a.plan is None or a.parser is None:
        raise IngestError("No account for this file; create the account or choose one")
    if a.account.kind == "external":
        raise IngestError("Cannot import into an external account")

    year = (pv.max_date or date.today()).year
    rel = Path("uploads") / str(year) / f"{pv.sha256[:12]}_{a.path.name}"  # the safe name
    dest = settings.data_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    created = not dest.exists()  # never remove another import's archived copy
    try:
        shutil.copyfile(a.path, dest)  # inside the try: a failed copy leaves no partial
        imp = Import(
            account_id=a.account.id,
            original_filename=pv.filename,
            stored_path=rel.as_posix(),
            sha256=pv.sha256,
            parser=a.parser.name,
            min_date=pv.min_date,
            max_date=pv.max_date,
            rows_total=pv.rows_total,
            rows_new=pv.rows_new,
            rows_duplicate=pv.rows_duplicate,
            rows_pending_updated=pv.rows_pending_updated,
            rows_pending_unmatched=pv.rows_pending_unmatched,
            warnings=[],
        )
        session.add(imp)
        session.flush()
        with_parts: list[tuple[Transaction, RawTxn]] = []
        for r in a.plan.inserts:
            t = Transaction(account_id=a.account.id, import_id=imp.id, pending_unmatched=False)
            _apply_raw(t, r)
            session.add(t)
            if r.principal_cents is not None:
                with_parts.append((t, r))
        for u in a.plan.pending_updates:
            existing = session.get(Transaction, u.existing_id)
            if existing is not None:
                _apply_raw(existing, u.row)
                existing.pending_unmatched = False
                existing.dismissed_at = None  # the dismissed charge posted after all
        for txn_id in a.plan.pending_unmatched_ids:
            existing = session.get(Transaction, txn_id)
            if existing is not None:
                existing.pending_unmatched = True
        session.flush()
        for t, r in with_parts:  # ids exist now; parts are written once, at insert
            session.add(
                TransactionLoanParts(
                    transaction_id=t.id,
                    principal_cents=r.principal_cents,
                    interest_cents=r.interest_cents or 0,
                )
            )
        session.flush()
        imp.transfers_matched = transfers.rematch(session)
        labels.apply_rules(session)
        recurring.detect_all(session)
        imp.warnings = _warnings(session, a.account.id, pv, a.parser.name)
        session.commit()
        log.info(
            "import committed",
            extra={
                "import_id": imp.id,
                "file": imp.original_filename,
                "warnings": len(imp.warnings or []),
            },
        )
    except Exception:
        session.rollback()
        if created:
            dest.unlink(missing_ok=True)
        raise
    shutil.rmtree(a.path.parent, ignore_errors=True)
    return imp


def _original_name(settings: Settings, token: str) -> str:
    """The name the file was uploaded with (for messages); "This file" if unknown."""
    try:
        return (settings.staging_dir / token / ORIGINAL_NAME).read_text(encoding="utf-8")
    except OSError:
        return "This file"


def commit_staged(
    session: Session, settings: Settings, token: str, account_id: int | None
) -> Import:
    """Commit one staged file. Serialized with every other import write (BUG-0001)."""
    with WRITE_LOCK:
        try:
            return _commit_staged(session, settings, token, account_id)
        except IntegrityError as exc:
            session.rollback()
            if "sha256" in str(exc.orig):
                raise IngestError(
                    f"{_original_name(settings, token)} was already imported (identical file)"
                ) from exc
            raise


def _warnings(session: Session, account_id: int, pv: FilePreview, parser: str) -> list[str]:
    warnings: list[str] = []
    if pv.rows_total == 0:
        warnings.append("File contains no transactions")
    if parser == "chase_bank" and pv.min_date and pv.max_date:
        rows = session.scalars(
            select(Transaction).where(
                Transaction.account_id == account_id,
                Transaction.status == "posted",
                Transaction.balance_cents.is_not(None),
            )
        )
        gaps = check_balance_continuity(
            BalanceRow(
                t.posted_date, t.amount_cents, t.balance_cents or 0, t.row_index, t.import_id
            )
            for t in rows
        )
        warnings += [g.message() for g in gaps if pv.min_date <= g.posted_date <= pv.max_date]
    if pv.rows_pending_unmatched:
        warnings.append(
            f"{pv.rows_pending_unmatched} pending transaction(s) never posted; see Review"
        )
    return warnings


def delete_import(session: Session, settings: Settings, engine: Engine, import_id: int) -> None:
    """Delete an import and its rows. Serialized with every other import write."""
    with WRITE_LOCK:
        _delete_import(session, settings, engine, import_id)


def _delete_import(session: Session, settings: Settings, engine: Engine, import_id: int) -> None:
    imp = session.get(Import, import_id)
    if imp is None:
        raise IngestError("Import not found")
    blockers = _newer_overlapping(session, imp)
    if blockers:
        names = ", ".join(b.original_filename for b in blockers)
        raise ImportInUseError(
            f"Newer imports for this account overlap its dates ({names}). Their rows that "
            "duplicate this import's rows would be lost; delete those imports first."
        )
    backup(settings, engine, f"pre-delete-import-{import_id}")
    stored = settings.data_dir / imp.stored_path
    own = select(Transaction.id).where(Transaction.import_id == import_id)
    # Transfers touching these rows go too (spec §4 invariant 4); the other side of a
    # pair becomes unpaired again and may re-match below.
    # The surviving side of a removed transfer is free again: clear its manual flag so a
    # corrected file re-imported later can auto-link it (BUG-0003).
    touched = or_(Transfer.from_txn_id.in_(own), Transfer.to_txn_id.in_(own))
    partners = [
        side
        for pair in session.execute(select(Transfer.from_txn_id, Transfer.to_txn_id).where(touched))
        for side in pair
        if side is not None
    ]
    if partners:
        session.execute(
            update(Transaction)
            .where(
                Transaction.id.in_(partners),
                Transaction.import_id != import_id,
            )
            .values(transfer_manual=False)
        )
    session.execute(delete(Transfer).where(touched))
    session.execute(delete(Transaction).where(Transaction.import_id == import_id))
    session.delete(imp)
    session.flush()
    transfers.rematch(session)
    labels.apply_rules(session)  # transfer rules follow the links (FEAT-0023)
    recurring.detect_all(session)
    session.commit()
    stored.unlink(missing_ok=True)


def _newer_overlapping(session: Session, imp: Import) -> list[Import]:
    if imp.min_date is None or imp.max_date is None:
        return []
    return list(
        session.scalars(
            select(Import).where(
                Import.account_id == imp.account_id,
                Import.id > imp.id,
                Import.min_date <= imp.max_date,
                Import.max_date >= imp.min_date,
            )
        )
    )
