"""Backups and export (spec §8, plan M8 rulings 6–7). Restore stays a documented manual
procedure; the API never replaces the live database."""

import csv
import io
import json
import zipfile
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse, Response

from ledger import __version__
from ledger.api.schemas import BackupListOut, BackupOut
from ledger.migrations import current_revision
from ledger.ops.backup import STATUS, BackupInfo, backup, list_backups
from ledger.ops.nightly import last_nightly

router = APIRouter(tags=["ops"])


def _out(b: BackupInfo) -> BackupOut:
    return BackupOut(name=b.name, created=b.created, reason=b.reason, kind=b.kind, size=b.size)


@router.get("/backups", response_model=BackupListOut)
def backups(request: Request) -> BackupListOut:
    s = request.app.state.settings
    return BackupListOut(
        backups=[_out(b) for b in list_backups(s.backups_dir)],
        keep=s.backup_keep,
        nightly_hour=s.backup_hour if s.backup_nightly else None,
        last_nightly=last_nightly(s),
        mirror=str(s.backup_mirror) if s.backup_mirror is not None else None,
        last_error=STATUS.last_error,
        last_error_at=STATUS.last_error_at,
        mirror_error=STATUS.mirror_error,
    )


@router.post("/backups", response_model=BackupOut, status_code=status.HTTP_201_CREATED)
def backup_now(request: Request) -> BackupOut:
    s = request.app.state.settings
    try:
        path = backup(s, request.app.state.engine, "manual")
    except Exception as e:
        STATUS.last_error, STATUS.last_error_at = f"{type(e).__name__}: {e}", datetime.now()
        raise
    STATUS.last_error = STATUS.last_error_at = None
    return _out(next(b for b in list_backups(s.backups_dir) if b.path == path))


@router.get("/backups/{name}")
def download(request: Request, name: str) -> FileResponse:
    # Only names from the listing are served, so no path can escape the backups folder.
    found = next(
        (b for b in list_backups(request.app.state.settings.backups_dir) if b.name == name), None
    )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such backup")
    return FileResponse(found.path, media_type="application/vnd.sqlite3", filename=found.name)


@router.get("/export")
def export(request: Request) -> Response:
    """A zip with one CSV per table (header row, all columns) and manifest.json."""
    engine = request.app.state.engine
    buf = io.BytesIO()
    counts: dict[str, int] = {}
    # One read transaction for every table, so the export is a consistent snapshot
    # (BUG-0009): pysqlite doesn't BEGIN for reads, so do it explicitly.
    conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        conn.exec_driver_sql("BEGIN")
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            tables = [
                r[0]
                for r in conn.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            for t in tables:
                res = conn.exec_driver_sql(f'SELECT * FROM "{t}"')
                out = io.StringIO()
                w = csv.writer(out)
                w.writerow(res.keys())
                n = 0
                for row in res:
                    w.writerow(["" if v is None else v for v in row])
                    n += 1
                counts[t] = n
                z.writestr(f"{t}.csv", out.getvalue())
            manifest = {
                "exported_at": datetime.now().isoformat(timespec="seconds"),
                "app_version": __version__,
                "schema_version": current_revision(engine),
                "tables": counts,
            }
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        conn.exec_driver_sql("ROLLBACK")
    finally:
        conn.close()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="ledger-export-{stamp}.zip"'},
    )
