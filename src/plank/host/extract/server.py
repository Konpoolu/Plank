"""The requests to the Plank server (docs/server-host-protocol.md). Nothing here tries again by itself."""

import hashlib
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import ValidationError

from plank.host.extract.errors import (
    JobFailed,
    LeaseLost,
    Refused,
    ResultRefused,
    TokenRefused,
    UnknownReply,
    Unreachable,
    describe,
)
from plank.host.sign_in import SignIn
from plank.shared.api import ErrorReply
from plank.shared.edits import EditResult
from plank.shared.jobs import (
    LEASE_HEADER,
    Heartbeat,
    HeartbeatReply,
    HostStatus,
    Job,
    JobFailure,
    JobFailureReply,
    JobFiles,
)
from plank.shared.manifest import ManifestFile
from plank.shared.schema import Schema

log = logging.getLogger("plank.host.server")

PIECE = 1_000_000  # bytes of a file in memory at a time
# Wait and try again. Tailscale answers 502 while the server restarts; 507 means that its disk is full
BUSY = (429, 499, 502, 503, 504, 507)
GONE = (404, 409, 410)  # the server no longer knows this job as ours


class Damaged(Exception):
    """A file arrived with other contents than it should have."""


class Server:
    def __init__(self, sign_in: SignIn):
        self.address = sign_in.server
        self._http = httpx.Client(
            base_url=sign_in.server,
            headers={"Authorization": f"Bearer {sign_in.token}"},
            timeout=httpx.Timeout(20, connect=10),
            verify=sign_in.server.startswith("https:"),
            trust_env=False,  # never through a proxy, which would see the token
        )

    def close(self) -> None:
        self._http.close()

    def status(self, status: HostStatus) -> None:
        self._send("POST", "/api/host/status", status)

    def next_for_model(self) -> dict | None:
        """The next question for a local model. The server holds this open for a few seconds."""
        reply = self._send("POST", "/api/host/model/next")
        return None if reply.status_code == 204 else reply.json()

    def give_reply(self, number: int, text: str | None) -> None:
        try:
            self._send("POST", f"/api/host/model/{number}/reply", json={"text": text})
        except Refused as error:
            if error.status not in GONE:  # nobody waits for it any more
                raise

    def claim(self) -> Job | None:
        reply = self._send("POST", "/api/host/jobs/claim")
        return None if reply.status_code == 204 else _read(Job, reply)

    def files(self, job: Job) -> JobFiles:
        return _read(JobFiles, self._send("GET", f"/api/host/jobs/{job.id}/files", lease=job))

    def heartbeat(self, job: Job, step: str) -> bool:
        """False when the job is someone else's now."""
        beat = Heartbeat(lease_id=job.lease_id, step=step)
        try:
            reply = self._send("POST", f"/api/host/jobs/{job.id}/heartbeat", beat)
        except Refused as error:
            if error.status in GONE:
                return False
            raise
        return _read(HeartbeatReply, reply).lease_valid

    def send_result(self, job: Job, extraction: bytes) -> None:
        # The server checks the result and makes CAD.md before it answers, so this may take a while
        wait = httpx.Timeout(60, connect=10, read=300)
        address = f"/api/host/jobs/{job.id}/result"
        self._send("PUT", address, lease=job, content=extraction, timeout=wait)

    def send_edited_file(self, job: Job, path: Path, sha256: str) -> None:
        """A file that an edit job changed. Edited parts are small, so it is sent in one piece."""
        wait = httpx.Timeout(60, connect=10, write=300)
        address = f"/api/host/jobs/{job.id}/files/{sha256}"
        self._send("PUT", address, lease=job, content=path.read_bytes(), timeout=wait)

    def send_edit_result(self, job: Job, result: EditResult) -> None:
        """A refusal fails this attempt, as the server checked what was edited and cannot use it."""
        try:
            self._send("PUT", f"/api/host/jobs/{job.id}/edit-result", result)
        except Refused as error:
            if isinstance(error, TokenRefused) or error.status not in (409, 422):
                raise
            raise JobFailed(f"The server did not accept the edit: {error}") from None

    def fail(self, job: Job, reason: str) -> bool:
        """Returns whether the server will try the job again."""
        failure = JobFailure(lease_id=job.lease_id, reason=reason)
        return _read(JobFailureReply, self._send("POST", f"/api/host/jobs/{job.id}/fail", failure)).will_retry

    def download(self, job: Job, file: ManifestFile, target: Path, check: Callable[[], None]) -> None:
        """Write to a temporary file, check it, then give it its name. `check` raises to stop in between."""
        part = target.with_name(target.name + ".part")
        received, found = 0, hashlib.sha256()
        address = f"/api/host/jobs/{job.id}/files/{file.sha256}"
        try:
            with self._http.stream("GET", address, headers=_lease(job)) as reply:
                if reply.status_code != 200:
                    reply.read()
                    raise _refusal(reply)
                with part.open("wb") as opened:
                    for piece in reply.iter_raw(PIECE):
                        check()
                        received += len(piece)
                        if received > file.size:
                            raise Damaged(file.path)
                        opened.write(piece)
                        found.update(piece)
        except httpx.TransportError as error:
            raise Unreachable(type(error).__name__) from error
        if received != file.size or found.hexdigest() != file.sha256:
            raise Damaged(file.path)
        part.replace(target)

    def _send(self, method: str, address: str, body: Schema | None = None, lease: Job | None = None, **how):
        headers = _lease(lease) if lease else {}
        if body is not None:
            how["content"] = body.model_dump_json()
            headers["Content-Type"] = "application/json"
        try:
            reply = self._http.request(method, address, headers=headers, **how)
        except httpx.TransportError as error:
            raise Unreachable(type(error).__name__) from error
        if reply.status_code not in (200, 204):
            raise _refusal(reply)
        return reply


def _lease(job: Job) -> dict[str, str]:
    return {LEASE_HEADER: job.lease_id}


def _read[T: Schema](kind: type[T], reply: httpx.Response) -> T:
    try:
        return kind.model_validate_json(reply.content)
    except ValidationError as error:
        # Without the values: they can be names from a design
        log.error("unexpected reply: %s", describe(error))
        raise UnknownReply(
            "The server answered with something this worker does not know, so they are different versions of"
            " Plank. Update Plank on the Windows host and start the worker again."
        ) from None


def _refusal(reply: httpx.Response) -> Exception:
    status = reply.status_code
    try:
        error = ErrorReply.model_validate_json(reply.content)
        code, message = error.code, error.message
    except ValidationError:
        code, message = "", f"Something answered, but not as a Plank server should (status {status})."
    if status in BUSY:
        return Unreachable(message)
    if code == "lease_lost":
        return LeaseLost()
    if code == "bad_result":
        return ResultRefused(message, status)
    return (TokenRefused if status in (401, 403) else Refused)(message, status)
