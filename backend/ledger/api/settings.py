"""Shared display settings, the same on every device (stored in app_settings)."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from ledger.api.deps import SessionDep
from ledger.models import AppSetting

router = APIRouter(prefix="/settings", tags=["settings"])

ACCOUNT_LABEL_KEY = "display.account_label"
AccountLabel = Literal["number", "name", "both"]


class DisplaySettings(BaseModel):
    """How accounts are labelled: "CHK ··8101", "Checking", or "Checking ··8101"."""

    account_label: AccountLabel = "name"


@router.get("/display", response_model=DisplaySettings)
def get_display(session: SessionDep) -> DisplaySettings:
    s = session.get(AppSetting, ACCOUNT_LABEL_KEY)
    if s is None or s.value not in ("number", "name", "both"):
        return DisplaySettings()
    return DisplaySettings.model_validate({"account_label": s.value})


@router.put("/display", response_model=DisplaySettings)
def put_display(session: SessionDep, body: DisplaySettings) -> DisplaySettings:
    s = session.get(AppSetting, ACCOUNT_LABEL_KEY)
    if s is None:
        session.add(AppSetting(key=ACCOUNT_LABEL_KEY, value=body.account_label))
    else:
        s.value = body.account_label
    session.commit()
    return body
