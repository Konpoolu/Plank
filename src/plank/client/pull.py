"""Bringing a version from the server to this PC without losing anybody's work.

`plan_pull` decides and touches nothing. `run_pull` downloads everything first and only then changes the
project, so a lost connection leaves the old files in place. If it stops half way through the changes,
running it again finishes: files that already match are left alone.
"""

import hashlib
import logging
import os
import shutil
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from plank.client.errors import Problem, Stopped
from plank.client.home import home
from plank.client.inventor import files_in_inventor, make_project_file
from plank.client.libraries import keep_library_choice
from plank.client.progress import Progress, size_text
from plank.client.server import TRANSFERS, Server
from plank.client.status import Files, Status, by_key, find_changes, get_status, same
from plank.client.workspace import ProjectNotes, Seen, Workspace, is_selected, look_again, note_file
from plank.shared.manifest import Manifest, ManifestFile
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client.pull")

LONGEST_PATH, LONGEST_FOLDER = 259, 247  # characters that Windows takes, unless long paths are switched on


class Keep(StrEnum):
    """The designer's answer about a file that both they and someone else changed."""

    MINE = "mine"
    THEIRS = "theirs"  # mine is saved outside the workspace first


@dataclass(frozen=True)
class Conflict:
    path: str
    mine: ManifestFile | None  # None: I deleted it
    theirs: ManifestFile | None  # None: they deleted it

    def explain(self) -> str:
        if self.mine is None:
            return "you deleted it, and someone else changed it"
        if self.theirs is None:
            return "you changed it, and someone else deleted it"
        return "you and someone else both changed it"


@dataclass
class PullPlan:
    """What a pull would do. Nothing in `conflicts` is touched without an answer."""

    version: str | None
    manifest: Manifest | None
    only: list[str] | None
    status: Status | None = None
    write: list[ManifestFile] = field(default_factory=list)  # new here, or unchanged by this designer
    remove: list[ManifestFile] = field(default_factory=list)  # unchanged here and gone from the version
    conflicts: list[Conflict] = field(default_factory=list)
    mine: list[str] = field(default_factory=list)  # changed here only, and left alone


def plan_pull(base: Files, local: Files, target: Files, was_only, now_only, plan: PullPlan) -> PullPlan:
    """Compare three lists of files: the version we had, what is on this PC, and the version we want."""
    for key in sorted(base.keys() | local.keys() | target.keys()):
        before, here, wanted = base.get(key), local.get(key), target.get(key)
        if here is None:
            if wanted is None:
                continue
            deleted_here = before is not None and is_selected(before.path, was_only)
            if not deleted_here:
                if is_selected(wanted.path, now_only):
                    plan.write.append(wanted)
            elif same(before, wanted):
                plan.mine.append(wanted.path)
            else:
                plan.conflicts.append(Conflict(wanted.path, None, wanted))
        elif same(here, wanted):
            continue
        elif same(here, before):
            if wanted is None:
                plan.remove.append(here)
            else:
                plan.write.append(wanted)
        elif same(before, wanted):
            plan.mine.append(here.path)
        else:
            plan.conflicts.append(Conflict(here.path, here, wanted))
    return plan


def prepare_pull(
    workspace: Workspace,
    server: Server,
    project: str,
    progress: Progress,
    *,
    version: str | None = None,
    only: list[str] | None = None,
    also: list[str] | None = None,
    everything: bool = False,
) -> PullPlan:
    """`only` limits which files come to this PC and is kept; `also` adds to it, `everything` ends it."""
    found = server.project(project)
    if found.id not in workspace.projects():
        folder = workspace.folder / found.folder
        workspace.save(ProjectNotes(project=found.id, folder=found.folder, kind=found.kind))
        log.info("%s is new in this workspace, in %s", found.id, folder)
    notes = workspace.load(found.id)
    if notes.files and not workspace.has_folder(notes):
        log.warning("the folder of %s is gone, so it is downloaded again", found.id)
        workspace.save(notes.model_copy(update={"base": None, "files": [], "seen": {}}))
    status = get_status(workspace, server, found.id, progress)
    notes = status.notes
    now_only = None if everything else only if only is not None else notes.only
    if also and now_only is not None:
        now_only = now_only + [path for path in also if not is_selected(path, now_only)]
    version = version or found.latest
    manifest = server.manifest(found.id, version) if version else None
    if manifest is not None:
        for wanted in [*(only or []), *(also or [])]:
            if not any(is_selected(file.path, [wanted]) for file in manifest.files):
                raise Problem(
                    f"{found.id} {version} has no file or folder named '{wanted}'. Check the spelling."
                )
    plan = PullPlan(version=version, manifest=manifest, only=now_only, status=status)
    target = by_key(manifest.files) if manifest else {}
    return plan_pull(by_key(notes.files), status.local, target, notes.only, now_only, plan)


def run_pull(
    workspace: Workspace, server: Server, plan: PullPlan, answers: dict[str, Keep], progress: Progress
) -> Path | None:
    """Carry out a plan. `answers` holds one answer per conflict, by path. Returns where copies were saved."""
    unanswered = [conflict.path for conflict in plan.conflicts if conflict.path not in answers]
    if unanswered:
        raise Problem(
            "Choose for each of these files whether to keep yours or take the server's.", unanswered
        )
    notes, local = plan.status.notes, plan.status.local
    taken = [c for c in plan.conflicts if answers[c.path] is Keep.THEIRS]
    write = plan.write + [c.theirs for c in taken if c.theirs]
    remove = plan.remove + [c.mine for c in taken if c.theirs is None]

    def here(file: ManifestFile) -> Path:
        existing = local.get(same_file_key(file.path))
        return workspace.path(notes, existing.path if existing else file.path)

    _need_short_paths([here(file) for file in write])
    incoming = _download_all(workspace, server, write, progress)
    progress.step("Updating your files")
    touched = {same_file_key(file.path): here(file) for file in [*write, *remove]}
    _need_replaceable([path for path in touched.values() if path.exists()], workspace.folder)
    changed = [str(path) for key, path in touched.items() if not look_again(path, plan.status.seen.get(key))]
    if changed:
        raise Problem("These files changed during the pull, so nothing was replaced. Pull again.", changed)
    saved = _save_copies(workspace, notes, [c.mine for c in taken if c.mine])

    seen: dict[str, Seen] = {k: v for k, v in plan.status.seen.items() if k not in touched}
    for file in remove:  # first: a folder may take the name of a file that is gone, or the other way round
        path = here(file)
        _need_untouched(path, plan.status.seen.get(same_file_key(file.path)))
        _replace(None, path)
        _remove_empty_folders(path.parent, workspace.folder / notes.folder)
    uses = Counter(file.sha256 for file in write)
    for file in write:
        key, path, source = same_file_key(file.path), here(file), incoming / file.sha256
        uses[file.sha256] -= 1
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if uses[file.sha256]:  # the same contents are needed again for another file
                source = source.with_suffix(".copy")
                shutil.copyfile(incoming / file.sha256, source)
        except OSError as error:
            raise _not_updated(path, error) from error
        seen[key] = note_file(source, file)  # before the move, so that a save right after it counts as new
        _need_untouched(path, plan.status.seen.get(key))
        _replace(source, path)

    manifest = plan.manifest
    update = {
        "base": plan.version,
        "only": plan.only,
        "seen": seen,
        "files": manifest.files if manifest else [],
    }
    if manifest:
        update |= {
            "top_assembly": manifest.top_assembly,
            "libraries": manifest.libraries,
            "uses": keep_library_choice(notes, manifest),
        }
    workspace.save(notes.model_copy(update=update))
    shutil.rmtree(incoming, ignore_errors=True)
    log.info(
        "%s is now at %s: %s written, %s removed, %s conflicts", notes.project, plan.version, len(write),
        len(remove), len(plan.conflicts),
    )  # fmt: skip
    return saved


def new_project_file(workspace: Path, progress: Progress) -> str | None:
    """What to tell a designer whose PC had no Inventor project for this workspace, as after a first pull.

    Without one, Inventor does not find the parts libraries. The pull is done, so a failure is no error.
    """
    try:
        made = make_project_file(workspace, progress)
    except (Problem, Stopped) as error:
        log.warning("no Inventor project file was made: %s", str(error) or "stopped")
        return (
            "This workspace has no Inventor project file, and Plank could not make one. Make one in Inventor"
            f" for the folder {workspace}, or Inventor will not find the parts libraries."
        )
    return made and (
        f"This workspace had no Inventor project file, so Plank made {made}. Make it the active project in"
        " Inventor before you open the design, or Inventor will not find the parts libraries."
    )


def discard(
    workspace: Workspace, server: Server, status: Status, paths: list[str], progress: Progress
) -> Path | None:
    """Put files back as they were in the version this PC came from, after saving the designer's copies."""
    notes = status.notes
    changed = {same_file_key(change.path) for change in find_changes(notes, status.local)}
    for path in paths:
        if same_file_key(path) not in changed:
            raise Problem(f"{path} has no changes to discard. See what changed with: plank status")
    base = by_key(notes.files)
    chosen = {same_file_key(path) for path in paths}
    plan = PullPlan(version=notes.base, manifest=None, only=notes.only, status=status)
    plan.conflicts = [
        Conflict((status.local.get(key) or base[key]).path, status.local.get(key), base.get(key))
        for key in chosen
    ]
    if notes.base:
        plan.manifest = server.manifest(notes.project, notes.base)
    return run_pull(workspace, server, plan, {c.path: Keep.THEIRS for c in plan.conflicts}, progress)


# --- Steps --------------------------------------------------------------------------------------------


def _download_all(
    workspace: Workspace, server: Server, files: list[ManifestFile], progress: Progress
) -> Path:
    """Fetch every file that is needed into .plank/incoming, each named by its hash."""
    incoming = workspace.notes / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    contents = {file.sha256: file for file in files}
    progress.step("Checking earlier downloads")
    needed = [file for file in contents.values() if not _is_complete(incoming / file.sha256, file)]
    size = sum(file.size for file in needed)
    need_space(incoming, size)
    progress.step(f"Downloading {len(needed)} files, {size_text(size)}", size)
    with ThreadPoolExecutor(TRANSFERS) as threads:
        jobs = [threads.submit(server.download, f, incoming / f.sha256, progress.moved) for f in needed]
        try:
            for job in jobs:
                job.result()
        except BaseException as error:
            progress.stop()  # the other downloads end soon instead of finishing first
            threads.shutdown(cancel_futures=True)
            if isinstance(error, OSError):
                raise Problem(
                    f"A download could not be saved: {error.strerror}. Your files are unchanged. Make space"
                    " on this PC's disk, then pull again."
                ) from error
            raise
    return incoming


def _is_complete(path: Path, file: ManifestFile) -> bool:
    if not path.is_file() or path.stat().st_size != file.size:
        return False
    with path.open("rb") as opened:
        return hashlib.file_digest(opened, "sha256").hexdigest() == file.sha256


def need_space(folder: Path, size: int) -> None:
    free = shutil.disk_usage(folder).free
    if free < size + 100_000_000:
        raise Problem(
            f"This PC has {size_text(free)} free and needs {size_text(size)}. Make space, then do this again."
            " Your files are unchanged."
        )


def long_paths_allowed() -> bool:
    """Windows takes paths of 260 characters and more only when somebody has switched that on."""
    if sys.platform != "win32":
        return True
    import ctypes

    return bool(ctypes.windll.ntdll.RtlAreLongPathsEnabled() & 0xFF)


def _need_short_paths(paths: list[Path]) -> None:
    long = [
        str(path) for path in paths if len(str(path)) > LONGEST_PATH or len(str(path.parent)) > LONGEST_FOLDER
    ]
    if long and not long_paths_allowed():
        raise Problem(
            f"Windows allows {LONGEST_PATH} characters for a file with its folders, and {LONGEST_FOLDER} for"
            " the folders alone. These have more. Your files are unchanged. Move the workspace to a folder"
            " with a short name, such as C:\\CAD, open it there, then pull again.",
            long,
        )


def _need_replaceable(paths: list[Path], workspace: Path) -> None:
    """Refuse before changing anything if a file is read-only or open. Renaming a file to itself shows most
    programs' use of it; Inventor does not lock its files, so it has to be asked."""
    marked = [path for path in paths if path.exists() and not os.access(path, os.W_OK)]
    if marked and os.name == "nt":  # other systems do replace such a file
        raise Problem(
            "These files are marked read-only, so nothing was changed. In Explorer, right-click each one,"
            " choose Properties and clear 'Read-only', then do this again.",
            [path.relative_to(workspace).as_posix() for path in marked],
        )
    in_inventor = files_in_inventor() if paths else set()
    in_use = []
    for path in paths:
        if path in in_inventor:
            in_use.append(path.relative_to(workspace).as_posix())
            continue
        try:
            os.rename(path, path)
        except PermissionError:
            in_use.append(path.relative_to(workspace).as_posix())
        except FileNotFoundError:
            pass  # look_again reports it
    if in_use:
        raise Problem(
            "These files are open in another program, so nothing was changed. Save and close them in"
            " Inventor, then do this again.",
            in_use,
        )


def _need_untouched(path: Path, seen: Seen | None) -> None:
    """The last look, right before a file is replaced: replacing hundreds of files takes a while."""
    if not look_again(path, seen):
        raise Problem(
            f"{path} was saved while Plank was updating your files, so it was left alone. Pull again to"
            " finish: the pull continues where it stopped."
        )


def _replace(source: Path | None, path: Path) -> None:
    try:
        if source is None:
            path.unlink()
        else:
            os.replace(source, path)
    except OSError as error:
        raise _not_updated(path, error) from error


def _not_updated(path: Path, error: OSError) -> Problem:
    return Problem(
        f"{path} could not be updated: {error.strerror}. Close it in other programs and see that the disk"
        " is not full, then pull again. The pull continues where it stopped."
    )


def _remove_empty_folders(folder: Path, root: Path) -> None:
    while folder != root and folder.is_relative_to(root):
        try:
            folder.rmdir()  # refuses when anything is left inside
        except OSError:
            return
        folder = folder.parent


def saved_copies_folder(workspace: Workspace) -> Path:
    """Where replaced work is kept: in Documents, and never inside the workspace."""
    folder = home() if "PLANK_HOME" in os.environ else _documents()
    if folder.resolve().is_relative_to(workspace.folder):
        folder = home()
    return folder / "Plank saved copies"


def _save_copies(workspace: Workspace, notes: ProjectNotes, files: list[ManifestFile]) -> Path | None:
    if not files:
        return None
    root = saved_copies_folder(workspace) / notes.project / f"{datetime.now():%Y-%m-%d %H.%M.%S}"
    for file in files:
        copy = root / file.path
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(workspace.path(notes, file.path), copy)
        except OSError as error:
            raise Problem(
                f"Your copy of {file.path} could not be saved in {root}: {error.strerror}. Nothing was"
                " replaced."
            ) from error
        if not _is_complete(copy, file):
            raise Problem(
                f"Your copy of {file.path} changed while it was being saved. Nothing was replaced. Pull"
                " again."
            )
    log.info("saved %s replaced files in %s", len(files), root)
    return root


def _documents() -> Path:
    if sys.platform != "win32":
        return Path.home() / "Documents"
    # Ask Windows, because OneDrive often moves this folder
    import ctypes
    from uuid import UUID

    documents = (ctypes.c_byte * 16).from_buffer_copy(UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7").bytes_le)
    found = ctypes.c_wchar_p()
    failed = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(documents), 0, None, ctypes.byref(found))
    try:
        return Path.home() / "Documents" if failed else Path(found.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)
