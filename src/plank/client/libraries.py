"""The parts libraries a design uses. Each is a project of its own, beside the design in the workspace.

A version of a design names the exact version of each library it was built with, so that the Windows host, and
anyone who pulls it later, sees the same parts the designer saw.
"""

import logging
from dataclasses import dataclass

from plank.client.errors import Problem
from plank.client.progress import Progress
from plank.client.server import Server
from plank.client.status import Status, get_status
from plank.client.workspace import ProjectNotes, Workspace
from plank.shared.api import ProjectKind
from plank.shared.manifest import LibraryVersion, Manifest

log = logging.getLogger("plank.client.libraries")


@dataclass(frozen=True)
class LibraryState:
    """One library as a design needs it and as this PC has it."""

    project: str
    wanted: str | None  # the version that the design was built with; None if it was linked just now
    here: str | None  # the version on this PC; None if it was never pulled here

    @property
    def too_old(self) -> bool:
        return self.here is None or (self.wanted is not None and _number(self.here) < _number(self.wanted))


def library_names(notes: ProjectNotes) -> list[str]:
    """The libraries the next version will name: the designer's own choice, else those of the last version."""
    return [library.project for library in notes.libraries] if notes.uses is None else notes.uses


def unpushed_choice(notes: ProjectNotes) -> tuple[list[str], list[str]]:
    """The libraries the designer added, and those they removed, since the version this PC has."""
    before, now = [library.project for library in notes.libraries], library_names(notes)
    return [name for name in now if name not in before], [name for name in before if name not in now]


def library_changes(before: list[LibraryVersion], after: list[LibraryVersion]) -> list[str]:
    """What a new version changes about the libraries, in words."""
    old = {library.project: library.version for library in before}
    new = {library.project: library.version for library in after}
    return [
        *(f"{name} {new[name]} (added)" for name in sorted(new.keys() - old.keys())),
        *(f"{name} (removed)" for name in sorted(old.keys() - new.keys())),
        *(f"{n} {new[n]} instead of {old[n]}" for n in sorted(new.keys() & old.keys()) if new[n] != old[n]),
    ]


def keep_library_choice(notes: ProjectNotes, manifest: Manifest) -> list[str] | None:
    """What a pull leaves of the libraries the designer added or removed but has not pushed yet."""
    if notes.uses is None:
        return None
    before = [library.project for library in notes.libraries]
    now = [library.project for library in manifest.libraries]
    kept = [name for name in now if name in notes.uses or name not in before]
    added = [name for name in notes.uses if name not in before and name not in now]
    return None if kept + added == now else kept + added


def library_states(workspace: Workspace, notes: ProjectNotes) -> list[LibraryState]:
    wanted = {library.project: library.version for library in notes.libraries}
    here = set(workspace.projects())
    return [
        LibraryState(name, wanted.get(name), workspace.load(name).base if name in here else None)
        for name in library_names(notes)
    ]


def link_libraries(
    workspace: Workspace, server: Server, project: str, add: list[str], remove: list[str]
) -> ProjectNotes:
    """Change which libraries a design uses. It becomes part of the design with the next push."""
    notes = workspace.load(project)
    if notes.kind is ProjectKind.LIBRARY:
        raise Problem(f"{project} is a library itself. Name the design that uses the library.")
    names = library_names(notes)
    for wanted in add:
        # One that was added here and never pushed counts too: the push then says to push that library first
        pending = next((n for n in workspace.projects() if n.casefold() == wanted.casefold()), None)
        if pending and server.find_project(wanted) is None:
            name, kind = pending, workspace.load(pending).kind
        else:
            found = server.project(wanted)
            name, kind = found.id, found.kind
        if kind is not ProjectKind.LIBRARY:
            raise Problem(f"{name} is a design, not a parts library.")
        if name not in names:
            names = [*names, name]
    for unwanted in remove:
        left = [name for name in names if name.casefold() != unwanted.casefold()]
        if left == names:
            raise Problem(f"{project} does not use a library named {unwanted}. It uses these:", names)
        names = left
    notes = notes.model_copy(update={"uses": names})
    workspace.save(notes)
    return notes


def check_libraries(
    workspace: Workspace, server: Server, notes: ProjectNotes, progress: Progress
) -> tuple[list[LibraryVersion], dict[str, Status]]:
    """Before a push: the version of each library on this PC, and what the designer changed in each.

    Refuses a library older than the design was built with. Otherwise a designer who forgot to pull the
    library would quietly move the design back to old parts.
    """
    states = library_states(workspace, notes)
    old = [state for state in states if state.too_old]
    if old:
        # A library made on this PC and never pushed has no version yet
        here = {name for name in workspace.projects() if workspace.load(name).base is None}
        raise Problem(
            f"{notes.project} needs parts libraries that this PC does not have, or has only in an older"
            f" version. Nothing was pushed. Run these commands, look at the design again, then push:",
            [f"plank {'push' if state.project in here else 'pull'} {state.project}" for state in old],
        )
    statuses = {state.project: get_status(workspace, server, state.project, progress) for state in states}
    return [LibraryVersion(project=state.project, version=state.here) for state in states], statuses


def refuse_changed_libraries(statuses: dict[str, Status]) -> None:
    """Nobody else has a library file that exists only on this PC."""
    changed = [
        f"{project}: {change.kind} {change.path}"
        for project, status in statuses.items()
        for change in status.changes
    ]
    if changed:
        names = [project for project, status in statuses.items() if status.changes]
        raise Problem(
            "You changed a parts library that this design uses, and others do not have those changes."
            f" Nothing was pushed. Push the library first with: plank push {names[0]}. Or undo a change with:"
            f" plank discard {names[0]} --file PATH",
            changed[:40] + ([f"and {len(changed) - 40} more"] if len(changed) > 40 else []),
        )


def _number(version: str) -> int:
    return int(version[1:])
