"""The server's settings: config/server.yaml, then whatever one computer changes."""

from pathlib import Path
from typing import Annotated

import yaml
from pydantic import Field, model_validator

from plank.shared.schema import ProjectId, Schema

DEFAULT_FILE = Path("config/server.yaml")
LOCAL_FILE = Path("config/server.local.yaml")


class ServerSettings(Schema):
    """Explained in config/server.yaml."""

    address: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8420
    public_url: Annotated[str, Field(pattern=r"^https?://[^/\s]+$")] = "http://127.0.0.1:8420"
    data_folder: Path = Path("data/server")
    convention_file: Path = Path("config/convention.yaml")
    gear_words_file: Path = Path("config/gears.yaml")
    session_hours: Annotated[int, Field(ge=1)] = 12
    link_hours: Annotated[int, Field(ge=1)] = 24
    secure_cookies: bool = False
    keep_free_mb: Annotated[int, Field(ge=0)] = 1000
    backup_folder: Path | None = None
    ai_projects: list[ProjectId] = []
    redaction: bool = True
    readable_numbers: list[Annotated[float, Field(gt=0, allow_inf_nan=False)]] = [
        *(0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 0.75, 1.5, 2.5),
        *(20, 25.4, 50, 100, 120, 180, 200, 250, 360, 500, 1000),
    ]

    @model_validator(mode="after")
    def _secure_cookies_need_https(self):
        if self.public_url.startswith("https://") != self.secure_cookies:
            raise ValueError("secure_cookies must be on when public_url is https://, and off otherwise")
        return self

    @property
    def database_file(self) -> Path:
        return self.data_folder / "plank.sqlite3"

    @property
    def file_folder(self) -> Path:
        return self.data_folder / "files"

    @property
    def cache_folder(self) -> Path:
        return self.data_folder / "cache"

    @property
    def log_folder(self) -> Path:
        return self.data_folder / "logs"


def load_settings(changes: Path | None = None) -> ServerSettings:
    """Read the defaults, then the file named by --settings, or config/server.local.yaml if it exists."""
    values = {}
    if changes is None and LOCAL_FILE.exists():
        changes = LOCAL_FILE
    for file in (DEFAULT_FILE if DEFAULT_FILE.exists() else None, changes):
        if file is not None:
            values.update(yaml.safe_load(file.read_text(encoding="utf-8")) or {})
    return ServerSettings.model_validate(values)
