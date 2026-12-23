"""What is different between the designer's files, the version they came from, and the server."""

import logging
from dataclasses import dataclass
from enum import StrEnum

from plank.client.errors import Problem, ServerRefused
from plank.client.progress import Progress
from plank.client.server import Server
from plank.client.workspace import ProjectNotes, Seen, Workspace, is_selected
from plank.shared.api import Lock
from plank.shared.convention import Convention
from plank.shared.manifest import ManifestFile
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client")

Files = dict[str, ManifestFile]  # by same_file_key of the path


class ChangeKind(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    DELETED = "deleted"


@dataclass(frozen=True)
class Change:
    """One file that is not as it was in the version this PC last pulled or pushed."""

    path: str
    kind: ChangeKind


@dataclass(frozen=True)
class Status:
    notes: ProjectNotes
    convention: Convention
    latest: str | None  # the newest version on the server
    local: Files
    seen: dict[str, Seen]
    changes: list[Change]
    me: str  # the name this PC is signed in with
    locks: list[Lock]  # every file of the project that someone has checked out
    server_went_back: bool = False  # the server lost the version this PC had; see _follow_server

    @property
    def behind(self) -> bool:
        return self.latest != self.notes.base


def by_key(files: list[ManifestFile]) -> Files:
    return {same_file_key(file.path): file for file in files}


def same(a: ManifestFile | None, b: ManifestFile | None) -> bool:
    """Contents decide. A name that differs only in upper and lower case is the same file to Windows."""
    return (a and a.sha256) == (b and b.sha256)


def find_changes(notes: ProjectNotes, local: Files) -> list[Change]:
    base, changes = by_key(notes.files), []
    for key in sorted(base.keys() | local.keys()):
        before, now = base.get(key), local.get(key)
        if before is None:
            changes.append(Change(now.path, ChangeKind.NEW))
        elif now is None:
            if is_selected(before.path, notes.only):  # otherwise it was never downloaded
                changes.append(Change(before.path, ChangeKind.DELETED))
        elif not same(before, now):
            changes.append(Change(before.path, ChangeKind.CHANGED))
    return changes


def get_status(workspace: Workspace, server: Server, project: str, progress: Progress) -> Status:
    notes = workspace.load(project)
    if notes.files and not workspace.has_folder(notes):
        # Otherwise every file would count as deleted, and a push could delete them for everyone
        raise Problem(
            f"The folder '{notes.folder}' of {notes.project} is not in {workspace.folder} any more. If you"
            " renamed or moved it, put it back under that name. To download it again, pull the project."
        )
    progress.step(f"Asking the server about {notes.project}")
    convention = server.convention()
    found = server.find_project(notes.project)
    if found is None and notes.base is not None:
        server.project(notes.project)  # raises: the server does not have it any more
    latest = found.latest if found else None
    me, locks = server.me().name, server.locks(notes.project) if found else []
    progress.step(f"Looking for changes in {notes.folder}")
    local, seen = workspace.scan(notes, convention.files, progress.hashed)
    went_back = not _knows_our_version(server, notes)
    if went_back:
        log.warning("the server does not have our %s of %s any more", notes.base, notes.project)
        notes = _follow_server(server, notes, latest)
        workspace.save(notes)
    if seen != notes.seen:
        notes = notes.model_copy(update={"seen": seen})
        workspace.save(notes)  # so that the next look is quick
    changes = find_changes(notes, local)
    log.info("%s: base %s, latest %s, %s changes", project, notes.base, latest, len(changes))
    return Status(notes, convention, latest, local, seen, changes, me, locks, went_back)


WENT_BACK = (
    "The server was restored from an older backup, which does not have the version this PC had. Your files"
    " are untouched. Those that differ from the server's newest version now count as your changes: push the"
    " ones that are newer, and undo the others."
)


def _knows_our_version(server: Server, notes: ProjectNotes) -> bool:
    if notes.base is None:
        return True
    try:
        theirs = server.manifest(notes.project, notes.base).files
    except ServerRefused as refused:
        if refused.code != "no_version":
            raise
        return False
    return {(f.path, f.sha256) for f in theirs} == {(f.path, f.sha256) for f in notes.files}


def _follow_server(server: Server, notes: ProjectNotes, latest: str | None) -> ProjectNotes:
    """Compare with the server's newest version from now on.

    Otherwise a pull would see files that nobody changed here since the lost version, and replace the only
    copies of that version with older ones.
    """
    manifest = server.manifest(notes.project, latest) if latest else None
    uses = [library.project for library in notes.libraries] if notes.uses is None else notes.uses
    update = {
        "base": latest,
        "files": manifest.files if manifest else [],
        "libraries": manifest.libraries if manifest else [],  # the old ones may name a version that is lost
        "uses": uses,
    }
    return notes.model_copy(update=update)
