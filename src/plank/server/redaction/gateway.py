"""Sending an AI tool's request on to Anthropic and its reply back (docs/redaction.md).

It sends only to one fixed address, so it can never carry requests to any other server. Python's own
`http.client` reads the reply line by line, so a streamed reply goes on to Claude Code as it comes.

Never log a header, a body or the person's sign-in: they hold CAD values and secrets.
"""

import http.client
import json
import ssl
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from plank.server.redaction.messages import StreamRestorer, restore_message
from plank.server.redaction.text import RedactionError, Table

ANTHROPIC = "api.anthropic.com"
PATHS = {"messages": "/v1/messages", "count_tokens": "/v1/messages/count_tokens"}
SECONDS_TO_CONNECT = 15
SECONDS_IDLE = 300  # as long as Claude Code itself waits for the next piece of a reply

# Never passed on: they belong to this connection, to Plank or to the proxy in front of it
REQUEST_DROPPED = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "te",
    "upgrade",
    "accept-encoding",  # Plank must read the reply, so it asks for plain text
    "cookie",
    "x-plank-token",
    "forwarded",
    "x-real-ip",
    "via",
    "origin",
    "referer",
}
REQUEST_DROPPED_STARTS = ("x-forwarded-", "tailscale-", "proxy-")
REPLY_DROPPED = {
    "content-length",
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-encoding",
    "set-cookie",
}


def request_headers(headers: list[tuple[str, str]]) -> dict[str, str]:
    """Everything the tool sent, such as `authorization` and every `anthropic-*` header, except the list
    above.
    """
    kept = {}
    for name, value in headers:
        lower = name.lower()
        if lower in REQUEST_DROPPED or lower.startswith(REQUEST_DROPPED_STARTS):
            continue
        kept[lower] = value
    kept["accept-encoding"] = "identity"
    return kept


def reply_headers(headers: list[tuple[str, str]]) -> dict[str, str]:
    return {name.lower(): value for name, value in headers if name.lower() not in REPLY_DROPPED}


class Reply(Protocol):
    status: int

    def getheaders(self) -> list[tuple[str, str]]: ...
    def read(self) -> bytes: ...
    def readline(self) -> bytes: ...
    def close(self) -> None: ...


class Upstream:
    """Anthropic itself. Tests use an invented one with the same `send`."""

    def send(self, path: str, query: str, headers: dict[str, str], body: bytes) -> Reply:
        connection = http.client.HTTPSConnection(
            ANTHROPIC, 443, timeout=SECONDS_TO_CONNECT, context=ssl.create_default_context()
        )
        try:
            connection.request("POST", f"{path}?{query}" if query else path, body=body, headers=headers)
            if connection.sock is not None:
                connection.sock.settimeout(SECONDS_IDLE)
            return connection.getresponse()
        except http.client.HTTPException as error:  # what came back is no HTTP
            raise ConnectionError("Anthropic's reply could not be understood") from error


@dataclass
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes | None = None  # a whole reply
    stream: Iterator[bytes] | None = None  # or a streamed one


def answer(reply: Reply, table: Table | None, restore: bool) -> Answer:
    """The reply as the tool should get it. `table` is None when redaction is off."""
    headers = reply_headers(reply.getheaders())
    streamed = headers.get("content-type", "").startswith("text/event-stream")
    if reply.status != 200 or table is None or not restore:
        # Errors go back as Anthropic wrote them, which Claude Code needs; they hold placeholders at most
        if streamed:
            return Answer(reply.status, headers, stream=_lines(reply))
        body = reply.read()
        reply.close()
        return Answer(reply.status, headers, body=body)
    if streamed:
        return Answer(reply.status, headers, stream=_restored_events(reply, table))
    try:
        message = json.loads(reply.read())
        reply.close()
        body = json.dumps(restore_message(message, table)).encode()
    except (ValueError, AttributeError, TypeError, http.client.HTTPException) as error:
        raise RedactionError("Anthropic's reply could not be read") from error
    return Answer(reply.status, headers, body=body)


def _lines(reply: Reply) -> Iterator[bytes]:
    try:
        while line := reply.readline():
            yield line
    finally:
        reply.close()


def _restored_events(reply: Reply, table: Table) -> Iterator[bytes]:
    """Each server-sent event, with its placeholders restored. Comments and blank lines keep their place."""
    restorer, name, data = StreamRestorer(table), None, []
    try:
        while line := reply.readline():
            text = line.decode("utf-8").rstrip("\r\n")
            if text.startswith("event:"):
                name = text[6:].strip()
            elif text.startswith("data:"):
                data.append(text[5:].removeprefix(" "))
            elif text == "":
                if data:
                    yield from _events_out(restorer, name, "\n".join(data))
                elif name:
                    yield f"event: {name}\n\n".encode()
                name, data = None, []
            else:
                yield (text + "\n").encode()  # a comment, which streams may hold
        if data:
            yield from _events_out(restorer, name, "\n".join(data))
    except (RedactionError, ValueError, UnicodeDecodeError):
        # Half the reply is on its way. Say so in the stream, as Anthropic does, and stop
        error = {
            "type": "error",
            "error": {"type": "api_error", "message": "Plank could not restore this reply."},
        }
        yield f"event: error\ndata: {json.dumps(error)}\n\n".encode()
    finally:
        reply.close()


def _events_out(restorer: StreamRestorer, name: str | None, data: str) -> Iterator[bytes]:
    event = json.loads(data)
    if not isinstance(event, dict):
        raise RedactionError("an event is not an object")
    for out in restorer.events(event):
        kind = out.get("type", name) or "message"
        yield f"event: {kind}\ndata: {json.dumps(out)}\n\n".encode()
