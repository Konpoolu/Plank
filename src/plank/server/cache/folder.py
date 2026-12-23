"""The rendered versions on disk: data_folder/cache/<project>/<version>/...

The folder does not know which versions are released. After an older backup was restored it can hold versions
that were lost, also under a number that is used again. So each version carries the hash of its manifest in
the file MANIFEST, and jobs/status.py shows only those that are the released ones.

A version is written into the folder `.new` and gets its own name only when it is complete and on the disk.
So a folder with a version's name is always whole. Replacing an earlier try takes two renames, because no
system can swap two folders in one step; a power cut between them is repaired at the next start.

Only one program may use the folder: the locks below work inside one program only.
"""

import os
import shutil
import threading
import time
from collections import Counter, OrderedDict
from pathlib import Path

from pydantic import TypeAdapter

from plank.server.errors import disk_full
from plank.shared.paths import check_path, same_file_key
from plank.shared.schema import ProjectId, VersionId

MANIFEST = "manifest-sha256.txt"  # in every version
NEW = ".new"
OLD = ".old-"  # and then the version: an earlier try that is being replaced

MOST_REMEMBERED = 40_000_000  # characters of files kept in memory, the last used ones

_project_id = TypeAdapter(ProjectId)
_version_id = TypeAdapter(VersionId)

_one_writer = threading.Lock()
_swap = threading.Lock()  # held for moments only, so that no reader looks between two renames


class CacheFolder:
    """data_folder/cache/<project>/<version>/..."""

    def __init__(self, root: Path, keep_free: int = 0):
        self.root, self.keep_free = root, keep_free
        self._published: Counter[tuple[str, str]] = Counter()
        # (project, version, path) -> where it is, its size and time when it was read, and its text
        self._texts: OrderedDict[tuple[str, str, str], tuple[str, tuple, str]] = OrderedDict()
        self._remembered = 0  # characters
        root.mkdir(parents=True, exist_ok=True)
        with _one_writer:
            for project in sorted(root.iterdir()):
                if project.is_dir() and _is_valid(_project_id, project.name):
                    _repair(project)

    def publish(self, project: str, version: str, files: dict[str, str]) -> None:
        """Write a whole version and only then let readers see it. Replaces an earlier try completely.

        Survives a power cut at any moment. Refused when the disk would become too full, as for a push.
        """
        _project_id.validate_python(project)
        _version_id.validate_python(version)
        if not files or len({same_file_key(check_path(path)) for path in files}) != len(files):
            raise ValueError("a version needs files, and no two may have the same name")
        folder, size = self.root / project, sum(len(text.encode("utf-8")) for text in files.values())
        with _one_writer:
            if shutil.disk_usage(self.root).free - size < self.keep_free:
                raise disk_full()
            folder.mkdir(exist_ok=True)
            _repair(folder)
            for path, text in files.items():
                _write(folder / NEW / path, text)
            _save_to_disk()
            with _swap:
                _put_in_place(folder, version)
                self._published[project, version] += 1
                for key in [key for key in self._texts if key[:2] == (project, version)]:
                    self._forget(key)
            _save_to_disk()
            shutil.rmtree(folder / f"{OLD}{version}", ignore_errors=True)  # if it fails: at the next repair

    def state_of(self, project: str, version: str) -> int:
        """Changes whenever this program publishes the version, also when it does so again."""
        with _swap:
            return self._published[project, version]

    def has(self, project: str, version: str) -> bool:
        with _swap:
            folder = self._find(project, version)
            return folder is not None and folder.is_dir()

    def read(self, project: str, version: str, path: str) -> str | None:
        """One file of a published version, or None. `path` comes from a stranger, so it may be hostile.

        A file that did not change since it was read is not read again. The same text object comes back, so
        those who work something out from it (context/markdown.py) can recognise it at once.
        """
        key = (project, version, path)
        with _swap:
            if known := self._texts.get(key):  # only a name that _find accepted before is in here
                if _state(known[0]) == known[1]:
                    self._texts.move_to_end(key)
                    return known[2]
                self._forget(key)
            file = self._find(project, version, path)
            if file is None or not file.is_file():
                return None
            state = _state(str(file))
            # Bytes, because reading as text would change line ends
            text = file.read_bytes().decode("utf-8")
            if state is not None:
                self._texts[key] = (str(file), state, text)
                self._remembered += len(text)
                while self._remembered > MOST_REMEMBERED:
                    self._forget(next(iter(self._texts)))
            return text

    def _forget(self, key: tuple[str, str, str]) -> None:
        self._remembered -= len(self._texts.pop(key)[2])

    def _find(self, project: str, version: str, path: str | None = None) -> Path | None:
        """The real place of a version or of a file in it. None unless it is exactly where its name says.

        Comparing with the resolved path refuses links to other places, `..`, and other spellings that Windows
        accepts for the same file.
        """
        if not (_is_valid(_project_id, project) and _is_valid(_version_id, version)):
            return None
        try:
            names = check_path(path).split("/") if path is not None else []
            expected = self.root.resolve().joinpath(project, version, *names)
            return expected if str(expected.resolve(strict=True)) == str(expected) else None
        except (OSError, ValueError):  # not there, or a name that cannot exist
            return None


def _state(file: str) -> tuple | None:
    """Changes when the file is written again or replaced by another. None if it is not there."""
    try:
        found = os.stat(file)
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size, found.st_ino


def _is_valid(kind: TypeAdapter, text: str) -> bool:
    try:
        kind.validate_python(text)
    except ValueError:
        return False
    return True


# --- Writing ------------------------------------------------------------------------------------------


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("wb") as opened:
        opened.write(text.encode("utf-8"))
        if not hasattr(os, "sync"):
            opened.flush()
            os.fsync(opened.fileno())


def _save_to_disk() -> None:
    """Wait until everything written and renamed so far is really on the disk.

    Linux does this for all files at once, folders included. Windows, used only for development, has no such
    call, so there each file waits for itself.
    """
    if hasattr(os, "sync"):
        os.sync()


def _put_in_place(folder: Path, version: str) -> None:
    final, old = folder / version, folder / f"{OLD}{version}"
    replaces = final.exists()
    if replaces:
        _rename(final, old)
    try:
        _rename(folder / NEW, final)
    except OSError:
        if replaces:
            _rename(old, final)  # the earlier try is better than nothing
        raise


def _rename(source: Path, target: Path) -> None:
    """Windows refuses for a moment while a virus scanner looks at a new file, so there it tries again."""
    for wait in (0.05, 0.1, 0.2, 0.5, 1.0):
        try:
            return os.replace(source, target)
        except PermissionError:
            time.sleep(wait)
    os.replace(source, target)


# --- After a power cut --------------------------------------------------------------------------------


def _repair(folder: Path) -> None:
    """Finish or undo what an interrupted publish left behind."""
    if (folder / NEW).exists():
        shutil.rmtree(folder / NEW)
    for old in sorted(folder.glob(f"{OLD}*")):
        final = folder / old.name.removeprefix(OLD)
        if final.exists():
            shutil.rmtree(old)
        else:
            _rename(old, final)  # the power went between the two renames
