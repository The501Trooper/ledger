"""Container entrypoint: JSON logs, back up and migrate, then serve on 0.0.0.0:8000."""

import uvicorn

from ledger.config import Settings
from ledger.logs import configure_logging
from ledger.migrations import migrate


def main() -> None:
    configure_logging()
    settings = Settings()
    settings.ensure_dirs()
    migrate(settings)  # backs up first when the database is behind (spec §8)
    uvicorn.run("ledger.main:create_app", factory=True, host="0.0.0.0", port=8000, log_config=None)


if __name__ == "__main__":
    main()
