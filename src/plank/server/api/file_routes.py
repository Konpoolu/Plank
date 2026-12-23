"""Projects, versions and files, for the file manager and later the Windows host."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from plank.server.api.access import needs, who
from plank.server.api.accounts import Caller, Right
from plank.server.api.bodies import CarefulRoute
from plank.server.errors import Refused
from plank.server.files import locks, versions
from plank.shared.api import (
    CheckOut,
    CheckReply,
    Lock,
    NewProject,
    NewVersion,
    Project,
    Restore,
    UndoCheckOut,
    Version,
)
from plank.shared.convention import FileRules
from plank.shared.schema import Sha256, VersionId

log = logging.getLogger("plank.server.files")
router = APIRouter(route_class=CarefulRoute)
Who = Annotated[Caller, Depends(who)]

PIECE = 1_000_000  # bytes of a file in memory at a time


class CadFile(FileResponse):
    chunk_size = PIECE  # the usual 64 KB would mean many more trips to the disk's thread and back


def _rules(request: Request) -> FileRules:
    return request.app.state.convention.files


@router.get("/api/convention")
@needs(Right.READ)
def convention(request: Request) -> Response:
    return Response(request.app.state.convention.model_dump_json(), media_type="application/json")


@router.get("/api/projects")
@needs(Right.READ)
def list_projects(request: Request) -> list[Project]:
    with request.app.state.db.read() as con:
        return versions.list_projects(con)


@router.post("/api/projects")
@needs(Right.PUSH)
def create_project(request: Request, caller: Who, new: NewProject) -> Project:
    with request.app.state.db.write() as con:
        return versions.create_project(con, new, caller)


@router.get("/api/projects/{project}/versions")
@needs(Right.READ)
def list_versions(request: Request, project: str) -> list[Version]:
    with request.app.state.db.read() as con:
        return versions.list_versions(con, project)


@router.get("/api/projects/{project}/versions/{version}/manifest")
@needs(Right.READ)
def manifest(request: Request, project: str, version: VersionId) -> Response:
    with request.app.state.db.read() as con:
        return Response(versions.manifest_text(con, project, version), media_type="application/json")


@router.post("/api/projects/{project}/check")
@needs(Right.PUSH)
def check_push(request: Request, caller: Who, project: str, new: NewVersion) -> CheckReply:
    with request.app.state.db.read() as con:
        return versions.check_push(con, request.app.state.store, _rules(request), project, new, caller)


@router.post("/api/projects/{project}/versions")
@needs(Right.PUSH)
def release(request: Request, caller: Who, project: str, new: NewVersion) -> Version:
    state = request.app.state
    return versions.release(state.db, state.store, _rules(request), project, new, caller)


@router.post("/api/projects/{project}/versions/{version}/restore")
@needs(Right.PUSH)
def restore(request: Request, caller: Who, project: str, version: VersionId, wanted: Restore) -> Version:
    return versions.restore(request.app.state.db, request.app.state.store, project, version, wanted, caller)


@router.get("/api/projects/{project}/locks")
@needs(Right.READ)
def list_locks(request: Request, project: str) -> list[Lock]:
    with request.app.state.db.read() as con:
        return locks.list_locks(con, project)


@router.post("/api/projects/{project}/check-out", status_code=204)
@needs(Right.PUSH)
def check_out(request: Request, caller: Who, project: str, wanted: CheckOut) -> None:
    with request.app.state.db.write() as con:
        latest = versions.latest_manifest(con, project)
        base = versions.read_manifest(con, project, wanted.base_version) if wanted.base_version else None
        locks.check_out(con, project, wanted.paths, latest, base, caller)


@router.post("/api/projects/{project}/undo-check-out", status_code=204)
@needs(Right.PUSH)
def undo_check_out(request: Request, caller: Who, project: str, wanted: UndoCheckOut) -> None:
    with request.app.state.db.write() as con:
        locks.undo_check_out(con, project, wanted.paths, caller)


@router.get("/api/files/{sha256}")
@needs(Right.DOWNLOAD)
def download(request: Request, sha256: Sha256) -> CadFile:
    with request.app.state.db.read() as con:
        versions.need_released(con, sha256)
    path = request.app.state.store.path(sha256)
    if not path.is_file():
        log.error("a released file is missing from the disk: %s", path)
        raise Refused(
            500,
            "file_lost",
            "The server lost this file, although a released version needs it. Tell an admin, who can bring it"
            " back from the backup.",
        )
    return CadFile(path, media_type="application/octet-stream")


@router.put("/api/files/{sha256}", status_code=204)
@needs(Right.PUSH)
async def upload(request: Request, sha256: Sha256) -> None:
    """Receive one file. It stays invisible until a version that holds it is released."""
    await receive(request, sha256)


async def receive(request: Request, sha256: str) -> None:
    """Also for the files that an edit job changed (host_routes.py)."""
    announced = request.headers.get("content-length", "0")
    store = request.app.state.store
    with store.receive(sha256, int(announced) if announced.isdigit() else 0) as file:
        waiting = bytearray()
        async for piece in request.stream():
            waiting += piece
            if len(waiting) >= PIECE:
                await run_in_threadpool(file.write, bytes(waiting))
                waiting.clear()
        await run_in_threadpool(file.write, bytes(waiting))
        await run_in_threadpool(file.finish)
