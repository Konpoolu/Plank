"""Sending the designer's changes to the server as a new version."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from plank.client.errors import Problem
from plank.client.inventor import read_references, unsaved_in_inventor
from plank.client.libraries import check_libraries, link_libraries, refuse_changed_libraries
from plank.client.progress import Progress, size_text
from plank.client.references import name_warnings, refuse_incomplete, sort_used_files
from plank.client.server import TRANSFERS, Server
from plank.client.status import ChangeKind, Files, Status, by_key, get_status
from plank.client.workspace import ProjectNotes, Workspace, is_selected
from plank.shared.api import LONGEST_MESSAGE, NewProject, NewVersion, Project, ProjectKind, Version
from plank.shared.convention import Convention
from plank.shared.manifest import LibraryVersion, Manifest, ManifestFile
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client.push")


def create_project(workspace: Workspace, server: Server, new: NewProject) -> ProjectNotes:
    """Make a folder of this workspace a project, on this PC only. The first push registers it on the server.

    Registering it here already would leave an empty project for everyone if the folder is never pushed.
    """
    if not (workspace.folder / new.folder).is_dir():
        raise Problem(f"There is no folder '{new.folder}' in {workspace.folder}. Check the name.")
    here = [notes for notes in map(workspace.load, workspace.projects()) if workspace.has_folder(notes)]
    for old in [*server.projects(), *here]:
        name = old.id if isinstance(old, Project) else old.project
        if name.casefold() == new.id.casefold() or same_file_key(old.folder) == same_file_key(new.folder):
            raise Problem(
                f"Project {name} already exists, with the folder '{old.folder}'. Choose another project name"
                " and another folder, or pull that project instead."
            )
    notes = ProjectNotes(project=new.id, folder=new.folder, kind=new.kind)
    workspace.save(notes)
    return notes


class TopUnknown(Problem):
    """The designer has to say which file holds the whole machine."""


def choose_top_assembly(status: Status, chosen: str | None) -> str | None:
    """The file that holds the whole machine: the designer's choice, else the last one, else the one that the
    naming convention points to."""
    notes = status.notes
    if notes.kind is ProjectKind.LIBRARY:
        return None
    files = version_files(status)
    if chosen:
        if same_file_key(chosen) not in files:
            raise Problem(f"The top assembly '{chosen}' is not in {notes.folder}. Check the name.")
        return chosen
    if notes.top_assembly and same_file_key(notes.top_assembly) in files:
        return notes.top_assembly
    named = [file.path for file in files.values() if _is_top(file.path, status.convention)]
    if len(named) == 1:
        return named[0]
    raise TopUnknown(
        f"Plank cannot tell which file is the top assembly of {notes.project}. Name it with --top, for"
        " example:"
        ' plank push --top "27ABC-000 Robot.iam"',
        named,
    )


def _is_top(path: str, convention: Convention) -> bool:
    name, dot, extension = path.rpartition(".")
    if "/" in path or not dot or extension.casefold() != "iam":
        return False
    match = convention.files.pattern.match(name)
    parts = match.groupdict() if match else {}
    return parts.get("assembly") == convention.files.top_assembly and not parts.get("part")


@dataclass(frozen=True)
class Unclaimed:
    """A change to a file that the designer has not checked out. `holder` is who has, if anyone."""

    path: str
    kind: ChangeKind
    holder: str | None


def find_unclaimed(status: Status) -> list[Unclaimed]:
    """Inventor re-saves files that nobody meant to change, so each of these needs the designer's decision."""
    holders = {same_file_key(lock.path): lock.person for lock in status.locks}
    found = []
    for change in status.changes:
        if not status.convention.files.needs_check_out(change.path):
            continue
        holder = holders.get(same_file_key(change.path))
        if change.kind is not ChangeKind.NEW and holder != status.me:
            found.append(Unclaimed(change.path, change.kind, holder))
    return found


def already_released(server: Server, status: Status, manifest: Manifest) -> bool:
    """True if this exact push was released before, but the reply never reached this PC.

    Raises the server's refusal when someone else released a newer version, before the designer has to answer
    any questions.
    """
    if not status.behind:
        return False
    server.check(NewVersion(manifest=manifest, message="-"))
    return True


def version_files(status: Status, leave_out: set[str] = frozenset()) -> Files:
    """The next version: the files on this PC, and the old entry of each that was never downloaded.

    A change in `leave_out` is not part of it: the version keeps the old file, or goes without a new one.
    """
    skipped = {same_file_key(path) for path in leave_out}
    old = by_key(status.notes.files)
    files = {
        key: file
        for key, file in old.items()
        if key in skipped or not is_selected(file.path, status.notes.only)
    }
    for key, file in status.local.items():
        if key in skipped:
            continue
        # A name may be spelled with other capitals on this PC; the version keeps one spelling
        files[key] = file.model_copy(update={"path": old[key].path}) if key in old else file
    return files


def make_manifest(
    status: Status,
    top_assembly: str | None,
    libraries: list[LibraryVersion],
    leave_out: set[str] = frozenset(),
) -> Manifest:
    notes, files = status.notes, version_files(status, leave_out)
    if top_assembly is not None and same_file_key(top_assembly) not in files:
        raise Problem(f"The top assembly {top_assembly} cannot be left out of the version.")
    if top_assembly is not None:
        top_assembly = files[same_file_key(top_assembly)].path
    return Manifest(
        project=notes.project,
        folder=notes.folder,
        base_version=notes.base,
        top_assembly=top_assembly,
        libraries=libraries,
        files=list(files.values()),
    )


def has_something_to_push(status: Status, manifest: Manifest) -> bool:
    notes = status.notes
    before = {(file.path, file.sha256) for file in notes.files}
    after = {(file.path, file.sha256) for file in manifest.files}
    return (
        notes.base is None
        or before != after
        or manifest.top_assembly != notes.top_assembly
        or manifest.libraries != sorted(notes.libraries, key=lambda library: library.project)
    )


@dataclass
class PushPlan:
    """A push on its way: start_push, then the designer's decisions, then check_design, then run_push."""

    status: Status
    top_assembly: str | None
    libraries: list[LibraryVersion]
    library_status: dict[str, Status]
    manifest: Manifest
    done_before: bool  # released earlier, but the reply was lost
    check_out: list[str] = field(default_factory=list)  # reserved just before the push
    references_checked: bool = False

    @property
    def is_design(self) -> bool:
        return self.status.notes.kind is ProjectKind.DESIGN


def start_push(
    workspace: Workspace, server: Server, project: str, progress: Progress, top: str | None = None
) -> PushPlan:
    """Look at what changed. Raises the reasons that make any push pointless, before asking the designer."""
    status = get_status(workspace, server, project, progress)
    top = choose_top_assembly(status, top)
    libraries, library_status = check_libraries(workspace, server, status.notes, progress)
    manifest = make_manifest(status, top, libraries)
    done = already_released(server, status, manifest)
    return PushPlan(status, top, libraries, library_status, manifest, done)


def decide(plan: PushPlan, check_out: list[str], leave_out: set[str]) -> None:
    """The designer's answers about changed files that they had not checked out."""
    plan.check_out = check_out
    plan.manifest = make_manifest(plan.status, plan.top_assembly, plan.libraries, leave_out)


def check_design(workspace: Workspace, server: Server, plan: PushPlan, progress: Progress) -> list[str]:
    """Let Inventor look for files that others would not get, which stop the push. Returns warnings."""
    notes = plan.status.notes
    unsaved = _unsaved_warnings(workspace)  # before Plank starts an Inventor of its own
    reading = read_references(workspace.folder, workspace.path(notes, plan.top_assembly), progress)
    used = sort_used_files(workspace, notes, reading)
    warnings = []
    new = sorted(used.libraries.keys() - {library.project for library in plan.libraries})
    if new:  # the design says itself which libraries it uses
        notes = link_libraries(workspace, server, notes.project, new, [])
        plan.libraries, plan.library_status = check_libraries(workspace, server, notes, progress)
        plan.manifest = Manifest.model_validate(
            plan.manifest.model_dump() | {"libraries": [library.model_dump() for library in plan.libraries]}
        )
        warnings = [f"This design uses the parts library {name}, so this version names it." for name in new]
    refuse_incomplete(workspace, reading, used, plan.manifest, plan.library_status)
    plan.references_checked = True
    folders = {name: status.notes.folder for name, status in plan.library_status.items()}
    warnings = unsaved + warnings
    warnings += name_warnings(notes, plan.top_assembly, reading, used, plan.status.convention, folders)
    for warning in warnings:
        log.warning("%s", warning)
    return warnings


def _unsaved_warnings(workspace: Workspace) -> list[str]:
    """A push sends what is on the disk. Only a warning, because Inventor also calls a file changed when it
    merely updated it by itself."""
    try:
        unsaved = unsaved_in_inventor()
    except Problem:
        return ["Inventor is open, and Plank could not ask it for unsaved work. See that everything is saved"]
    inside = sorted(path for path in unsaved if path.is_relative_to(workspace.folder))
    return [
        f"open in Inventor with changes that are not saved, so they are not in this push:"
        f" {path.relative_to(workspace.folder).as_posix()}"
        for path in inside
    ]


def need_short(message: str) -> None:
    if len(message) > LONGEST_MESSAGE:
        raise Problem(f"The message has {len(message)} characters. Use at most {LONGEST_MESSAGE}.")


def run_push(
    workspace: Workspace, server: Server, plan: PushPlan, message: str, progress: Progress
) -> Version:
    """Ask what is missing, send it, release. Stopping before the release changes nothing for others."""
    status, notes, manifest = plan.status, plan.status.notes, plan.manifest
    if plan.is_design and not plan.references_checked and not plan.done_before:
        refuse_changed_libraries(plan.library_status)  # nobody looked at which library files matter
    new = NewVersion(manifest=manifest, message=message, references_checked=plan.references_checked)
    if server.find_project(notes.project) is None:  # its first push
        server.create_project(NewProject(id=notes.project, folder=notes.folder, kind=notes.kind))
    if plan.check_out:
        server.check_out(notes.project, plan.check_out, notes.base)
    progress.step("Asking the server what it needs")
    missing = set(server.check(new).missing)
    files = list({file.sha256: file for file in manifest.files if file.sha256 in missing}.values())
    _upload_all(workspace, server, status, files, progress)
    progress.step("Releasing the version")
    version = server.release(new)
    log.info("released %s %s", notes.project, version.version)
    update = {
        "base": version.version,
        "files": manifest.files,
        "top_assembly": manifest.top_assembly,
        "libraries": manifest.libraries,
        "uses": None,
        "seen": status.seen,
    }
    workspace.save(notes.model_copy(update=update))
    return version


def _upload_all(
    workspace: Workspace, server: Server, status: Status, files: list[ManifestFile], progress: Progress
) -> None:
    size = sum(file.size for file in files)
    progress.step(f"Sending {len(files)} files, {size_text(size)}", size)
    with ThreadPoolExecutor(TRANSFERS) as threads:
        jobs = []
        for file in files:
            here = status.local.get(same_file_key(file.path))
            if here is None:  # the server lost contents that this PC never downloaded
                raise Problem(
                    f"The server no longer has {file.path}, and it is not on this PC. Tell an admin."
                )
            jobs.append(
                threads.submit(server.upload, workspace.path(status.notes, here.path), file, progress.moved)
            )
        try:
            for job in jobs:
                job.result()
        except BaseException:
            progress.stop()  # the other uploads end soon instead of finishing first
            threads.shutdown(cancel_futures=True)
            raise
