"""The designer's workspace: the folder that holds the projects side by side, and what Plank notes about them.

workspace/
  .plank/               Plank's notes and unfinished downloads
  FRC Parts Library/    a project
  27ABC Robot/          another
"""

import fnmatch
import hashlib
import os
import re
import stat
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from plank.client.errors import Problem
from plank.client.server import unreadable
from plank.shared.api import ProjectKind
from plank.shared.convention import FileRules
from plank.shared.manifest import LibraryVersion, ManifestFile
from plank.shared.paths import FolderName, RelativePath, check_path, same_file_key
from plank.shared.schema import ProjectId, Schema, Sha256, VersionId, canonical_json

NOTES = ".plank"
LOOKED_AT_ONCE = 100  # files whose size and time one thread asks for
HASHERS = 8  # files read at the same time; hashing leaves Python's lock, so this uses several cores


class Seen(Schema):
    """A file as it was when we last hashed it. While its size and time stay the same, so does its hash."""

    size: int
    modified: int  # nanoseconds
    sha256: Sha256


class ProjectNotes(Schema):
    """What Plank remembers about one project on this PC: .plank/PROJECT.json"""

    schema_version: int = 1
    project: ProjectId
    folder: FolderName
    kind: ProjectKind
    base: VersionId | None = None  # the version the local files were last made equal to
    files: list[ManifestFile] = []  # the files of that version
    top_assembly: RelativePath | None = None
    libraries: list[LibraryVersion] = []  # as that version names them
    uses: list[ProjectId] | None = None  # libraries the designer chose since then; None means the same ones
    only: list[RelativePath] | None = None  # selective sync: these files and folders; None means everything
    seen: dict[str, Seen] = {}


def is_selected(path: str, only: list[str] | None) -> bool:
    if only is None:
        return True
    key = same_file_key(path)
    return any(key == same_file_key(o) or key.startswith(same_file_key(o) + "/") for o in only)


class Workspace:
    def __init__(self, folder: Path):
        self.folder = folder.resolve()
        self.notes = self.folder / NOTES

    @classmethod
    def find(cls, start: Path) -> "Workspace | None":
        """The nearest folder at or above `start` that Plank already uses."""
        for folder in (start.resolve(), *start.resolve().parents):
            if (folder / NOTES).is_dir():
                return cls(folder)
        return None

    @contextmanager
    def alone(self):
        """Let only one Plank work here at a time. Windows ends the lock by itself if Plank crashes."""
        self.notes.mkdir(parents=True, exist_ok=True)
        with (self.notes / "lock").open("a+b") as file:
            try:
                _lock(file)
            except OSError:
                raise Problem(
                    "Plank is already working in this workspace, perhaps in another window. Wait until it is"
                    " done."
                ) from None
            yield

    # --- Notes ---

    def load(self, project: str) -> ProjectNotes:
        try:
            return ProjectNotes.model_validate_json(self._notes_file(project).read_bytes())
        except FileNotFoundError:
            raise Problem(
                f"{project} is not in this workspace yet. Get it with: plank pull {project}"
            ) from None
        except ValueError as error:
            raise Problem(
                f"Plank's notes about {project} are damaged: {self._notes_file(project)}. Your CAD files are"
                f" fine. Delete that file, then run: plank pull {project}"
            ) from error

    def save(self, notes: ProjectNotes) -> None:
        self.notes.mkdir(parents=True, exist_ok=True)
        file = self._notes_file(notes.project)
        new = file.with_suffix(".new")
        with new.open("w", encoding="utf-8", newline="\n") as opened:
            opened.write(canonical_json(notes))
            opened.flush()
            os.fsync(opened.fileno())
        os.replace(new, file)

    def projects(self) -> list[str]:
        return sorted(file.stem for file in self.notes.glob("*.json"))

    def _notes_file(self, project: str) -> Path:
        return self.notes / f"{project}.json"

    # --- Files ---

    def has_folder(self, project: ProjectNotes) -> bool:
        return (self.folder / project.folder).is_dir()

    def path(self, notes: ProjectNotes, path: str) -> Path:
        return self.folder / notes.folder / check_path(path)

    def scan(
        self,
        notes: ProjectNotes,
        rules: FileRules,
        hashed: Callable[[int, int], None] = lambda done, total: None,
    ) -> tuple[dict[str, ManifestFile], dict[str, Seen]]:
        """Hash every file of the project that is new or changed. Returns the files and what to remember."""
        root = self.folder / notes.folder
        found = _list_files(root, rules)
        files: dict[str, ManifestFile] = {}
        seen: dict[str, Seen] = {}
        to_hash = []
        for key, (path, status) in found.items():
            old = notes.seen.get(key)
            if old and (old.size, old.modified) == (status.st_size, status.st_mtime_ns):
                seen[key] = old
            else:
                to_hash.append((key, path))
        done, total = 0, sum(found[key][1].st_size for key, _ in to_hash)
        with ThreadPoolExecutor(HASHERS) as threads:
            try:
                for (key, _), result in zip(to_hash, threads.map(lambda item: _hash(root, item[1]), to_hash)):
                    seen[key] = result
                    done += result.size
                    hashed(done, total)
            except BaseException:
                threads.shutdown(cancel_futures=True)
                raise
        for key, (path, _) in found.items():
            # Not checked again: _list_files checked the path, and Seen the rest
            files[key] = ManifestFile.model_construct(path=path, size=seen[key].size, sha256=seen[key].sha256)
        return files, seen


def look_again(path: Path, seen: Seen | None) -> bool:
    """Is this file still as it was when we hashed it? None means there was no file."""
    try:
        status = path.stat()
    except (FileNotFoundError, NotADirectoryError):  # Linux: a file now has its folder's name
        return seen is None
    if stat.S_ISDIR(status.st_mode):
        return seen is None  # a folder with the name that a new file will get. Only its own files matter
    return seen is not None and (status.st_size, status.st_mtime_ns) == (seen.size, seen.modified)


def note_file(path: Path, file: ManifestFile) -> Seen:
    """Remember a file whose contents we have just written or checked."""
    return Seen(size=file.size, modified=path.stat().st_mtime_ns, sha256=file.sha256)


def _list_files(root: Path, rules: FileRules) -> dict[str, tuple[str, os.stat_result]]:
    # A .plank is in a project folder only if someone once chose that folder as the workspace by mistake
    ignored = {NOTES} | {name.casefold() for name in rules.ignore_folders}
    patterns = [fnmatch.translate(pattern.casefold()) for pattern in rules.ignore_files]
    is_ignored = re.compile("|".join(patterns)).match if patterns else lambda name: None
    places: dict[str, tuple[str, str]] = {}  # key -> path in the project, and on this PC
    good: set[str] = set()  # names of folders and files that check_path accepted

    def unreadable_folder(error: OSError):
        if not isinstance(error, FileNotFoundError):
            raise Problem(f"The folder {error.filename} cannot be read: {error.strerror}.") from error

    # Text instead of Path objects: a library has thousands of files, and every command looks through them
    start = os.path.join(root, "")
    for folder, folders, names in os.walk(root, onerror=unreadable_folder):
        inside = os.path.join(folder, "")[len(start) :].replace(os.sep, "/")  # "" or "Electronics/Motors/"
        folders[:] = sorted(name for name in folders if name.casefold() not in ignored)
        for name in sorted(names):
            if is_ignored(name.casefold()):
                continue
            path = inside + name
            if name not in good or inside not in good:
                try:
                    check_path(path)
                except ValueError as error:
                    raise Problem(f"{path}: {error}. Rename it, then do this again.") from None
                good |= {name, inside}
            key = same_file_key(path)
            if key in places:
                raise Problem(
                    "Two files have names that Windows cannot tell apart. Rename or delete one, then do this"
                    " again.",
                    [places[key][0], path],
                )
            places[key] = path, os.path.join(folder, name)
    return dict(zip(places, _look_at(list(places.values()))))


def _look_at(places: list[tuple[str, str]]) -> list[tuple[str, os.stat_result]]:
    """The size and time of every file, in the same order. Several at once: Windows is slow to answer."""

    def look(some: list[tuple[str, str]]) -> list[tuple[str, os.stat_result]]:
        found = []
        for path, full in some:
            try:
                # Not the quicker DirEntry.stat: on Windows it can be out of date for a file being saved
                found.append((path, os.stat(full)))
            except OSError as error:
                raise unreadable(path, error) from error
        return found

    if len(places) <= LOOKED_AT_ONCE:
        return look(places)
    pieces = [places[i : i + LOOKED_AT_ONCE] for i in range(0, len(places), LOOKED_AT_ONCE)]
    with ThreadPoolExecutor(HASHERS) as threads:
        return [file for piece in threads.map(look, pieces) for file in piece]


def _hash(root: Path, path: str) -> Seen:
    full = root / path
    try:
        before = full.stat()
        with full.open("rb") as file:
            sha256 = hashlib.file_digest(file, "sha256").hexdigest()
        after = full.stat()
    except OSError as error:
        raise unreadable(path, error) from error
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Problem(
            f"{path} is being saved right now. Wait until Inventor has finished, then do this again."
        )
    return Seen(size=after.st_size, modified=after.st_mtime_ns, sha256=sha256)


def _lock(file) -> None:
    if os.name == "nt":
        import msvcrt

        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
