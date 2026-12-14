import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect

from ledger import __version__
from ledger.api import (
    account_groups,
    accounts,
    analytics,
    budgets,
    forecast,
    health,
    imports,
    labels,
    loans,
    ops,
    pending,
    recurring,
    rules,
    suggestions,
    transactions,
    transfers,
)
from ledger.api import settings as settings_api
from ledger.config import Settings
from ledger.db import make_engine, make_sessionmaker
from ledger.labels import service as label_service
from ledger.labels.keys import refresh_if_stale
from ledger.ops import nightly
from ledger.recurring import service as recurring_service


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()
    engine = make_engine(settings.database_url)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The nightly backup runs inside the app (spec §8, plan M8 ruling 3).
        task = (
            asyncio.create_task(nightly.run(settings, engine)) if settings.backup_nightly else None
        )
        yield
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Ledger", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    if inspect(engine).has_table("app_settings"):  # skipped on an unmigrated DB
        with app.state.sessionmaker() as session:
            refresh_if_stale(session)
            # Rules own non-reviewed labels; re-applying on start covers rows that existed
            # before a rule (or the seeded rules) arrived. Idempotent and fast.
            label_service.apply_rules(session)
            if inspect(engine).has_table("recurring_series"):
                recurring_service.detect_all(session)
            session.commit()

    app.include_router(health.router, prefix="/api")
    app.include_router(accounts.router, prefix="/api")
    app.include_router(account_groups.router, prefix="/api")
    app.include_router(imports.router, prefix="/api")
    app.include_router(transactions.router, prefix="/api")
    app.include_router(transfers.router, prefix="/api")
    app.include_router(labels.router, prefix="/api")
    app.include_router(suggestions.router, prefix="/api")
    app.include_router(rules.router, prefix="/api")
    app.include_router(analytics.router, prefix="/api")
    app.include_router(budgets.router, prefix="/api")
    app.include_router(forecast.router, prefix="/api")
    app.include_router(recurring.router, prefix="/api")
    app.include_router(loans.router, prefix="/api")
    app.include_router(ops.router, prefix="/api")
    app.include_router(pending.router, prefix="/api")
    app.include_router(settings_api.router, prefix="/api")

    if settings.static_dir is not None and (settings.static_dir / "index.html").is_file():
        mount_spa(app, settings.static_dir)
    return app


def mount_spa(app: FastAPI, static_dir: Path) -> None:
    """Serve the built React app; unknown non-API paths fall back to index.html."""
    root = static_dir.resolve()
    index = root / "index.html"
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index)
