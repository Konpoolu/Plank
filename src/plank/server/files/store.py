"""CAD files on disk, each named by the SHA-256 of its contents.

The same contents are kept once, however many versions use them. A file gets its final name only after its
hash has been checked here, so anything with a final name is complete. Nothing is ever changed or deleted.
"""

import errno
import hashlib
import os
import shutil
import uuid
from pathlib import Path

from plank.server.errors import Refused, disk_full


class FileStore:
    def __init__(self, folder: Path, keep_free: int = 0):
        self.folder = folder
        self.keep_free = keep_free
        self._incoming = folder / "incoming"
        self._incoming.mkdir(parents=True, exist_ok=True)
        for left_over in self._incoming.iterdir():  # from uploads that a crash cut off
            left_over.unlink()

    def path(self, sha256: str) -> Path:
        return self.folder / sha256[:2] / sha256

    def has(self, sha256: str, size: int) -> bool:
        """The size is compared too: after a power cut, a file that was just written can be empty."""
        try:
            return self.path(sha256).stat().st_size == size
        except FileNotFoundError:
            return False

    def receive(self, sha256: str, announced: int) -> "Upload":
        self.need_space(announced)
        return Upload(self, sha256, self._incoming / uuid.uuid4().hex)

    def need_space(self, size: int) -> None:
        if shutil.disk_usage(self.folder).free - size < self.keep_free:
            raise disk_full()

    def save_to_disk(self) -> None:
        """Wait until everything received is really on the disk. Called just before a release is recorded.

        Once per release is much faster than once per file. Windows, used only for development, has no such
        call, so there each upload waits for itself.
        """
        if hasattr(os, "sync"):
            os.sync()


class Upload:
    """One file being received, piece by piece. Use with `with`: unless finished, nothing is kept."""

    def __init__(self, store: FileStore, sha256: str, path: Path):
        self._store, self._expected, self._path = store, sha256, path
        self._hash = hashlib.sha256()

    def __enter__(self) -> "Upload":
        self._file = self._path.open("xb")
        return self

    def __exit__(self, *_) -> None:
        self._file.close()
        self._path.unlink(missing_ok=True)

    def write(self, piece: bytes) -> None:
        self._store.need_space(len(piece))
        try:
            self._file.write(piece)
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise disk_full() from error
            raise
        self._hash.update(piece)

    def finish(self) -> None:
        """Check the contents against the name, then give the file that name in one step."""
        if self._hash.hexdigest() != self._expected:
            raise Refused(
                422,
                "damaged",
                "A file arrived different from what was announced. It changed during the push, or was"
                " damaged on the way. Save and close it in Inventor, then push again.",
            )
        try:
            self._file.flush()
            if not hasattr(os, "sync"):
                os.fsync(self._file.fileno())
            self._file.close()
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise disk_full() from error
            raise
        target, size = self._store.path(self._expected), self._path.stat().st_size
        target.parent.mkdir(exist_ok=True)
        try:
            os.replace(self._path, target)
        except PermissionError:
            # Windows refuses while someone downloads the same contents; then we have them already
            if not self._store.has(self._expected, size):
                raise
