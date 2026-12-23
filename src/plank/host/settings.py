"""The worker's settings: config/host.yaml, then whatever one computer changes."""

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field

from plank.shared.schema import Schema

DEFAULT_FILE = Path("config/host.yaml")
LOCAL_FILE = Path("config/host.local.yaml")

Positive = Annotated[float, Field(gt=0)]


class HostSettings(Schema):
    """Explained in config/host.yaml."""

    server: str | None = None
    data_folder: Path = Path("data/host")
    time_limit_minutes: Positive = 15
    claim_seconds: Positive = 5
    report_seconds: Positive = 30
    longest_wait_seconds: Positive = 60
    check_inventor_minutes: Positive = 5
    model: str = ""
    model_server: Literal["ollama", "llama.cpp"] = "ollama"
    model_address: Annotated[str, Field(pattern=r"^http://(127\.0\.0\.1|localhost):\d+$")] = (
        "http://127.0.0.1:11434"
    )
    model_program: str = "llama-server"
    model_arguments: list[str] = []
    model_answer_start: str = ""
    model_reply_seconds: Positive = 90
    keep_free_mb: Annotated[int, Field(ge=0)] = 2000

    @property
    def log_folder(self) -> Path:
        return self.data_folder / "logs"


def load_settings(changes: Path | None = None) -> HostSettings:
    """Read the defaults, then the file named by --settings, or config/host.local.yaml if it exists."""
    values = {}
    if changes is None and LOCAL_FILE.exists():
        changes = LOCAL_FILE
    for file in (DEFAULT_FILE if DEFAULT_FILE.exists() else None, changes):
        if file is not None:
            values.update(yaml.safe_load(file.read_text(encoding="utf-8")) or {})
    return HostSettings.model_validate(values)
