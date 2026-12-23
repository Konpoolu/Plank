"""The redacting gateway, with an invented Anthropic that records what it was sent. Never the real one."""

import io
import json

import pytest
from fastapi.testclient import TestClient
from people import Person
from test_context_tools import Design
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from plank.server.api import gateway_routes
from plank.server.api.accounts import Role, TokenKind
from plank.server.redaction.gateway import ANTHROPIC, request_headers
from plank.server.redaction.text import PLACEHOLDER

ADDRESS = "/api/gateway/v1/messages?beta=true"
SECRETS = ("27ABC-300-001 Arm Plate", "101.600", "101.6", "27ABC")
QUESTION = "Where is the camera in 27ABC-300-001 Arm Plate.ipt? MOUNT_CAMERA_X is 101.600 mm."


class Reply:
    def __init__(self, status, headers, body: bytes):
        self.status, self._headers, self._body = status, headers, io.BytesIO(body)
        self.closed = False

    def getheaders(self):
        return self._headers

    def read(self):
        return self._body.read()

    def readline(self):
        return self._body.readline()

    def close(self):
        self.closed = True


class Anthropic:
    """Records each request, and answers with whatever the test chose. `answer` gets the request body."""

    def __init__(self):
        self.sent = []
        self.answer = lambda body: _message(f"Fine: {_first_placeholder(body)}")

    def send(self, path, query, headers, body):
        self.sent.append({"path": path, "query": query, "headers": headers, "body": body})
        return self.answer(json.loads(body))


def _first_placeholder(body) -> str:
    found = PLACEHOLDER.search(json.dumps(body))
    return found[0] if found else "none"


def _message(text):
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
    }
    return Reply(
        200, [("content-type", "application/json"), ("request-id", "req_1")], json.dumps(message).encode()
    )


def _stream(pieces):
    events = [
        ("message_start", {"type": "message_start", "message": {"id": "msg_1", "content": []}}),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        ),
        ("ping", {"type": "ping"}),
        *[
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}},
            )
            for p in pieces
        ],
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    text = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
    return Reply(200, [("content-type", "text/event-stream")], text.encode())


@pytest.fixture
def lab(settings, monkeypatch, convention):
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")
    lab.anthropic = lab.app.state.anthropic = Anthropic()
    return lab


@pytest.fixture
def pat(lab):
    return Person(lab.app, "Pat", Role.PROGRAMMER)


def _token(person, kind=TokenKind.AI) -> str:
    return person.token(kind)["Authorization"].removeprefix("Bearer ")


@pytest.fixture
def claude(lab, pat):
    """Claude Code set up as in decision 61: the person's own sign-in, and Plank's token in its own header."""
    headers = {
        "authorization": "Bearer sk-ant-oat-own-sign-in",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "oauth-2025-04-20,context-management-2025-06-27",
        "x-plank-token": _token(pat),
        "user-agent": "claude-cli/2.1.347",
    }
    return TestClient(lab.app, headers=headers, raise_server_exceptions=False)


def _ask(client, text=QUESTION, **extra):
    body = {
        "model": "claude-opus-5-5",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": text}],
        **extra,
    }
    return client.post(ADDRESS, content=json.dumps(body))


# --- Redaction on --------------------------------------------------------------------------------------


def test_no_cad_value_reaches_anthropic_and_the_reply_is_restored(lab, claude):
    reply = _ask(claude)
    assert reply.status_code == 200, reply.text
    sent = lab.anthropic.sent[0]["body"].decode()
    for secret in SECRETS:
        assert secret not in sent
    assert "MOUNT_CAMERA_X" in sent and "PLANK_S_" in sent
    assert "27ABC" in reply.json()["content"][0]["text"]  # the placeholder it saw came back as the name
    assert reply.headers["request-id"] == "req_1"


def test_a_streamed_reply_is_restored_when_a_placeholder_is_cut(lab, claude):
    lab.anthropic.answer = lambda body: _stream(_cut_in_three(f"X = {_numbers(body)[0]}"))
    with claude.stream("POST", ADDRESS, content=json.dumps(_body(QUESTION))) as reply:
        assert reply.status_code == 200 and reply.headers["content-type"].startswith("text/event-stream")
        text = "".join(reply.iter_text())
    deltas = [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]
    written = "".join(d["delta"]["text"] for d in deltas if d["type"] == "content_block_delta")
    assert written == "X = 101.600"
    assert [d["type"] for d in deltas][-1] == "message_stop" and any(d["type"] == "ping" for d in deltas)


def _body(text):
    return {
        "model": "claude-opus-5-5",
        "max_tokens": 100,
        "stream": True,
        "messages": [{"role": "user", "content": text}],
    }


def _numbers(body):
    return [m[0] for m in PLACEHOLDER.finditer(json.dumps(body)) if m[1] == "N"]


def _cut_in_three(text):
    return [text[:6], text[6:12], text[12:]]


def test_headers_are_passed_on_except_plank_s_own(lab, claude):
    _ask(claude, cookie="x")
    headers = lab.anthropic.sent[0]["headers"]
    assert headers["authorization"] == "Bearer sk-ant-oat-own-sign-in"
    assert headers["anthropic-beta"] == "oauth-2025-04-20,context-management-2025-06-27"
    assert headers["anthropic-version"] == "2023-06-01" and headers["user-agent"] == "claude-cli/2.1.347"
    assert "x-plank-token" not in headers and "host" not in headers
    assert lab.anthropic.sent[0]["path"] == "/v1/messages" and lab.anthropic.sent[0]["query"] == "beta=true"


def test_proxy_and_plank_headers_are_never_passed_on():
    sent = [
        ("X-Plank-Token", "plank_x"),
        ("Cookie", "c"),
        ("X-Forwarded-For", "1.2.3.4"),
        ("Tailscale-User-Login", "a"),
    ]
    assert request_headers([*sent, ("Anthropic-Beta", "b")]) == {
        "anthropic-beta": "b",
        "accept-encoding": "identity",
    }


def test_counting_tokens_is_redacted_too(lab, claude):
    lab.anthropic.answer = lambda body: Reply(
        200, [("content-type", "application/json")], b'{"input_tokens": 12}'
    )
    reply = claude.post("/api/gateway/v1/messages/count_tokens", content=json.dumps(_body(QUESTION)))
    assert reply.json() == {"input_tokens": 12}
    assert "101.6" not in lab.anthropic.sent[0]["body"].decode()
    assert lab.anthropic.sent[0]["path"] == "/v1/messages/count_tokens"


def test_anthropic_s_errors_come_back_as_they_were(lab, claude):
    error = b'{"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'
    lab.anthropic.answer = lambda body: Reply(
        529, [("content-type", "application/json"), ("x-should-retry", "true")], error
    )
    reply = _ask(claude)
    assert reply.status_code == 529 and reply.content == error and reply.headers["x-should-retry"] == "true"


def test_an_unknown_block_is_refused_and_nothing_is_sent(lab, claude):
    reply = _ask(claude, text=[{"type": "video", "source": {"type": "base64", "data": "AAAA"}}])
    assert reply.status_code == 403 and "cannot be checked" in reply.json()["error"]["message"]
    assert lab.anthropic.sent == []


def test_a_picture_is_left_out_and_the_rest_is_sent(lab, claude):
    image = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJDRA=="}}]
    assert _ask(claude, text=image).status_code == 200
    sent = lab.anthropic.sent[0]["body"]
    assert b"QUJDRA" not in sent and b"left out a picture" in sent


def test_half_an_emoji_goes_through_and_can_be_repeated_in_a_refusal(lab, claude):
    """Claude Code can cut a file's text in the middle of one. The reply about it ended in a crash."""
    body = json.dumps(_body("cut \ud83d here"))
    assert claude.post(ADDRESS, content=body).status_code == 200
    assert b"cut \\ud83d here" in lab.anthropic.sent[0]["body"]
    reply = _ask(claude, text=[{"type": "\ud83d"}])
    assert reply.status_code == 403 and "cannot be checked" in reply.json()["error"]["message"]


def test_a_broken_list_of_secrets_blocks_and_nothing_is_sent(lab, claude):
    lab.cache.published["demo", "v0001"]["extraction.json"] = "{not json"
    lab.app.state.redaction_book._read.clear()
    reply = _ask(claude)
    assert reply.status_code == 503 and reply.json()["error"]["type"] == "api_error"
    assert reply.headers["x-should-retry"] == "false"
    assert lab.anthropic.sent == []


def test_a_document_not_checked_yet_blocks(lab, claude):
    files = lab.files | {"Notes.txt": b"The secret sponsor is Contoso."}
    for data in files.values():
        lab.design.upload(data)
    pinned = [{"project": "parts", "version": "v0001"}]
    assert lab.design.release(files, lab.design.latest(), libraries=pinned).status_code == 200
    reply = _ask(claude)
    assert reply.status_code == 503 and "document(s)" in reply.json()["error"]["message"]
    assert lab.anthropic.sent == []


def test_a_new_version_s_values_are_added(lab, claude):
    lab.push(Extra="x")
    lab.publish(
        "v0002",
        change=lambda robot: robot["documents"][0]["parameters"].append(
            {
                "name": "MOUNT_LIDAR_X",
                "expression": "123.45 mm",
                "unit": "mm",
                "kind": "length",
                "value": 123.45,
            }
        ),
    )
    _ask(claude, text="the lidar is at 123.45 mm")
    assert "123.45" not in lab.anthropic.sent[0]["body"].decode()


def _with_lidar(robot):
    robot["documents"][0]["parameters"].append(
        {"name": "MOUNT_LIDAR_X", "expression": "123.45 mm", "unit": "mm", "kind": "length", "value": 123.45}
    )


def test_values_are_hidden_when_inventor_reads_a_version_after_somebody_asked(lab, claude):
    """Every push has these minutes. The version was remembered as empty until the server started again."""
    lab.push(Extra="x")
    _ask(claude, text="hello")
    lab.publish("v0002", change=_with_lidar)
    _ask(claude, text="the lidar is at 123.45 mm")
    assert "123.45" not in lab.anthropic.sent[-1]["body"].decode()


def test_values_are_hidden_when_a_version_is_read_again(lab, claude):
    _ask(claude, text="hello")
    lab.publish("v0001", change=_with_lidar)
    _ask(claude, text="the lidar is at 123.45 mm")
    assert "123.45" not in lab.anthropic.sent[-1]["body"].decode()


def test_placeholders_stay_the_same_after_a_restart(lab, claude, settings):
    _ask(claude)
    first = lab.anthropic.sent[0]["body"]
    lab.app.state.redaction_book._table = None
    lab.app.state.redaction_book._read.clear()
    _ask(claude)
    assert lab.anthropic.sent[1]["body"] == first
    assert (settings.data_folder / "redaction.key").stat().st_size == 32


def test_redaction_off_passes_the_request_unchanged(lab, claude):
    lab.app.state.settings = lab.settings.model_copy(update={"redaction": False})
    _ask(claude)
    assert "101.600" in lab.anthropic.sent[0]["body"].decode()


def test_unreachable_anthropic_is_said_plainly(lab, claude):
    def fail(*_):
        raise OSError("down")

    lab.anthropic.send = fail
    reply = _ask(claude)
    assert reply.status_code == 502 and "could not be reached" in reply.json()["error"]["message"]
    assert reply.headers["x-should-retry"] == "true"  # a short fault: Claude Code asks again by itself


# --- Who may use it -----------------------------------------------------------------------------------


def test_strangers_and_wrong_tokens_reach_nothing(lab, pat):
    stranger = TestClient(lab.app, raise_server_exceptions=False)
    assert _ask(stranger).status_code == 403  # a POST without a token or Plank's own page
    signed = TestClient(
        lab.app, headers={"authorization": "Bearer sk-ant-oat-x"}, raise_server_exceptions=False
    )
    assert _ask(signed).status_code == 401  # an Anthropic sign-in alone is not a Plank token
    files = TestClient(
        lab.app, headers={"x-plank-token": _token(pat, TokenKind.FILES)}, raise_server_exceptions=False
    )
    assert _ask(files).status_code == 403
    wrong = TestClient(lab.app, headers={"x-plank-token": "plank_1_nonsense"}, raise_server_exceptions=False)
    assert _ask(wrong).status_code == 401
    assert lab.anthropic.sent == []


def test_plank_s_token_in_authorization_is_refused_and_never_passed_on(lab, pat):
    tool = TestClient(lab.app, headers=pat.token(TokenKind.AI), raise_server_exceptions=False)
    reply = _ask(tool)
    assert reply.status_code == 401 and "x-plank-token" in reply.json()["error"]["message"]
    assert lab.anthropic.sent == []


def test_a_signed_in_browser_cannot_use_it(lab, pat):
    reply = pat.page.post(ADDRESS, content=json.dumps(_body(QUESTION)))
    assert reply.status_code == 403
    assert lab.anthropic.sent == []


def test_a_web_page_cannot_use_it(lab, claude):
    assert _ask(claude).status_code == 200
    reply = claude.post(
        ADDRESS, content=json.dumps(_body(QUESTION)), headers={"origin": "https://evil.example"}
    )
    assert reply.status_code == 403


def test_only_two_addresses_exist(lab, claude):
    for path in ("/api/gateway/v1/models", "/api/gateway/v1/complete", "/api/gateway/https://example.com/x"):
        assert claude.post(path, content="{}").status_code in (403, 404, 405)
    assert all(sent["path"].startswith("/v1/messages") for sent in lab.anthropic.sent)
    assert ANTHROPIC == "api.anthropic.com"


def test_a_stranger_on_the_internet_gets_nothing(lab):
    wrapped = ProxyHeadersMiddleware(lab.app, "127.0.0.1")
    sent = {"host": "plank.example.ts.net", "x-forwarded-proto": "https", "x-forwarded-for": "203.0.113.5"}
    stranger = TestClient(
        wrapped, headers=sent, client=("127.0.0.1", 50000), base_url="https://plank.example.ts.net"
    )
    assert _ask(stranger).status_code in (401, 403)
    big = stranger.post(ADDRESS, content=b"x" * 200_000)
    assert big.status_code in (401, 403, 413)
    assert lab.anthropic.sent == []


def test_too_many_at_once_for_one_person(lab, claude, monkeypatch):
    monkeypatch.setattr(gateway_routes, "FOR_ONE_PERSON", 0)
    reply = _ask(claude)
    assert reply.status_code == 429 and lab.anthropic.sent == []
    assert (
        reply.headers["x-should-retry"] == "true" and int(reply.headers["retry-after"]) > 0
    )  # it only waits


def test_places_are_given_back(lab, claude):
    lab.anthropic.answer = lambda body: _stream(["a", "b"])
    for _ in range(gateway_routes.AT_ONCE + 2):
        with claude.stream("POST", ADDRESS, content=json.dumps(_body("hi"))) as reply:
            "".join(reply.iter_text())
        assert _ask(claude).status_code == 200
    assert gateway_routes._places._all == 0


def test_a_too_large_request_is_refused(lab, claude, monkeypatch):
    monkeypatch.setattr(gateway_routes, "LARGEST_REQUEST", 100)
    assert _ask(claude).status_code == 413
    assert lab.anthropic.sent == []
