"""The portal's pages about one design: its versions, what each push changed, and its violations.

Only for people who signed in with a password: an AI tool's token may read only the projects that an admin
opened to it (`ai_projects`), and these pages would show any of them.
"""

from fastapi import APIRouter, Request

from plank.server.api.access import needs
from plank.server.api.accounts import Right
from plank.server.context.tools import ContextTools
from plank.server.files import versions
from plank.server.jobs import status
from plank.server.portal.pages import Who, only_people, show
from plank.shared.schema import ProjectId, VersionId

router = APIRouter()


def _tools(request: Request) -> ContextTools:
    state = request.app.state
    return ContextTools(state.db, state.cache, state.documents)


@router.get("/designs/{project}")
@needs(Right.READ)
def design_page(request: Request, caller: Who, project: ProjectId):
    only_people(caller)
    state = request.app.state
    found = status.cache_status(state.db, state.cache, project)  # refuses a project that does not exist
    readable = set(status.readable_versions(state.db, state.cache, project))
    with state.db.read() as con:
        pushed = versions.list_versions(con, project)
    return show(request, "design.html", design=found, versions=pushed, readable=readable)


@router.get("/designs/{project}/{version}/changes")
@needs(Right.READ)
def changes_page(request: Request, caller: Who, project: ProjectId, version: VersionId):
    only_people(caller)
    shown = _tools(request).change_lines(project, version)
    return show(request, "changes.html", project=project, shown=shown, groups=_grouped(shown.lines))


def _grouped(lines: list[str]) -> list[tuple[str, list[str]]]:
    """The lines of `compare`: a place such as "CAD.md > Motors:", then its changes, each after "- "."""
    groups: list[tuple[str, list[str]]] = []
    for line in lines:
        if line.startswith("- ") and groups:
            groups[-1][1].append(line[2:])
        elif line:
            groups.append((line.removesuffix(":"), []))
    return groups


@router.get("/designs/{project}/{version}/violations")
@needs(Right.READ)
def violations_page(request: Request, caller: Who, project: ProjectId, version: VersionId):
    only_people(caller)
    shown = _tools(request).violation_rows(project, version)
    kinds: dict[str, list] = {}
    for row in shown.rows:
        kinds.setdefault(row.section, []).append(row)
    return show(request, "violations.html", project=project, shown=shown, kinds=kinds)
