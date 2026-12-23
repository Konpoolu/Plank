"""Talks to the Plank server. Every refusal and every network fault becomes a Problem with a clear message."""

import hashlib
import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from pydantic import TypeAdapter, ValidationError

from plank.client.errors import Problem, ServerRefused
from plank.client.home import SignIn
from plank.client.progress import size_text
from plank.shared.api import (
    CheckOut,
    CheckReply,
    ErrorReply,
    Lock,
    Me,
    NewProject,
    NewVersion,
    Project,
    Restore,
    UndoCheckOut,
    Version,
)
from plank.shared.convention import Convention
from plank.shared.manifest import Manifest, ManifestFile
from plank.shared.schema import Schema

log = logging.getLogger("plank.client.server")

PIECE = 1_000_000  # bytes of a file in memory at a time
TRANSFERS = 4  # files on their way at the same time; 8 was no faster (docs/file-manager-results.md)
WAITS = (1, 3, 8)  # seconds before trying again after a network fault
Moved = Callable[[int], None]  # called with the number of bytes just sent or received


class _Damaged(httpx.TransportError):
    """A file arrived with other contents than it should have."""


class _Away(httpx.TransportError):
    """A proxy such as Tailscale answers for the server while that starts again."""


class Server:
    def __init__(self, sign_in: SignIn):
        if not re.fullmatch("[!-~]+", sign_in.token):
            raise Problem(
                "This is not a whole Plank token. Copy it again from the Tokens page, then sign in again."
            )
        self.address = sign_in.server
        self._http = httpx.Client(
            base_url=sign_in.server,
            headers={"Authorization": f"Bearer {sign_in.token}"},
            timeout=httpx.Timeout(60, connect=10, read=300),  # a release waits for the server's disk
            verify=sign_in.server.startswith("https:"),  # loading certificates is slow; only HTTPS needs them
            trust_env=False,  # the server is on the local network, never behind a proxy
        )

    def close(self) -> None:
        self._http.close()

    # --- Questions and answers ---

    def me(self) -> Me:
        return _read(Me, self._ask("GET", "/api/me").content)

    def convention(self) -> Convention:
        return _read(Convention, self._ask("GET", "/api/convention").content)

    def projects(self) -> list[Project]:
        return _read(list[Project], self._ask("GET", "/api/projects").content)

    def find_project(self, name: str) -> Project | None:
        """None for a project that was added on this PC and never pushed."""
        return next((p for p in self.projects() if p.id.casefold() == name.casefold()), None)

    def project(self, name: str) -> Project:
        if found := self.find_project(name):
            return found
        raise Problem(f"The server has no project named {name}. See the list with: plank projects")

    def create_project(self, new: NewProject) -> Project:
        return _read(Project, self._ask("POST", "/api/projects", new).content)

    def versions(self, project: str) -> list[Version]:
        reply = self._ask("GET", f"/api/projects/{project}/versions")
        return _read(list[Version], reply.content)

    def manifest(self, project: str, version: str) -> Manifest:
        reply = self._ask("GET", f"/api/projects/{project}/versions/{version}/manifest")
        return _read(Manifest, reply.content)

    def check(self, new: NewVersion) -> CheckReply:
        reply = self._ask("POST", f"/api/projects/{new.manifest.project}/check", new)
        return _read(CheckReply, reply.content)

    def release(self, new: NewVersion) -> Version:
        """Safe to repeat: the server recognises a push it has already released."""
        reply = self._ask("POST", f"/api/projects/{new.manifest.project}/versions", new)
        return _read(Version, reply.content)

    def restore(self, project: str, version: str, wanted: Restore) -> Version:
        reply = self._ask("POST", f"/api/projects/{project}/versions/{version}/restore", wanted)
        return _read(Version, reply.content)

    def locks(self, project: str) -> list[Lock]:
        reply = self._ask("GET", f"/api/projects/{project}/locks")
        return _read(list[Lock], reply.content)

    def check_out(self, project: str, paths: list[str], base: str | None) -> None:
        self._ask("POST", f"/api/projects/{project}/check-out", CheckOut(paths=paths, base_version=base))

    def undo_check_out(self, project: str, paths: list[str]) -> None:
        self._ask("POST", f"/api/projects/{project}/undo-check-out", UndoCheckOut(paths=paths))

    # --- Files ---

    def upload(self, source: Path, file: ManifestFile, moved: Moved) -> None:
        def attempt():
            sent, found = 0, hashlib.sha256()

            def pieces():
                nonlocal sent
                with source.open("rb") as opened:
                    while piece := opened.read(PIECE):
                        found.update(piece)
                        last = sent + len(piece) >= file.size
                        if sent + len(piece) > file.size or (last and found.hexdigest() != file.sha256):
                            raise _changed(file.path)
                        yield piece
                        sent += len(piece)
                        moved(len(piece))
                if sent != file.size:
                    raise _changed(file.path)

            try:
                headers = {"Content-Length": str(file.size)}
                self._send("PUT", f"/api/files/{file.sha256}", content=pieces(), headers=headers)
            except BaseException:
                moved(-sent)  # this attempt does not count towards the progress
                raise

        try:
            self._keep_trying(attempt)
        except OSError as error:
            raise unreadable(file.path, error) from error
        except Problem as problem:
            if not isinstance(problem.__cause__, httpx.TransportError) or not self._answers():
                raise
            # Behind a proxy such as Tailscale Funnel, a server that refuses a large upload before reading it,
            # because its disk is full or the file is too large, looks like a cut connection (K77)
            raise Problem(
                f"The Plank server answers, but sending this file was cut off {len(WAITS) + 1} times. Either"
                f" this connection is too poor for {size_text(file.size)}, or the server refused the file,"
                " for example because its disk is full. Nothing was released. Tell an admin: the server's log"
                " says whether it refused.",
                [file.path],
            ) from problem

    def download(self, file: ManifestFile, target: Path, moved: Moved) -> None:
        """Write to a temporary file, check it, then give it its name."""
        part = target.with_name(target.name + ".part")

        def attempt():
            received, found = 0, hashlib.sha256()
            try:
                with self._http.stream("GET", f"/api/files/{file.sha256}") as reply:
                    if reply.status_code != 200:
                        reply.read()
                        refusal = _refusal(reply)
                        refusal.files = refusal.files or [file.path]  # the server knows only the hash
                        raise refusal
                    with part.open("wb", buffering=PIECE) as opened:
                        for piece in reply.iter_raw():  # as it arrives; collecting it here first is slower
                            opened.write(piece)
                            found.update(piece)
                            received += len(piece)
                            moved(len(piece))
                        opened.flush()
                        os.fsync(opened.fileno())
                if found.hexdigest() != file.sha256:
                    raise _Damaged(file.path)
            except BaseException:
                moved(-received)
                raise
            os.replace(part, target)

        self._keep_trying(attempt)

    # --- How requests are sent ---

    def _ask(self, method: str, address: str, body: Schema | None = None) -> httpx.Response:
        options = {}
        if body is not None:
            options = {"content": body.model_dump_json(), "headers": {"Content-Type": "application/json"}}
        return self._keep_trying(lambda: self._send(method, address, **options))

    def _send(self, method: str, address: str, **options) -> httpx.Response:
        reply = self._http.request(method, address, **options)
        if reply.status_code not in (200, 204):
            raise _refusal(reply)
        return reply

    def _answers(self) -> bool:
        try:
            self._send("GET", "/api/me")
        except (httpx.TransportError, Problem):
            return False
        return True

    def _keep_trying(self, attempt: Callable):
        """Every request may be repeated: reading changes nothing, and the server ignores repeated pushes."""
        for wait in (*WAITS, None):
            try:
                return attempt()
            except httpx.TransportError as error:
                log.warning("network fault: %s", type(error).__name__)
                if wait is None and isinstance(error, _Damaged):
                    raise Problem(
                        "This file arrives damaged every time. Tell an admin: the server's copy may be"
                        " damaged, and the backup can repair it.",
                        [str(error)],
                    ) from error
                if wait is None:
                    raise Problem(
                        f"The Plank server at {self.address} cannot be reached, or the connection was lost."
                        " Check that this PC is on the right network and that the server is running, then do"
                        " the same again. Nothing that had already arrived is sent twice."
                    ) from error
                time.sleep(wait)
            except httpx.InvalidURL as error:
                raise Problem(f"{self.address} is not a web address. Sign in again.") from error


def _read[T](kind: type[T], content: bytes) -> T:
    try:
        return TypeAdapter(kind).validate_json(content)
    except ValidationError as error:
        log.error("unexpected reply: %s", error)
        raise Problem(
            "The server answered with something this file manager does not know, so they are different"
            " versions of Plank. Update Plank on this PC, then do this again."
        ) from error


def _refusal(reply: httpx.Response) -> Problem:
    try:
        error = ErrorReply.model_validate_json(reply.content)
    except ValidationError:
        if reply.status_code in (502, 503, 504):
            raise _Away(f"status {reply.status_code}") from None
        log.error("unexpected reply, status %s", reply.status_code)
        return Problem(
            f"Something answered at {reply.url.scheme}://{reply.url.netloc.decode()}, but not as a Plank"
            f" server should (status {reply.status_code}). Check the server address and sign in again."
        )
    log.warning("the server refused: %s: %s", error.code, error.message)
    return ServerRefused(error.code, error.message, error.files)


def _changed(path: str) -> Problem:
    return Problem(f"{path} changed during the push. Finish saving in Inventor, then push again.")


def unreadable(path: str, error: OSError) -> Problem:
    if isinstance(error, PermissionError):
        return Problem(f"{path} is in use by another program. Save and close it there, then do this again.")
    if isinstance(error, FileNotFoundError):
        return Problem(f"{path} disappeared while Plank was working. Do this again.")
    return Problem(f"{path} cannot be read: {error.strerror}. Check the disk, then do this again.")
