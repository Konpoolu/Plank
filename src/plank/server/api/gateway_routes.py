"""The redacting gateway: Claude Code's requests to Anthropic, with CAD values hidden (docs/redaction.md).

Claude Code is told to use it with ANTHROPIC_BASE_URL=https://<server>/api/gateway. It sends the person's own
Anthropic sign-in in `authorization`, which is passed on, and Plank's token in `x-plank-token`, which is not.
It sends only to Anthropic, only these two addresses, so nobody can use it to reach anything else.

Answers are in Anthropic's form for errors, so that Claude Code shows the reason. Never log a body or a
header.
"""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from plank.server.api.access import TOKEN_HEADER, needs, who
from plank.server.api.accounts import Right
from plank.server.redaction.gateway import PATHS, answer, request_headers
from plank.server.redaction.messages import redact_request
from plank.server.redaction.text import RedactionError

router = APIRouter()

LARGEST_REQUEST = 16_000_000  # bytes. A very long conversation is a few megabytes
AT_ONCE = 24  # requests on their way to Anthropic for everyone together: about 10 programmers
FOR_ONE_PERSON = 8  # Claude Code runs helpers side by side
TRY_AGAIN = 3  # seconds. Claude Code then waits and asks again by itself
_workers = ThreadPoolExecutor(
    2, thread_name_prefix="gateway"
)  # redacting uses the processor; it has two cores
# These only wait for Anthropic. In threads of their own, because the check of who sends a large request
# (guard.py) uses the shared ones, and pushes would wait for Claude
_senders = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="gateway-send")


@router.post("/api/gateway/v1/messages")
@needs(Right.GATEWAY)
async def messages(request: Request) -> Response:
    return await _forward(request, "messages", restore=True)


@router.post("/api/gateway/v1/messages/count_tokens")
@needs(Right.GATEWAY)
async def count_tokens(request: Request) -> Response:
    return await _forward(request, "count_tokens", restore=False)


def _error(status: int, kind: str, message: str, again: bool = False) -> Response:
    body = {"type": "error", "error": {"type": kind, "message": f"Plank: {message}"}}
    # Not JSONResponse: it cannot write half an emoji, and a message may repeat one from the request
    headers = (
        {"x-should-retry": "true", "retry-after": str(TRY_AGAIN)} if again else {"x-should-retry": "false"}
    )
    return Response(json.dumps(body), status, headers, "application/json")


class _Places:
    """How many requests are on their way, for everyone and for each person."""

    def __init__(self):
        self._lock, self._all, self._each = threading.Lock(), 0, {}

    def take(self, person: int) -> bool:
        with self._lock:
            if self._all >= AT_ONCE or self._each.get(person, 0) >= FOR_ONE_PERSON:
                return False
            self._all += 1
            self._each[person] = self._each.get(person, 0) + 1
            return True

    def give_back(self, person: int) -> None:
        with self._lock:
            self._all -= 1
            self._each[person] -= 1
            if not self._each[person]:
                del self._each[person]


_places = _Places()


class _Place:
    """One taken place, given back exactly once: when the reply ends, or when the visitor leaves."""

    def __init__(self, person: int):
        self._person, self._held = person, True
        self._lock = threading.Lock()

    def give_back(self) -> None:
        with self._lock:
            if self._held:
                self._held = False
                _places.give_back(self._person)


async def _forward(request: Request, kind: str, restore: bool) -> Response:
    caller = who(request)
    if not caller.is_ai:
        return _error(
            403, "permission_error", "make a token of the kind AI tool on the Tokens page and use that."
        )
    if TOKEN_HEADER not in request.headers:
        message = "put your Plank token in the header x-plank-token (ANTHROPIC_CUSTOM_HEADERS)."
        return _error(401, "authentication_error", message)
    if "origin" in request.headers:
        return _error(403, "permission_error", "web pages may not use this address.")
    if not _places.take(caller.id):
        return _error(429, "rate_limit_error", "too many requests at once. Wait a moment.", again=True)
    place = _Place(caller.id)
    try:
        reply = await _send(request, kind, restore)
    except BaseException:
        place.give_back()
        raise
    if isinstance(reply, StreamingResponse):
        reply.body_iterator = _giving_back(reply.body_iterator, place)
        reply.background = BackgroundTask(place.give_back)
    else:
        place.give_back()
    return reply


async def _giving_back(chunks, place: _Place):
    try:
        async for chunk in chunks:
            yield chunk
    finally:
        place.give_back()


async def _send(request: Request, kind: str, restore: bool) -> Response:
    state, loop = request.app.state, asyncio.get_running_loop()
    body = await request.body()  # the guard limits size and time for strangers, and this for everyone else
    if len(body) > LARGEST_REQUEST:
        return _error(413, "request_too_large", "this conversation is too long for Plank. Start a new one.")
    table = None
    if state.settings.redaction:
        try:
            table = await loop.run_in_executor(_workers, state.redaction_book.table)
        except RedactionError as error:
            return _error(503, "api_error", f"redaction is not ready, so nothing was sent: {error}.")
        try:
            parsed = json.loads(body)
            if not isinstance(parsed, dict):
                raise RedactionError("the request is not a JSON object")
            redacted = await loop.run_in_executor(_workers, redact_request, parsed, table)
            body = json.dumps(redacted).encode()
        except (ValueError, RecursionError):
            return _error(400, "invalid_request_error", "the request is not JSON.")
        except RedactionError as error:
            return _error(403, "permission_error", f"nothing was sent: {error}.")
    query = "beta=true" if request.query_params.get("beta") == "true" else ""
    headers = request_headers(list(request.headers.items()))
    try:
        reply = await loop.run_in_executor(_senders, state.anthropic.send, PATHS[kind], query, headers, body)
        result = await loop.run_in_executor(_senders, answer, reply, table, restore)
    except RedactionError:
        return _error(502, "api_error", "Anthropic's reply could not be restored.")
    except OSError:
        return _error(502, "api_error", "Anthropic could not be reached. Try again.", again=True)
    if result.stream is not None:
        return StreamingResponse(result.stream, status_code=result.status, headers=result.headers)
    return Response(result.body, status_code=result.status, headers=result.headers)
