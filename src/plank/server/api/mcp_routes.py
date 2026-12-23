"""The MCP endpoint for programmers' AI tools: one address that takes one message at a time, over HTTP."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from plank.server.api.access import needs, who
from plank.server.api.accounts import Right
from plank.server.api.bodies import read_json
from plank.server.context import ContextTools, mcp
from plank.server.errors import Refused
from plank.server.files import proposals

router = APIRouter()

LARGEST_MESSAGE = 20_000  # bytes. A question is far smaller
# The server has two cores. Further questions wait, so that pushes and pages go on as usual
_workers = ThreadPoolExecutor(2, thread_name_prefix="mcp")


@router.post("/api/mcp")
@needs(Right.READ)
async def ask(request: Request) -> Response:
    if not who(request).is_ai:
        raise Refused(403, "no_ai_token", "Make a token of the kind AI tool on the Tokens page and use that.")
    _refuse_web_pages(request)
    version = request.headers.get("mcp-protocol-version")  # comes after the first message only
    if version is not None and version not in mcp.VERSIONS:
        message = f"This server speaks these protocol versions: {', '.join(mcp.VERSIONS)}."
        return JSONResponse(mcp.error_reply(mcp.BAD_REQUEST, message), status_code=400)
    body = await request.body()  # the guard limits size and time for strangers, and this for everyone else
    if len(body) > LARGEST_MESSAGE:
        raise Refused(413, "too_large", "This message is too large. Ask a shorter question.")
    try:
        message = read_json(body)
    except (ValueError, RecursionError):
        message = None  # `answer` says that it is not a message
    state = request.app.state
    caller, proposer = who(request), None
    if Right.SUGGEST in caller.rights:  # decision 70

        def proposer(project, new):
            return proposals.propose(state.db, state.cache, state.convention, project, new, caller)

    if state.settings.redaction:  # every design, with placeholders for its values (decision 67)
        tools = ContextTools(state.db, state.cache, state.documents, proposer=proposer)
        table = state.redaction_book.table
    else:  # unredacted, so only what an admin opened (decision 46)
        only = state.settings.ai_projects
        tools, table = ContextTools(state.db, state.cache, state.documents, only, proposer), None
    reply = await asyncio.get_running_loop().run_in_executor(_workers, mcp.answer, message, tools, table)
    if reply is None:
        return Response(status_code=202)
    broken = reply.get("error", {}).get("code") == mcp.BAD_REQUEST
    return JSONResponse(reply, status_code=400 if broken else 200)


def _refuse_web_pages(request: Request) -> None:
    """The protocol demands this. Programs send no Origin; a web page that somebody has open does."""
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        raise Refused(403, "other_site", "Web pages may not use this address.")
