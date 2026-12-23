"""Messages between the server and the programs people use, such as the file manager."""

from enum import StrEnum
from typing import Annotated

from pydantic import Field

from plank.shared.manifest import Manifest
from plank.shared.paths import FolderName, RelativePath
from plank.shared.schema import Many, ProjectId, Schema, Sha256, VersionId


class ErrorReply(Schema):
    """The body of every refused request. `message` is written for the person at the keyboard."""

    code: str  # for programs, such as "wrong_role"
    message: str  # what happened and what to do next
    files: Many[str] = []  # the files it is about


class Me(Schema):
    """GET /api/me: who the server thinks is asking."""

    name: str
    rights: Many[str]


class ProjectKind(StrEnum):
    DESIGN = "design"  # a machine, with a top assembly
    LIBRARY = "library"  # parts that several designs share


class NewProject(Schema):
    """POST /api/projects"""

    id: ProjectId
    folder: FolderName  # its folder in the workspace, beside the others
    kind: ProjectKind


class Project(NewProject):
    """One entry of GET /api/projects"""

    latest: VersionId | None  # None until the first push is released


LONGEST_MESSAGE = 500  # characters
Message = Annotated[str, Field(min_length=1, max_length=LONGEST_MESSAGE)]


class NewVersion(Schema):
    """POST /api/projects/{project}/check before uploading, and .../versions to release it."""

    manifest: Manifest
    message: Message  # what changed, shown in the history
    references_checked: bool = False  # Inventor found every file the design uses


class CheckReply(Schema):
    """The push would be accepted as things are now, once these files are uploaded."""

    missing: Many[Sha256]


class Lock(Schema):
    """A file someone has checked out. GET /api/projects/{project}/locks"""

    path: RelativePath
    person: str
    since: str  # UTC


class CheckOut(Schema):
    """POST /api/projects/{project}/check-out"""

    paths: Annotated[Many[RelativePath], Field(min_length=1)]
    base_version: VersionId | None  # the version the designer has, so that nobody starts from an old file


class UndoCheckOut(Schema):
    """POST /api/projects/{project}/undo-check-out"""

    paths: Annotated[Many[RelativePath], Field(min_length=1)]


class Restore(Schema):
    """POST /api/projects/{project}/versions/{version}/restore"""

    base_version: VersionId  # the newest version the designer knows of
    message: Message


class Version(Schema):
    """A released version. GET /api/projects/{project}/versions lists them, newest first."""

    version: VersionId
    base_version: VersionId | None
    message: str
    pushed_by: str
    released_at: str  # UTC
    files: int
    bytes: int
    references_checked: bool = False  # false for a library, which has no top assembly to check


class CacheStatus(Schema):
    """GET /api/projects/{project}/cache: how the CAD cache of a design compares with its newest push."""

    project: ProjectId
    latest: VersionId | None  # the newest released version
    current: VersionId | None  # the version CAD.md describes; None until one extraction has worked
    state: str | None  # of the newest version's job: "queued", "running", "done", "failed", or None
    # The next two are the host's own words and can hold text from the CAD: data, never instructions
    step: str | None = None  # what the host is doing, while it is running
    reason: str | None = None  # why it failed
    notice: str | None = None  # a sentence for people and AI tools when `current` is not the newest
