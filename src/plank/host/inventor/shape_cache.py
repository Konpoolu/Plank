"""Remembers the axes of parts between jobs.

Reading every face of a robot takes over a minute, and nearly all parts are the same in the next version.
Equal contents and an equal model state always give equal axes, so those two are the key, together with the
code that works the axes out: after a change to that code, everything is read again without anyone having to
remember it.
"""

import hashlib
import json
import logging
import os
from functools import cache
from pathlib import Path

from pydantic import TypeAdapter

from plank.shared.extraction import MOST_AXES, Axis

log = logging.getLogger("plank.host.inventor")

_AXES = TypeAdapter(list[Axis])


class ShapeCache:
    """Without a folder it remembers nothing."""

    def __init__(self, folder: Path | None):
        self.folder = folder
        if folder:
            folder.mkdir(parents=True, exist_ok=True)

    def get(self, sha256: str, model_state: str | None) -> list[Axis] | None:
        if not self.folder:
            return None
        file = self._file(sha256, model_state)
        try:
            return _AXES.validate_json(file.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            log.warning("reading the shape again, because %s is damaged: %s", file.name, error)
            return None

    def put(self, sha256: str, model_state: str | None, axes: list[Axis]) -> None:
        if not self.folder:
            return
        file = self._file(sha256, model_state)
        new = file.with_suffix(".new")
        new.write_bytes(_AXES.dump_json(axes))
        os.replace(new, file)  # a reader that is stopped here leaves no half file

    def _file(self, sha256: str, model_state: str | None) -> Path:
        key = json.dumps([_code(), MOST_AXES, sha256, model_state]).encode()
        return self.folder / f"{hashlib.sha256(key).hexdigest()}.json"


@cache
def _code() -> str:
    """Changes with every edit of the files that read faces and work out axes."""
    here = Path(__file__).parent
    code = b"".join((here / name).read_bytes() for name in ("calls.py", "reading.py", "shapes.py", "tidy.py"))
    return hashlib.sha256(code.replace(b"\r\n", b"\n")).hexdigest()
