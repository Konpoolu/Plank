"""Messages between the server and the Windows host. See docs/server-host-protocol.md."""

from enum import StrEnum
from typing import Annotated

from pydantic import Field, model_validator

from plank.shared.convention import Convention
from plank.shared.edits import EditOrder
from plank.shared.gears import GearWords
from plank.shared.manifest import Manifest
from plank.shared.schema import Many, ProjectId, Schema, VersionId

MAX_ATTEMPTS = 2
LEASE_SECONDS = 120

# Requests that cannot carry the lease in their body send it in this header
LEASE_HEADER = "Plank-Lease"
# An extraction.json may be this large. The server's normal limit for a request is smaller. A real robot needs
# about 1.3 MB, and checking a file of this size takes the server much memory.
LARGEST_RESULT = 32_000_000

Text = Annotated[str, Field(min_length=1, max_length=500)]
ShortText = Annotated[str, Field(min_length=1, max_length=100)]


class JobType(StrEnum):
    EXTRACT = "extract"
    EDIT = "edit"  # apply an approved proposal to a copy of the version (docs/edits.md)


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"  # the host holds a lease
    DONE = "done"
    FAILED = "failed"  # after MAX_ATTEMPTS


class HostStatus(Schema):
    """POST /api/host/status"""

    worker_version: ShortText
    inventor_running: bool
    signed_in: bool | None  # None when it cannot be told
    inventor_build: ShortText | None
    job_id: ShortText | None = None  # the job in progress
    problem: Text | None = None  # why the host claims no jobs, such as Autodesk being signed out


class Job(Schema):
    """Reply to POST /api/host/jobs/claim, which answers 204 when there is nothing to do"""

    id: ShortText
    type: JobType
    project: ProjectId
    version: VersionId
    attempt: Annotated[int, Field(ge=1, le=MAX_ATTEMPTS)]
    lease_id: ShortText  # new for every claim; a message with an old one is refused
    lease_seconds: Annotated[int, Field(ge=1)] = LEASE_SECONDS  # a duration, as the clocks may disagree
    convention: Convention
    gear_words: GearWords
    edit: EditOrder | None = None  # exactly for an edit job

    @model_validator(mode="after")
    def _edit_only_for_edits(self):
        if (self.type is JobType.EDIT) != (self.edit is not None):
            raise ValueError("an edit job needs its operations, and only an edit job has them")
        return self


class ReleasedManifest(Schema):
    version: VersionId
    manifest: Manifest


class JobFiles(Schema):
    """GET /api/host/jobs/{id}/files, with the lease in a header: everything the workspace must hold.

    The contents are at /api/host/jobs/{id}/files/{sha256}, also with the lease. The host can download
    nothing else, so a stolen host token does not open every file on the server.
    """

    design: ReleasedManifest
    libraries: Many[ReleasedManifest]  # exactly the versions the design was built against


class Heartbeat(Schema):
    """POST /api/host/jobs/{id}/heartbeat"""

    lease_id: ShortText
    step: ShortText  # shown in the portal, such as "downloading files"


class HeartbeatReply(Schema):
    lease_valid: bool  # when false, the host stops: the job is someone else's now


# Success is PUT /api/host/jobs/{id}/result with the bytes of extraction.json as its body and the lease in
# LEASE_HEADER. It is not wrapped in a message, so that the server can save it piece by piece.


class JobFailure(Schema):
    """POST /api/host/jobs/{id}/fail"""

    lease_id: ShortText
    reason: Text  # shown to people: what happened and what to do


class JobFailureReply(Schema):
    will_retry: bool
