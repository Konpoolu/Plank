"""The CAD cache, for programmers and their AI tools: docs/cad-cache-format.md."""

from typing import Annotated

from fastapi import APIRouter, Path, Request
from fastapi.responses import Response

from plank.server.api.access import needs
from plank.server.api.accounts import Right
from plank.server.cache import INDEX
from plank.server.errors import Refused
from plank.server.jobs.status import cache_status, has_cache, notice_for
from plank.shared.api import CacheStatus
from plank.shared.paths import check_path, same_file_key

router = APIRouter()

NEWEST_READ = "current"  # instead of a version: the newest one that has a cache
WhichVersion = Annotated[str, Path(pattern=r"^(current|v([0-9]{4}|[1-9][0-9]{4,8}))$")]


@router.get("/api/projects/{project}/cache")
@needs(Right.READ)
def status(request: Request, project: str) -> CacheStatus:
    return cache_status(request.app.state.db, request.app.state.cache, project)


@router.get("/api/projects/{project}/cache/{version}/{path:path}")
@needs(Right.READ)
def read(request: Request, project: str, version: WhichVersion, path: str) -> Response:
    """One text file. CAD.md starts with a warning when a newer version could not be shown."""
    db, folder = request.app.state.db, request.app.state.cache
    found = cache_status(db, folder, project)  # refuses a project that does not exist
    if version == NEWEST_READ:
        version = found.current
    shown = version and has_cache(db, folder, project, version) and _is_safe(path)
    text = folder.read(project, version, path) if shown else None
    if text is None:
        raise Refused(404, "no_cache_file", f"There is no such file in the CAD cache. {found.notice or ''}")
    if same_file_key(path) == same_file_key(INDEX) and (notice := notice_for(found, version)):
        text = f"> **Warning:** {notice}\n\n{text}"
    return Response(text, media_type="application/json" if path.endswith(".json") else "text/markdown")


def _is_safe(path: str) -> bool:
    """The address comes from a stranger. CacheFolder checks too; here, so that no mistake there matters."""
    try:
        check_path(path)
        return all(len(name.encode()) <= 255 for name in path.split("/"))  # the most a disk accepts
    except ValueError:
        return False
