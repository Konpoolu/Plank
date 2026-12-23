"""Receives extraction.json from the Windows host, checks it and publishes the CAD cache made from it.

The steps, so that a stop at any moment does no harm:
1. The bytes go to a temporary file, which is always deleted.
2. They must describe exactly the version of the job. The host is trusted to read, not to be up to date.
3. The cache is rendered, published, and only then is the job marked done. If the server stops in between, the
   lease ends, the job runs again and gives the same files.
"""

import asyncio
import errno
import logging
import sqlite3
import threading
import traceback
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from pydantic import ValidationError

from plank.server import cache
from plank.server.api.accounts import Caller
from plank.server.api.bodies import NotOrdinary, read_json
from plank.server.database import Database
from plank.server.errors import Refused, disk_full
from plank.server.files import versions
from plank.server.files.store import FileStore
from plank.server.files.versions import version_id
from plank.server.jobs import queue
from plank.shared.convention import Convention
from plank.shared.extraction import Extraction
from plank.shared.jobs import LARGEST_RESULT
from plank.shared.manifest import Manifest
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.server.jobs")

LONGEST_REASON = 500
MOST_MISTAKES = 100  # that are worth listing
MOST_VALUES = 2_500_000  # in the whole file. With our own spacing, the largest file has about half as many
WRONG_FORM = "The extraction does not have the right form, so nothing was published."
_one_at_a_time = threading.Lock()  # a large result needs a lot of memory while it is checked
LOOK_AGAIN = 0.2  # seconds


class BadResult(Exception):
    """This result cannot be used. The text is shown to people, and never logged."""


class ResultFolder:
    """Beside the data and not in /tmp, which can be small or another disk."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._busy: set[int] = set()  # jobs whose result is on its way or being checked
        folder.mkdir(parents=True, exist_ok=True)
        for left_over in folder.iterdir():  # from results that a crash cut off
            left_over.unlink()

    @contextmanager
    def only_one(self, job: int) -> Iterator[None]:
        """Refuse a second result of the same job while the first is busy, so that they cannot pile up.

        A worker whose connection broke meets this too. It tries again, and then hears that the job is done.
        """
        if job in self._busy:
            raise Refused(503, "busy", "A result of this job is already being checked. Try again soon.")
        self._busy.add(job)
        try:
            yield
        finally:
            self._busy.discard(job)

    def receive(self, store: FileStore, announced: int) -> "IncomingResult":
        _need_allowed_size(announced)
        store.need_space(announced)
        return IncomingResult(store, self.folder / uuid.uuid4().hex)


class IncomingResult:
    """One result being received, piece by piece. Use with `with`: the file is gone afterwards."""

    def __init__(self, store: FileStore, path: Path):
        self._store, self.path, self._size = store, path, 0

    def __enter__(self) -> "IncomingResult":
        self._file = self.path.open("xb")
        return self

    def __exit__(self, *_) -> None:
        self._file.close()
        self.path.unlink(missing_ok=True)

    def write(self, piece: bytes) -> None:
        self._size += len(piece)
        _need_allowed_size(self._size)
        self._store.need_space(len(piece))
        try:
            self._file.write(piece)
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise disk_full() from error
            raise

    def read(self) -> bytes:
        self._file.flush()
        return self.path.read_bytes()


@asynccontextmanager
async def turn_to_check() -> AsyncIterator[None]:
    """Results of different jobs wait here for each other, without keeping a thread from other requests."""
    while not _one_at_a_time.acquire(blocking=False):
        await asyncio.sleep(LOOK_AGAIN)
    try:
        yield
    finally:
        _one_at_a_time.release()


def accept(
    db: Database,
    folder: cache.CacheFolder,
    convention: Convention,
    job: int,
    lease: str,
    host: Caller,
    incoming: IncomingResult,
) -> None:
    """Check the result, publish its cache and finish the job. Raises BadResult if it cannot be used.

    Only within `turn_to_check`.
    """
    try:
        _accept(db, folder, convention, job, lease, host, incoming)
    except (BadResult, Refused, sqlite3.Error):
        raise
    except Exception as error:  # a mistake in our own code must end the attempt, not leave it hanging
        # Only the kind of problem and the places in our code: the text can hold names from the CAD
        steps = traceback.extract_tb(error.__traceback__)
        places = " > ".join(f"{Path(step.filename).name}:{step.lineno}" for step in steps)
        kind = type(error).__name__
        log.error("job %s could not be turned into a CAD cache: %s at %s", job, kind, places)
        raise BadResult(
            f"The server could not turn the extraction into a CAD cache ({kind}). Its log says where. If"
            " its disk is full, make space first."
        ) from None


def _accept(db, folder, convention, job, lease, host, incoming) -> None:
    with db.write() as con:
        if queue.already_delivered(con, job, lease, host):
            return  # sent again while the first was being checked
        row = queue.need_lease(con, job, lease, host)
        if row["proposal"] is not None:
            raise BadResult("This is an edit job. Its result goes to /edit-result, not to /result.")
        queue.renew(con, job, lease, host, "checking the result")  # our work must not cost the host its job
        project, version = row["project"], version_id(row["number"])
        places = queue.design_and_libraries(con, row)
        design, *libraries = [versions.read_manifest(con, name, version_id(n)) for name, n in places]
        pushed_by = next(v.pushed_by for v in versions.list_versions(con, project) if v.version == version)
    extraction = _parse(incoming)
    _check(extraction, project, version, design, libraries)
    release = cache.Release(pushed_by=pushed_by, libraries=design.libraries)
    files = cache.render(extraction, release, convention) | {cache.MANIFEST: extraction.manifest_sha256}
    with db.read() as con:
        queue.need_lease(con, job, lease, host)  # a late result must not touch the cache
    folder.publish(project, version, files)
    with db.write() as con:
        queue.finish(con, job, lease, host)


def _parse(incoming: IncomingResult) -> Extraction:
    text = incoming.read()
    try:
        read_json(text, MOST_VALUES)
    except NotOrdinary as problem:
        raise BadResult(f"{WRONG_FORM} {problem}") from None
    except (ValueError, RecursionError):
        raise BadResult(f"{WRONG_FORM} It is not proper JSON.") from None
    try:
        return Extraction.model_validate_json(text)
    except ValidationError as error:
        raise BadResult(f"{WRONG_FORM} {_describe(error)}") from None


def _describe(error: ValidationError) -> str:
    """The first mistakes. Pydantic can only list all of them, and for millions that needs many GB."""
    if error.error_count() > MOST_MISTAKES:
        return f"It has {error.error_count()} mistakes."
    # Not pydantic's own text: it repeats what was sent
    found = error.errors(include_url=False, include_context=False, include_input=False)[:3]
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'the file'}: {e['msg']}" for e in found)


def _check(
    extraction: Extraction, project: str, version: str, design: Manifest, libraries: list[Manifest]
) -> None:
    """It must describe this version, made only from the files of this version."""
    sent = (extraction.project, extraction.version, extraction.manifest_sha256)
    if sent != (project, version, design.sha256()):
        raise BadResult("The extraction belongs to another version or another list of files.")
    known = {
        same_file_key(f"{manifest.folder}/{file.path}"): file.sha256
        for manifest in (design, *libraries)
        for file in manifest.files
    }
    for document in extraction.documents:
        expected = known.get(same_file_key(document.path))
        if expected is None:
            raise BadResult(
                f"The extraction describes '{document.path}', which is not in this version or its libraries."
            )
        if document.sha256 != expected:
            raise BadResult(f"The extraction read other contents of '{document.path}' than were pushed.")
    top = next(d for d in extraction.documents if d.key == extraction.top_assembly)
    if same_file_key(top.path) != same_file_key(f"{design.folder}/{design.top_assembly}"):
        raise BadResult(f"The extraction started from '{top.path}', not from the design's top assembly.")


def refuse(db: Database, job: int, lease: str, host: Caller, problem: BadResult) -> Refused:
    """End the attempt, and make the reply that says so. The cache of earlier versions stays."""
    reason = str(problem)[:LONGEST_REASON]
    with db.write() as con:
        queue.fail(con, job, lease, host, reason)
    return Refused(422, "bad_result", reason)


def _need_allowed_size(size: int) -> None:
    if size > LARGEST_RESULT:
        raise BadResult(f"The extraction is larger than {LARGEST_RESULT / 1e6:.0f} MB, which is the limit.")
