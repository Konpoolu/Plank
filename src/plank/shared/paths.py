"""Checks on file paths that come from another computer.

The host and the designers' PCs create files at these paths, so a bad one could write outside the
workspace. Paths always use "/" and are relative.
"""

import re
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Annotated

from pydantic import AfterValidator

_FORBIDDEN = re.compile(r'[<>:"|?*\\\x00-\x1f]')  # not allowed in Windows file names
_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$")  # Windows device names


@lru_cache(20_000)  # the same folder names come back in every path
def check_name(name: str) -> str:
    """Accept one file or folder name that is safe on Windows and Linux."""
    if not name or name in (".", "..") or "/" in name or _FORBIDDEN.search(name):
        raise ValueError(f"{name!r} is not a valid file or folder name")
    if name.endswith((".", " ")) or _RESERVED.match(name):
        raise ValueError(f"{name!r} cannot be used as a name on Windows")
    return name


def check_path(path: str) -> str:
    """Accept a relative path made only of safe names."""
    for name in path.split("/"):
        check_name(name)
    return path


FolderName = Annotated[str, AfterValidator(check_name)]
RelativePath = Annotated[str, AfterValidator(check_path)]


@lru_cache(20_000)  # every version of a design has mostly the same files, and each is asked for many times
def stem_of(path: str) -> str:
    """The file name without folders and ending: "27ABC-300 Arm" for "27ABC Robot/27ABC-300 Arm.iam"."""
    return PurePosixPath(path).stem


def same_file_key(path: str) -> str:
    """Windows ignores upper and lower case in paths. Compare paths through this."""
    return path.casefold()
