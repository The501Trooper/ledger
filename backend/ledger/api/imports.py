import logging
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from ledger.api.deps import SessionDep, SettingsDep
from ledger.api.schemas import (
    CommitIn,
    CommitResultOut,
    FilePreviewOut,
    ImportOut,
    RepreviewIn,
)
from ledger.ingest import service
from ledger.models import Account, Import

router = APIRouter(prefix="/imports", tags=["imports"])
log = logging.getLogger("ledger.import")


def _short_error(exc: Exception) -> str:
    """First line only, capped: no SQL or parameters in the UI (BUG-0011)."""
    text = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
    return f"Unexpected error: {text}"


MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def to_out(imp: Import, acct: Account) -> ImportOut:
    return ImportOut(
        id=imp.id,
        account_id=acct.id,
        account_last4=acct.last4,
        account_name=acct.name,
        original_filename=imp.original_filename,
        parser=imp.parser,
        min_date=imp.min_date,
        max_date=imp.max_date,
        rows_total=imp.rows_total,
        rows_new=imp.rows_new,
        rows_duplicate=imp.rows_duplicate,
        rows_pending_updated=imp.rows_pending_updated,
        rows_pending_unmatched=imp.rows_pending_unmatched,
        transfers_matched=imp.transfers_matched,
        warnings=list(imp.warnings),
        imported_at=imp.imported_at,
    )


@router.post("/preview", response_model=list[FilePreviewOut])
async def preview(
    files: Annotated[list[UploadFile], File()], session: SessionDep, settings: SettingsDep
) -> list[FilePreviewOut]:
    out: list[FilePreviewOut] = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{f.filename} is larger than 20 MB"
            )
        token = service.stage_upload(settings, f.filename or "upload.csv", data)
        out.append(FilePreviewOut(**asdict(service.analyze(session, settings, token, None))))
    return out


@router.post("/repreview", response_model=FilePreviewOut)
def repreview(body: RepreviewIn, session: SessionDep, settings: SettingsDep) -> FilePreviewOut:
    try:
        pv = service.analyze(session, settings, body.token, body.account_id)
    except service.IngestError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return FilePreviewOut(**asdict(pv))


@router.post("/commit", response_model=list[CommitResultOut])
def commit(body: CommitIn, session: SessionDep, settings: SettingsDep) -> list[CommitResultOut]:
    results: list[CommitResultOut] = []
    for item in body.items:
        try:
            imp = service.commit_staged(session, settings, item.token, item.account_id)
        except service.IngestError as exc:
            results.append(CommitResultOut(token=item.token, ok=False, error=str(exc)))
            continue
        except Exception as exc:  # one bad file must not fail the batch (BUG-0001)
            session.rollback()
            log.exception("import commit failed", extra={"token": item.token})
            results.append(CommitResultOut(token=item.token, ok=False, error=_short_error(exc)))
            continue
        acct = session.get(Account, imp.account_id)
        assert acct is not None
        results.append(CommitResultOut(token=item.token, ok=True, import_=to_out(imp, acct)))
    return results


@router.get("", response_model=list[ImportOut])
def list_imports(session: SessionDep) -> list[ImportOut]:
    rows = session.execute(
        select(Import, Account)
        .join(Account, Import.account_id == Account.id)
        .order_by(Import.imported_at.desc(), Import.id.desc())
    ).all()
    return [to_out(imp, acct) for imp, acct in rows]


@router.get("/{import_id}/file")
def download(import_id: int, session: SessionDep, settings: SettingsDep) -> FileResponse:
    imp = session.get(Import, import_id)
    path = settings.data_dir / imp.stored_path if imp else None
    if imp is None or path is None or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import file not found")
    media_type = "text/html" if path.suffix.lower() in (".htm", ".html") else "text/csv"
    return FileResponse(path, filename=imp.original_filename, media_type=media_type)


@router.delete("/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(
    import_id: int, request: Request, session: SessionDep, settings: SettingsDep
) -> Response:
    try:
        service.delete_import(session, settings, request.app.state.engine, import_id)
    except service.ImportInUseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except service.IngestError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
