"""The folder Inventor opens a design from: the design and its parts libraries side by side (docs/PLAN.md).

Inventor finds parts by file name, so a leftover file with the same name could be loaded instead of the right
one, without an error. The workspace therefore holds exactly what the job names, and nothing else.
"""

import hashlib
import logging
import os
import re
import shutil
import stat
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from plank.host.extract.errors import JobFailed
from plank.shared.convention import Convention
from plank.shared.jobs import JobFiles
from plank.shared.manifest import Manifest, ManifestFile
from plank.shared.paths import same_file_key
from plank.shared.schema import Schema

log = logging.getLogger("plank.host.workspace")


class Seen(Schema):
    """What a file looked like when its contents were last checked."""

    size: int
    modified: int  # nanoseconds
    sha256: str


class Index(Schema):
    """The files of one library, so that 3.7 GB need not be read again for every job."""

    files: dict[str, Seen] = {}


@dataclass(frozen=True)
class Needed:
    """Contents that must be downloaded, and every place they go."""

    file: ManifestFile
    places: list[Path]


class Workspace:
    """`folder` is what Inventor sees. Libraries that this job does not use wait in `aside`."""

    def __init__(self, data_folder: Path):
        data_folder = data_folder.resolve()
        self.folder = data_folder / "workspace"
        self.aside = data_folder / "unused-libraries"
        self.downloads = data_folder / "downloads"
        self._indexes = data_folder / "library-index"
        # Noted at the moment that the contents were checked. Looking later could pair the right hash with a
        # file that something else has overwritten since
        self._checked: dict[Path, Seen] = {}
        self._robot: tuple[Path, dict[str, ManifestFile], dict[str, Seen]] | None = None
        self._libraries: list[tuple[Path, dict[str, Seen]]] = []

    def prepare(self, files: JobFiles, convention: Convention, keep_free: int) -> list[Needed]:
        """Remove what does not belong, and say what is missing. Safe to repeat after being interrupted."""
        for folder in (self.folder, self.aside, self.downloads, self._indexes):
            folder.mkdir(parents=True, exist_ok=True)
        for old in self.downloads.iterdir():
            _remove(old)
        libraries = [library.manifest for library in files.libraries]
        _check_folders([files.design.manifest, *libraries])
        self._checked = {}
        self._clear({library.folder for library in libraries})
        self._make_folders([*(library.folder for library in libraries), files.design.manifest.folder])

        places: dict[str, tuple[ManifestFile, list[Path]]] = {}
        for manifest in [files.design.manifest, *libraries]:
            wanted = used_files(manifest, convention)
            root = self.folder / manifest.folder
            _check_lengths(root, wanted)
            missing = list(wanted.values())
            if manifest is not files.design.manifest:
                missing = self._sync(root, wanted)
            for file in missing:
                places.setdefault(file.sha256, (file, []))[1].append(root / file.path)
        needed = [Needed(file, where) for file, where in places.values()]
        self._need_space(needed, keep_free)
        return needed

    def place(self, needed: Needed) -> None:
        """Move a checked download to where it belongs, and copy it to the other places."""
        source = self.downloads / needed.file.sha256
        for number, place in enumerate(needed.places, start=1):
            place.parent.mkdir(parents=True, exist_ok=True)
            if place.exists():
                _remove(place)
            if number < len(needed.places):
                copy = source.with_suffix(".copy")
                shutil.copyfile(source, copy)
                copy.replace(place)
            else:
                source.replace(place)
            self._checked[place] = _seen(place, needed.file.sha256)

    def note_files(self, files: JobFiles, convention: Convention) -> None:
        """Every file is in place: remember what they looked like when they were checked."""
        self._libraries = []
        for library in files.libraries:
            root = self.folder / library.manifest.folder
            checked = self._still_right(root, used_files(library.manifest, convention))
            self._save_index(root.name, checked)
            self._libraries.append((root, checked))
        root = self.folder / files.design.manifest.folder
        wanted = used_files(files.design.manifest, convention)
        self._robot = (root, wanted, self._still_right(root, wanted))

    def _still_right(self, root: Path, wanted: dict[str, ManifestFile]) -> dict[str, Seen]:
        """Fails if a file was overwritten after it was checked, such as through a second name for it."""
        checked = {path: self._checked[root / path] for path in wanted}
        for path, seen in checked.items():
            if _seen(root / path, seen.sha256) != seen:
                raise JobFailed(
                    f"'{root.name}/{path}' was overwritten while the files were put in place."
                    " Nothing was read. Do two files in this version have names that Windows takes for the"
                    " same one?"
                )
        return checked

    def changed_in_robot(self) -> list[str]:
        """Pushed files that are no longer what was pushed. Reading may never change one."""
        root, wanted, before = self._robot
        changed = []
        for path, file in wanted.items():
            try:
                if _seen(root / path, file.sha256) != before[path] and _hash(root / path) != file.sha256:
                    changed.append(path)
            except OSError:
                changed.append(path)
        return changed

    def changed_in_libraries(self) -> list[str]:
        """Library files that are no longer as they were checked. An edit may never change one."""
        changed = []
        for root, checked in self._libraries:
            for path, seen in checked.items():
                try:
                    if _seen(root / path, seen.sha256) != seen:
                        changed.append(f"{root.name}/{path}")
                except OSError:
                    changed.append(f"{root.name}/{path}")
        return changed

    def edited(self, path: str) -> tuple[Path, ManifestFile, str, int]:
        """A file of the design that an edit changed: where it is, what it was, its new hash and size."""
        root, wanted, _ = self._robot
        local = root / path
        return local, wanted[path], _hash(local), local.stat().st_size

    def remove_robot(self) -> None:
        """The design goes away after its job; the next one starts from a new folder."""
        if self._robot:
            shutil.rmtree(self._robot[0], onexc=_writable_first)
            self._robot = None

    # --- Steps ---

    def _clear(self, libraries: set[str]) -> None:
        """Leave only the libraries of this job, and the Inventor project file beside them."""
        for entry in self.folder.iterdir():
            if not entry.is_dir():
                if entry.suffix.lower() != ".ipj":
                    _remove(entry)
            elif entry.name in libraries:
                continue
            elif self._index_file(entry.name).exists():  # another design's library: too large to lose
                if (self.aside / entry.name).exists():
                    shutil.rmtree(self.aside / entry.name, onexc=_writable_first)
                entry.rename(self.aside / entry.name)
            else:
                shutil.rmtree(entry, onexc=_writable_first)
        for name in libraries:
            if (self.aside / name).exists() and not (self.folder / name).exists():
                (self.aside / name).rename(self.folder / name)

    def _make_folders(self, names: list[str]) -> None:
        """One folder can have a second name in Windows: writing to one would then change the other."""
        for name in names:  # the design comes last, so that it meets the libraries
            (self.folder / name).mkdir(exist_ok=True)
        for one, other in combinations(names, 2):
            if os.path.samefile(self.folder / one, self.folder / other):
                raise JobFailed(
                    f"Windows takes the folders '{one}' and '{other}' for one folder."
                    " Ask an admin to rename one."
                )

    def _sync(self, root: Path, wanted: dict[str, ManifestFile]) -> list[ManifestFile]:
        """Remove what this library version does not have. Returns what is missing or different."""
        index = self._load_index(root.name)
        # Written before anything is downloaded, because it marks this folder as a library
        self._save_index(root.name, index.files)
        here = set(_all_files(root))
        removed = here - wanted.keys()
        for path in removed:
            _remove(root / path)
        _remove_empty_folders(root)
        missing, correct = [], {}
        for path, file in wanted.items():
            seen = self._check(root / path, file, index.files.get(path)) if path in here else None
            if seen:
                correct[path] = self._checked[root / path] = seen
            else:
                missing.append(file)
        self._save_index(root.name, correct)
        log.info("%s: %s files kept, %s removed, %s to download", root.name, len(correct), len(removed),
                 len(missing))  # fmt: skip
        return missing

    def _check(self, path: Path, file: ManifestFile, before: Seen | None) -> Seen | None:
        """None if the contents are not the wanted ones. Reads the file only if it changed since last time."""
        seen = _seen(path, file.sha256)
        if seen.size != file.size:
            return None
        if before is None or (seen.size, seen.modified) != (before.size, before.modified):
            return seen if _hash(path) == file.sha256 else None
        return seen if before.sha256 == file.sha256 else None

    def _need_space(self, needed: list[Needed], keep_free: int) -> None:
        size = sum(item.file.size * len(item.places) for item in needed)
        free = shutil.disk_usage(self.folder).free
        if free < size + keep_free:
            raise JobFailed(
                f"The Windows host has {free / 1e9:.1f} GB free. This design needs {size / 1e9:.1f} GB and"
                f" {keep_free / 1e9:.1f} GB to spare. Make space on its disk, then push again."
            )

    def _index_file(self, library: str) -> Path:
        return self._indexes / f"{library}.json"

    def _load_index(self, library: str) -> Index:
        try:
            return Index.model_validate_json(self._index_file(library).read_bytes())
        except (OSError, ValueError):
            return Index()  # then every file is read and checked again

    def _save_index(self, library: str, files: dict[str, Seen]) -> None:
        new = self._indexes / "new.tmp"
        new.write_text(Index(files=files).model_dump_json(), encoding="utf-8")
        new.replace(self._index_file(library))


def used_files(manifest: Manifest, convention: Convention) -> dict[str, ManifestFile]:
    """By path. Leaves out folders such as OldVersions: old copies with the names of current files."""
    return {file.path: file for file in manifest.files if convention.files.needs_check_out(file.path)}


def _check_folders(manifests: list[Manifest]) -> None:
    names = [same_file_key(manifest.folder) for manifest in manifests]
    if len(names) != len(set(names)):
        raise JobFailed("The design and its libraries use the same folder name. Ask an admin to rename one.")
    for manifest in manifests:
        if re.search(r"~\d+(\.[^.]{0,3})?$", manifest.folder):
            raise JobFailed(
                f"The folder name '{manifest.folder}' looks like a short name that Windows makes for other"
                " folders, such as FRCPAR~1. Ask an admin to rename it."
            )


def _check_lengths(root: Path, wanted: dict[str, ManifestFile]) -> None:
    """Windows refuses a file path over 259 characters and a folder path over 247, and Inventor then says only
    that a part is missing."""
    if os.name != "nt":
        return
    for path in wanted:
        full = root / path
        if len(str(full)) > 259 or len(str(full.parent)) > 247:
            raise JobFailed(
                f"The path of '{path}' is too long for Windows on the host. Use a shorter data_folder in"
                " config/host.local.yaml there, or shorter names in the design, then push again."
            )


def _all_files(root: Path):
    """The path of every file, written as it is on the disk."""
    for folder, _, names in os.walk(root):
        for name in names:
            yield Path(folder, name).relative_to(root).as_posix()


def _remove_empty_folders(root: Path) -> None:
    for folder, _, _ in os.walk(root, topdown=False):
        if folder != str(root) and not os.listdir(folder):
            os.rmdir(folder)


def _seen(path: Path, sha256: str) -> Seen:
    found = path.stat()
    return Seen(size=found.st_size, modified=found.st_mtime_ns, sha256=sha256)


def _hash(path: Path) -> str:
    with path.open("rb") as opened:
        return hashlib.file_digest(opened, "sha256").hexdigest()


def _remove(path: Path) -> None:
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # Windows does not delete a read-only file
    path.unlink()


def _writable_first(function, path, error) -> None:
    if isinstance(error, FileNotFoundError):
        return
    os.chmod(path, stat.S_IRWXU)
    function(path)
