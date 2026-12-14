"""The nightly backup job (spec §8, plan M8 ruling 3): an asyncio task in the app
lifespan. It runs once per day at `backup_hour` local time, catching up after the host
slept or the app was down. Failures are logged and retried at the next check."""

import asyncio
import logging
from datetime import datetime

from sqlalchemy import Engine

from ledger.config import Settings
from ledger.ops.backup import STATUS, backup, list_backups

log = logging.getLogger("ledger.backup")
CHECK_EVERY_S = 600
BACKOFF_S = 3600  # after a failure, retry hourly (BUG-0009)


def due(now: datetime, hour: int, last: datetime | None) -> bool:
    """Today's run time has passed and no nightly backup was taken since it."""
    today_run = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return now >= today_run and (last is None or last < today_run)


def last_nightly(settings: Settings) -> datetime | None:
    return next(
        (b.created for b in list_backups(settings.backups_dir) if b.kind == "nightly"), None
    )


def run_once(settings: Settings, engine: Engine) -> float:
    """One check: back up if due. Returns the seconds to wait before the next check. A
    failure is recorded for the Data page, logged in full once, then backed off."""
    try:
        if due(datetime.now(), settings.backup_hour, last_nightly(settings)):
            backup(settings, engine, "nightly")
            # Only a backup that actually ran clears the banner, not a "not due" check.
            STATUS.last_error, STATUS.last_error_at, STATUS.failures = None, None, 0
        return CHECK_EVERY_S
    except Exception as e:
        STATUS.failures += 1
        STATUS.last_error, STATUS.last_error_at = f"{type(e).__name__}: {e}", datetime.now()
        if STATUS.failures == 1:
            log.exception("nightly backup failed")
        else:
            log.warning("nightly backup still failing", extra={"error": STATUS.last_error})
        return BACKOFF_S


async def run(settings: Settings, engine: Engine) -> None:
    while True:
        wait = await asyncio.to_thread(run_once, settings, engine)
        await asyncio.sleep(wait)
