"""What happens to every request before any route: size and time limits, safe headers and one log line."""

import asyncio
import logging
import re
import time

from starlette.requests import Request

from plank.shared.api import ErrorReply

log = logging.getLogger("plank.server.requests")

# A body is read into memory before the route runs, so it has to be small. Only file contents may be larger:
# their route writes them to disk piece by piece.
LARGEST_BODY = 20_000_000
# That reading happens before the role check, so strangers get far less. It is plenty for every form.
LARGEST_FROM_STRANGERS = 100_000
SECONDS_FOR_STRANGERS = 30  # for a whole body, so that nobody holds connections open by sending very slowly
SECONDS_FOR_RESULT = 600  # for the Windows host's result, which is also written to disk piece by piece

# A reply can be ready before the whole body has arrived, as for an upload that is refused. An honest sender
# reads the reply only after sending everything, so the rest is read and dropped, but not for ever
SECONDS_FOR_REST = 30
SLOWEST_REST = 100_000  # bytes per second. Whoever keeps this up gets more time
LONGEST_REST = 600  # seconds

HEADERS = {
    b"content-security-policy": b"default-src 'none'; style-src 'self'; form-action 'self';"
    b" frame-ancestors 'none'; base-uri 'none'",
    b"referrer-policy": b"same-origin",  # a one-time link is never passed on to another site
    b"x-content-type-options": b"nosniff",
    b"cache-control": b"no-store",
}
# For visitors over HTTPS: browsers then refuse to open this name without it for 30 days
ONLY_HTTPS = (b"strict-transport-security", b"max-age=2592000")


# What an idle or working host sends all day. At the usual level these would push real events out of the log.
ROUTINE = {
    ("/api/host/status", 204),
    ("/api/host/model/next", 204),
    ("/api/host/jobs/claim", 204),  # nothing to do; a real claim answers 200
    ("/api/host/jobs/{job}/heartbeat", 200),
}
RESULT = re.compile(r"/api/host/jobs/[^/]+/result")
# A file that an edit job changed: as large as a pushed file, and its route also checks before reading
EDITED_FILE = re.compile(r"/api/host/jobs/[^/]+/files/[^/]+")


class Guard:
    def __init__(self, app, crashed):
        self.app = app
        self.crashed = crashed  # makes the reply after an unexpected problem

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started, status = time.monotonic(), 0
        receive = body = _Body(scope, receive)
        closing = False

        async def send_and_note(message):
            nonlocal status, closing
            if message["type"] == "http.response.start":
                status = message["status"]
                sent = {name.lower() for name, _ in message["headers"]}
                message["headers"] = [*message["headers"], *(h for h in HEADERS.items() if h[0] not in sent)]
                if scope["scheme"] == "https":
                    message["headers"].append(ONLY_HTTPS)
                if not body.is_complete:
                    closing = True
                    message["headers"].append((b"connection", b"close"))
            elif closing and not message.get("more_body", False):
                await send({**message, "more_body": True})  # the reply itself does not wait
                await body.drop_rest()
                message = {"type": "http.response.body"}  # and this ends the connection
            await send(message)

        try:
            if _too_large(scope):
                await _refuse(send_and_note)
            elif _is_upload(scope):  # its route checks the role before it reads anything
                await self.app(scope, receive, send_and_note)
            elif _is_result(scope):  # the same, and it must not take for ever
                await self.app(scope, _in_time(receive, SECONDS_FOR_RESULT), send_and_note)
            elif _length(scope) <= LARGEST_FROM_STRANGERS:
                await self.app(scope, _in_time(receive, SECONDS_FOR_STRANGERS), send_and_note)
            elif not await asyncio.to_thread(_has_token, scope):
                await _refuse(send_and_note)
            else:
                await self.app(scope, receive, send_and_note)
        except Exception as error:
            # Here and not outside the guard, so that this reply is logged and gets the safe headers too
            reply = self.crashed(Request(scope), error)
            if status:
                raise  # half a reply is on its way: breaking the connection shows that it is not complete
            await reply(scope, receive, send_and_note)
        finally:
            # The pattern, such as /set-password/{link}, never the address: that can hold a one-time link
            pattern = getattr(scope.get("route"), "path", "(no such page)")
            method, seconds = scope["method"][:10], time.monotonic() - started
            level = logging.DEBUG if (pattern, status) in ROUTINE else logging.INFO
            log.log(level, "%s %s -> %s in %.2f s", method, pattern, status, seconds)


class _Body:
    """`receive`, which also knows whether the whole body has arrived."""

    def __init__(self, scope, receive):
        self._receive, self.is_complete = receive, _length(scope) == 0

    async def __call__(self):
        message = await self._receive()
        if not message.get("more_body", False):
            self.is_complete = True  # also when the visitor has left
        return message

    async def drop_rest(self) -> None:
        start, size = time.monotonic(), 0
        while not self.is_complete:
            allowed = min(SECONDS_FOR_REST + size / SLOWEST_REST, LONGEST_REST)
            try:
                message = await asyncio.wait_for(self(), start + allowed - time.monotonic())
            except TimeoutError:
                return
            size += len(message.get("body", b""))


def _is_upload(scope) -> bool:
    """A file's bytes, from the file manager or from an edit job on the Windows host."""
    path = scope["path"]
    if scope["method"] != "PUT":
        return False
    return path.startswith("/api/files/") or EDITED_FILE.fullmatch(path) is not None


def _is_result(scope) -> bool:
    """The Windows host's extraction.json."""
    return scope["method"] == "PUT" and RESULT.fullmatch(scope["path"]) is not None


def _too_large(scope) -> bool:
    return not _is_upload(scope) and not _is_result(scope) and _length(scope) > LARGEST_BODY


def _length(scope) -> float:
    headers = dict(scope["headers"])
    length = headers.get(b"content-length", b"0")
    if b"transfer-encoding" in headers or not length.isdigit():
        return float("inf")  # no size given
    return int(length[:20])


def _has_token(scope) -> bool:
    """Only programs send large requests: the file manager's list of files."""
    headers = dict(scope["headers"])
    if b"x-plank-token" in headers:  # the gateway's (access.TOKEN_HEADER)
        return scope["app"].state.knows_token(headers[b"x-plank-token"].decode("latin-1").strip())
    scheme, _, token = headers.get(b"authorization", b"").decode("latin-1").partition(" ")
    return scheme.lower() == "bearer" and scope["app"].state.knows_token(token.strip())


def _in_time(receive, seconds: float):
    """The same as `receive`, but the whole body has to arrive within the limit."""
    end, complete = time.monotonic() + seconds, False

    async def receive_in_time():
        nonlocal complete
        if complete:
            return await receive()  # waiting for the visitor to leave may take as long as the reply does
        try:
            message = await asyncio.wait_for(receive(), end - time.monotonic())
        except TimeoutError:
            return {"type": "http.disconnect"}
        complete = not message.get("more_body", False)
        return message

    return receive_in_time


async def _refuse(send) -> None:
    body = ErrorReply(code="too_large", message="This is too large for the server. Send less at once.")
    text = body.model_dump_json().encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(text)).encode())]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": text})
