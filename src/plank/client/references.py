"""Decides from Inventor's reading whether everyone else would get a complete design."""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from plank.client.errors import Problem
from plank.client.inventor import Reading
from plank.client.status import Status, by_key
from plank.client.workspace import ProjectNotes, Workspace
from plank.shared.api import ProjectKind
from plank.shared.convention import Convention, check_names
from plank.shared.manifest import Manifest
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.client.references")


@dataclass
class UsedFiles:
    """The files a design uses, by the project they belong to."""

    design: list[str] = field(default_factory=list)  # from the design's folder
    libraries: dict[str, list[str]] = field(default_factory=dict)  # library: paths from its folder
    elsewhere: list[str] = field(default_factory=list)  # complete paths that belong to neither


def sort_used_files(workspace: Workspace, design: ProjectNotes, reading: Reading) -> UsedFiles:
    projects = [workspace.load(name) for name in workspace.projects()]
    owners = {same_file_key(notes.folder): notes for notes in projects}
    used = UsedFiles()
    for path in reading.used:
        full = Path(path).resolve()
        inside = (
            full.relative_to(workspace.folder).as_posix() if full.is_relative_to(workspace.folder) else ""
        )
        folder, _, rest = inside.partition("/")
        owner = owners.get(same_file_key(folder)) if rest else None
        if owner and owner.project == design.project:
            used.design.append(rest)
        elif owner and owner.kind is ProjectKind.LIBRARY:
            used.libraries.setdefault(owner.project, []).append(rest)
        else:
            used.elsewhere.append(path)
    return used


def refuse_incomplete(
    workspace: Workspace, reading: Reading, used: UsedFiles, manifest: Manifest, libraries: dict[str, Status]
) -> None:
    """Stop the push if an active part needs a file that others would not get."""
    found = []
    for missing in reading.missing:
        name = missing.path.replace("\\", "/").rsplit("/", 1)[-1]
        found.append(f"not found: {name}, used {missing.placements} times, first in {missing.used_in}")
        found += [f"    {hint}" for hint in _where_else(workspace, name)]
    for path in used.elsewhere:
        found.append(f"not in this project or a parts library of Plank: {path}")
    pushed = by_key(manifest.files)
    for path in used.design:
        if same_file_key(path) not in pushed:
            found.append(f"not part of this push, but the design uses it: {path}")
    for project, paths in used.libraries.items():
        released = by_key(libraries[project].notes.files)
        local = libraries[project].local
        for path in paths:
            key = same_file_key(path)
            if key not in released or key not in local or released[key].sha256 != local[key].sha256:
                found.append(f"changed or new in the library {project}, so push that first: {path}")
    if found:
        found.append(f"Inventor looked with the project file {reading.project_file}")
        raise Problem(
            "Nothing was pushed, because others would not get the complete design. Correct these files, save"
            " the design in Inventor, then push again:",
            found,
        )


def name_warnings(
    design: ProjectNotes, top: str, reading: Reading, used: UsedFiles, convention: Convention, folders: dict
) -> list[str]:
    """What breaks the naming convention, and what could not be checked. These do not stop a push."""
    project = [f"{design.folder}/{path}" for path in used.design]
    others = [f"{folders[name]}/{path}" for name, paths in used.libraries.items() for path in paths]
    warnings, in_libraries = [], 0
    if reading.project_made:
        warnings.append(
            f"this workspace had no Inventor project file, so Plank made {reading.project_file}. Make it the"
            " active project in Inventor, or Inventor will not find the parts libraries"
        )
    for violation in check_names(f"{design.folder}/{top}", project, others, convention):
        if violation.file:
            warnings.append(f"{violation.file}: {violation.message}")
        elif f"{design.folder}/" in violation.message:
            warnings.append(violation.message)
        else:
            in_libraries += 1
            log.info("%s", violation.message)
    if in_libraries:
        warnings.append(f"{in_libraries} file names occur more than once in the parts libraries; see the log")
    warnings += [
        f"a part was made from a file that is missing: {source}" for source in reading.missing_sources
    ]
    return warnings + [f"Inventor could not read this, so check it yourself: {x}" for x in reading.unreadable]


def _where_else(workspace: Workspace, name: str) -> list[str]:
    """Files with the same name in versions this PC knows. Only a person can say if it is the same part."""
    hints = []
    for project in workspace.projects():
        notes = workspace.load(project)
        for file in notes.files:
            if file.path.rsplit("/", 1)[-1].casefold() != name.casefold():
                continue
            if workspace.path(notes, file.path).exists():
                hints.append(f"a file with this name is in {notes.folder}/{file.path}")
            else:
                hints.append(f'get it with: plank pull {project} --also "{file.path}"')
    return hints
