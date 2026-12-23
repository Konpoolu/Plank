"""Requests of a computer that runs a local model for the server: docs/server-host-protocol.md."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from plank.server.api.access import needs, who
from plank.server.api.accounts import Right
from plank.server.api.bodies import CarefulRoute
from plank.server.errors import Refused
from plank.shared.schema import Schema

router = APIRouter(route_class=CarefulRoute)

WAIT = 5  # seconds that a request for work may stay open. So a question starts at once
LOOK = 0.2


class ModelReply(Schema):
    text: Annotated[str, Field(max_length=5_000)] | None = None  # None: the model gave no reply


@router.post("/api/host/model/next", responses={204: {}})
@needs(Right.HOST)
async def next_request(request: Request) -> Response:
    """Waits without a thread, so computers that are idle cost the server nearly nothing."""
    desk, host = request.app.state.models, who(request).id
    for _ in range(round(WAIT / LOOK)):
        if found := desk.take(host):
            return JSONResponse(found)
        if await request.is_disconnected():  # do not hand a question to nobody
            break
        await asyncio.sleep(LOOK)
    return Response(status_code=204)


@router.post("/api/host/model/{number}/reply", status_code=204)
@needs(Right.HOST)
def reply(request: Request, number: Annotated[int, Path(ge=1, le=2**53)], sent: ModelReply) -> None:
    if not request.app.state.models.give(number, who(request).id, sent.text):
        raise Refused(410, "nobody_waits", "Nobody waits for this reply any more.")
