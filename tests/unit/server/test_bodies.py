"""Requests made to fill the server's memory, or to hold its connections open."""

import http.client
import socket
import threading
import time
import tracemalloc

import pytest
import uvicorn
from fastapi.routing import APIRoute

from plank.server.api import account_routes, bodies, cache_routes, file_routes, guard, host_routes
from plank.shared.extraction import Extraction

MANY = 50_000
EMPTY = b",".join([b"{}"] * MANY)
NAMES = b",".join(b'"%d":0' % n for n in range(MANY))
VERSIONS, CHECK_OUT = "/api/projects/demo/versions", "/api/projects/demo/check-out"


@pytest.mark.parametrize(
    "path, body",
    [
        (VERSIONS, b'{"manifest":{"files":[' + EMPTY + b"]}}"),
        (VERSIONS, b'{"manifest":{"libraries":[' + EMPTY + b"]}}"),
        (VERSIONS, b'{"manifest":{' + NAMES + b"}}"),
        (VERSIONS, b'{"manifest":{"files":[{' + NAMES + b"}]}}"),
        ("/api/projects/demo/check", b'{"manifest":{"files":[' + EMPTY + b"]}}"),
        (CHECK_OUT, b'{"paths":[' + EMPTY + b"]}"),
        ("/api/projects/demo/undo-check-out", b'{"paths":[' + EMPTY + b"]}"),
        ("/api/projects", b"{" + NAMES + b"}"),
    ],
)
def test_a_body_full_of_mistakes_does_not_fill_the_memory(designer, path, body):
    """Described one by one, 1 MB of mistakes needed more than 1 GB."""
    headers = designer.token() | JSON
    tracemalloc.start()
    try:
        reply = designer.page.post(path, content=body, headers=headers)
        _, most = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert reply.status_code == 422, reply.text
    assert most < 20_000_000


JSON = {"content-type": "application/json"}


def test_the_reply_still_names_the_place(designer):
    body = {"manifest": {"files": [{"path": "a.ipt", "size": -1}]}, "message": "x"}
    text = designer.page.post(VERSIONS, json=body, headers=designer.token()).json()["message"]
    assert "manifest.files.0.size" in text


def test_a_body_with_far_too_many_values(designer, monkeypatch):
    monkeypatch.setattr(bodies.read_json, "__defaults__", (10,))
    reply = designer.page.post(CHECK_OUT, json={"paths": ["a"] * 20}, headers=designer.token())
    assert reply.status_code == 422 and reply.json()["code"] == "bad_request"


@pytest.mark.parametrize("path", [CHECK_OUT, "/api/projects/demo/undo-check-out", VERSIONS, "/api/projects"])
@pytest.mark.parametrize("value", [rb'"\ud83d"', b"[" * 100_000, b"[" * 500 + b"]" * 500])
def test_json_that_no_program_sends(designer, path, value):
    """Half an emoji, and lists in lists: each stopped the request with an unexpected problem."""
    body = b'{"paths": [%b], "id": %b, "message": %b, "base_version": "v0001"}' % ((value,) * 3)
    reply = designer.page.post(path, content=body, headers=designer.token() | JSON)
    assert reply.status_code in (400, 422), reply.text


def test_a_whole_emoji_is_welcome(designer):
    body = rb'{"id": "robot", "folder": "Robot \ud83d\ude00", "kind": "design"}'
    reply = designer.page.post("/api/projects", content=body, headers=designer.token() | JSON)
    assert reply.status_code == 200 or "half" not in reply.text


def _bodies():
    for module in (account_routes, cache_routes, file_routes, host_routes):
        for route in module.router.routes:
            if isinstance(route, APIRoute) and route.body_field is not None:
                yield route, route.body_field.field_info.annotation


def _endless_lists(schema):
    """Every list in pydantic's own description of a model that does not stop at its first mistake."""
    if isinstance(schema, dict):
        kind = schema.get("type")
        endless = kind in ("list", "set", "frozenset") or "variadic_item_index" in schema
        if endless and not schema.get("fail_fast"):
            yield schema
        schema = [value for name, value in schema.items() if name != "metadata"]
    if isinstance(schema, list | tuple):
        for part in schema:
            yield from _endless_lists(part)


def test_every_body_is_read_carefully():
    """So that a route added later cannot forget it."""
    found = list(_bodies())
    assert len(found) >= 8
    for route, _ in found:
        assert isinstance(route, bodies.CarefulRoute), route.path
    for model in (Extraction, *(model for _, model in found)):
        assert list(_endless_lists(model.__pydantic_core_schema__)) == [], model


# --- Connections, with a real server ------------------------------------------------------------------


@pytest.fixture
def port(app):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        while not server.started:
            time.sleep(0.01)
        yield listener.getsockname()[1]
        server.should_exit = True
        thread.join(20)


ADDRESS = f"/api/files/{'0' * 64}"
WRONG = "Authorization: Bearer wrong"


def test_a_refused_sender_cannot_keep_the_connection_open(port, monkeypatch):
    monkeypatch.setattr(guard, "SECONDS_FOR_REST", 0.5)
    with socket.create_connection(("127.0.0.1", port), timeout=10) as visitor:
        visitor.sendall(
            f"PUT {ADDRESS} HTTP/1.1\r\nHost: x\r\n{WRONG}\r\nContent-Length: 1000000\r\n\r\n".encode()
        )
        reply = visitor.recv(10_000)  # at once, before any of the body
        assert b" 401 " in reply and b"connection: close" in reply.lower()
        start = time.monotonic()
        with pytest.raises(OSError):  # closed: sending fails
            while time.monotonic() - start < 8:
                visitor.sendall(b"x")
                time.sleep(0.05)


def test_an_honest_sender_still_gets_the_reply(port):
    """Closing at once would break the connection before the sender looks at the reply."""
    sender = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    sender.request("PUT", ADDRESS, body=b"x" * 30_000_000, headers=dict([WRONG.split(": ")]))
    reply = sender.getresponse()
    assert reply.status == 401 and b"not_signed_in" in reply.read()
    sender.close()


def test_an_ordinary_reply_keeps_the_connection(port):
    sender = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    for _ in range(2):
        sender.request("POST", "/api/projects", body=b"{}", headers=JSON)
        reply = sender.getresponse()
        reply.read()
        if reply.getheader("connection") == "close":
            pytest.fail("the body was complete")
    sender.close()
