from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from ledger import __version__
from ledger.api.deps import SessionDep
from ledger.migrations import current_revision

router = APIRouter(tags=["health"])


class HealthOut(BaseModel):
    status: str
    version: str
    schema_version: str | None


@router.get("/health", response_model=HealthOut)
def health(request: Request, session: SessionDep) -> HealthOut:
    session.execute(text("SELECT 1"))
    return HealthOut(
        status="ok",
        version=__version__,
        schema_version=current_revision(request.app.state.engine),
    )
