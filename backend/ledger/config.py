from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration. Env vars use the LEDGER_ prefix (e.g. LEDGER_DATA_DIR)."""

    model_config = SettingsConfigDict(env_prefix="LEDGER_")

    data_dir: Path = REPO_ROOT / "data"
    static_dir: Path | None = None
    # Backups (spec §8, plan M8). Nightly and manual copies keep `backup_keep` each.
    backup_keep: int = Field(30, ge=1)
    backup_hour: int = Field(3, ge=0, le=23)  # local time (TZ) of the nightly backup
    backup_nightly: bool = True
    # A second copy (NAS). None: use /backup when it is a mount point.
    backup_copy_dir: Path | None = None

    @property
    def backup_mirror(self) -> Path | None:
        if self.backup_copy_dir is not None:
            return self.backup_copy_dir
        nas = Path("/backup")
        return nas if nas.is_mount() else None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ledger.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.uploads_dir, self.staging_dir, self.backups_dir):
            d.mkdir(parents=True, exist_ok=True)
