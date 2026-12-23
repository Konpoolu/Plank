"""Requests of the Windows host, which reads CAD with Inventor: docs/server-host-protocol.md.

Every one needs Right.HOST, which only a host's own token gives.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from plank.server.api import file_routes
from plank.server.api.access import needs, who
from plank.server.api.accounts import Caller, Right
from plank.server.api.bodies import CarefulRoute
from plank.server.files import proposals, versions
from plank.server.files.versions import version_id
from plank.server.jobs import queue, results
from plank.shared.edits import EditResult
from plank.shared.jobs import (
    LEASE_HEADER,
    Heartbeat,
    HeartbeatReply,
    HostStatus,
    Job,
    JobFailure,
    JobFailureReply,
    JobFiles,
    JobType,
    ReleasedManifest,
)
from plank.shared.schema import Sha256

router = APIRouter(route_class=CarefulRoute)
Host = Annotated[Caller, Depends(who)]
JobNumber = Annotated[int, Path(ge=1, le=2**53)]
Lease = Annotated[str, Header(alias=LEASE_HEADER)]


@router.post("/api/host/status", status_code=204)
@needs(Right.HOST)
def status(request: Request, host: Host, sent: HostStatus) -> None:
    with request.app.state.db.write() as con:
        queue.save_status(con, host, sent)


@router.post("/api/host/jobs/claim", response_model=Job, responses={204: {}})
@needs(Right.HOST)
def claim(request: Request, host: Host):
    claimed = queue.claim(request.app.state.db, host)
    if claimed is None:
        return Response(status_code=204)
    job, lease = claimed
    order = None
    if job["proposal"] is not None:
        with request.app.state.db.read() as con:
            order = proposals.order_of(con, job)
    return Job(
        id=str(job["id"]),
        type=JobType.EXTRACT if order is None else JobType.EDIT,
        edit=order,
        project=job["project"],
        version=version_id(job["number"]),
        attempt=job["attempt"],
        lease_id=lease,
        convention=request.app.state.convention,
        gear_words=request.app.state.gear_words,
    )


@router.post("/api/host/jobs/{job}/heartbeat")
@needs(Right.HOST)
def heartbeat(request: Request, host: Host, job: JobNumber, sent: Heartbeat) -> HeartbeatReply:
    with request.app.state.db.write() as con:
        return HeartbeatReply(lease_valid=queue.renew(con, job, sent.lease_id, host, sent.step))


@router.get("/api/host/jobs/{job}/files")
@needs(Right.HOST)
def files(request: Request, host: Host, job: JobNumber, lease: Lease = "") -> JobFiles:
    with request.app.state.db.read() as con:
        row = queue.need_lease(con, job, lease, host)
        places = [(name, version_id(number)) for name, number in queue.design_and_libraries(con, row)]
        design, *libraries = [
            ReleasedManifest(version=version, manifest=versions.read_manifest(con, name, version))
            for name, version in places
        ]
    return JobFiles(design=design, libraries=libraries)


@router.get("/api/host/jobs/{job}/files/{sha256}")
@needs(Right.HOST)
def download(
    request: Request, host: Host, job: JobNumber, sha256: Sha256, lease: Lease = ""
) -> file_routes.CadFile:
    with request.app.state.db.read() as con:
        queue.need_file_of_job(con, queue.need_lease(con, job, lease, host), sha256)
    return file_routes.download(request, sha256)


@router.put("/api/host/jobs/{job}/files/{sha256}", status_code=204)
@needs(Right.HOST)
async def upload(request: Request, host: Host, job: JobNumber, sha256: Sha256, lease: Lease = "") -> None:
    """A file that an edit job changed. Only while the host holds an edit job; like a push, it stays invisible
    until a version holds it, and a proposal never does before it is accepted."""
    await run_in_threadpool(_need_edit_job, request.app.state.db, job, lease, host)
    await file_routes.receive(request, sha256)


def _need_edit_job(db, job: int, lease: str, host: Caller) -> None:
    with db.read() as con:
        proposals.need_edit_job(con, job, lease, host)


@router.put("/api/host/jobs/{job}/edit-result", status_code=204)
@needs(Right.HOST)
def edit_result(request: Request, host: Host, job: JobNumber, sent: EditResult) -> None:
    proposals.receive_result(request.app.state.db, request.app.state.store, job, sent, host)


@router.put("/api/host/jobs/{job}/result", status_code=204)
@needs(Right.HOST)
async def result(request: Request, host: Host, job: JobNumber, lease: Lease = "") -> None:
    """The bytes of extraction.json. The token and the lease are checked before any of them are read."""
    state = request.app.state
    if await run_in_threadpool(_already_delivered, state.db, job, lease, host):
        return
    announced = request.headers.get("content-length", "0")
    size = int(announced) if announced.isdigit() else 0
    with state.results.only_one(job):
        try:
            with state.results.receive(state.store, size) as incoming:
                waiting = bytearray()
                async for piece in request.stream():
                    waiting += piece
                    if len(waiting) >= file_routes.PIECE:
                        await run_in_threadpool(incoming.write, bytes(waiting))
                        waiting.clear()
                await run_in_threadpool(incoming.write, bytes(waiting))
                async with results.turn_to_check():
                    await run_in_threadpool(
                        results.accept, state.db, state.cache, state.convention, job, lease, host, incoming
                    )
        except results.BadResult as problem:
            raise await run_in_threadpool(results.refuse, state.db, job, lease, host, problem) from None


def _already_delivered(db, job: int, lease: str, host: Caller) -> bool:
    with db.read() as con:
        if queue.already_delivered(con, job, lease, host):
            return True
        queue.need_lease(con, job, lease, host)
        return False


@router.post("/api/host/jobs/{job}/fail")
@needs(Right.HOST)
def fail(request: Request, host: Host, job: JobNumber, sent: JobFailure) -> JobFailureReply:
    with request.app.state.db.write() as con:
        return JobFailureReply(will_retry=queue.fail(con, job, sent.lease_id, host, sent.reason))
