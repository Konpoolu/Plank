"""The MCP endpoint, as an AI tool and as a stranger would use it.

Redaction is off here; test_mcp_redacted.py has it on.
"""

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from people import Person, browser
from test_context_tools import Design, faster_arm

from plank.server.api import accounts, mcp_routes
from plank.server.api.accounts import Role, TokenKind
from plank.server.context import ContextTools, mcp

ADDRESS = "/api/mcp"


class Tool:
    """An AI tool with one programmer's token."""

    def __init__(self, app, token):
        self.http, self.headers = browser(app), dict(token)
        del self.http.headers["origin"]  # only browsers send it
        self.number = 0

    def post(self, message, **headers):
        data = message if isinstance(message, bytes | str) else json.dumps(message)
        return self.http.post(ADDRESS, content=data, headers=self.headers | headers)

    def ask(self, method, **params):
        self.number += 1
        reply = self.post({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params})
        assert reply.status_code == 200 and reply.headers["content-type"] == "application/json"
        assert reply.json()["id"] == self.number
        return reply.json()

    def call(self, name, /, **arguments) -> str:
        result = self.ask("tools/call", name=name, arguments=arguments)["result"]
        assert result["isError"] is False, result
        return result["content"][0]["text"]

    def refused(self, name, /, **arguments) -> str:
        result = self.ask("tools/call", name=name, arguments=arguments)["result"]
        assert result["isError"] is True
        return result["content"][0]["text"]


@pytest.fixture
def settings(settings):
    return settings.model_copy(update={"redaction": False})


@pytest.fixture
def lab(settings, monkeypatch, convention):
    lab = Design(settings, monkeypatch, convention)
    lab.settings.ai_projects.append("demo")
    lab.publish("v0001")
    return lab


@pytest.fixture
def pat(lab):
    return Person(lab.app, "Pat", Role.PROGRAMMER)


@pytest.fixture
def ai(lab, pat):
    return Tool(lab.app, pat.token(TokenKind.AI))


# --- The protocol -------------------------------------------------------------------------------------


def test_connecting_as_claude_code_does(ai):
    """The messages that Claude Code 2.1.347 sent to a test server on 2026-12-16, in their order."""
    newest = {"jsonrpc": "2.0", "id": "server-discover-probe-1", "method": "server/discover", "params": {}}
    reply = ai.post(newest, **{"mcp-protocol-version": "2026-07-28", "mcp-method": "server/discover"})
    assert reply.status_code == 400 and reply.json()["error"]["code"] == mcp.BAD_REQUEST

    hello = ai.ask("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo={})["result"]
    assert hello["protocolVersion"] == "2025-11-25" and hello["capabilities"] == {"tools": {}}
    assert "not in cache" in hello["instructions"] and len(hello["instructions"]) < 4096
    ready = ai.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert (ready.status_code, ready.content) == (202, b"")
    assert ai.http.get(ADDRESS, headers=ai.headers).status_code == 405
    listed = ai.ask("tools/list")["result"]["tools"]
    assert [tool["name"] for tool in listed] == list(mcp.TOOLS)


@pytest.mark.parametrize(
    "asked, given", [("2025-06-18", "2025-06-18"), ("1999-01-01", "2025-11-25"), (5, "2025-11-25")]
)
def test_choosing_a_protocol_version(ai, asked, given):
    assert ai.ask("initialize", protocolVersion=asked)["result"]["protocolVersion"] == given


def test_every_tool_is_a_method_with_the_same_arguments():
    for tool in mcp.TOOLS.values():
        code = getattr(ContextTools, tool.name).__code__
        assert code.co_varnames[1 : code.co_argcount] == tuple(name for name, _, _ in tool.arguments)
        assert tool.definition()["annotations"]["readOnlyHint"] is (tool.name != "propose_edit")


@pytest.mark.parametrize(
    "message",
    [
        b"", b"{", b"\xff\xfe", b"null", b"5", b"[]", b"{}", b"[" * 15_000, b"NaN",
        [{"jsonrpc": "2.0", "id": 1, "method": "ping"}],  # several at once
        {"id": 1, "method": "ping"},
        {"jsonrpc": "1.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": None, "method": "ping"},
        {"jsonrpc": "2.0", "id": True, "method": "ping"},
        {"jsonrpc": "2.0", "id": {"a": 1}, "method": "ping"},
    ],
)  # fmt: skip
def test_messages_that_are_none(ai, message):
    reply = ai.post(message)
    assert reply.status_code == 400 and reply.json()["error"]["code"] == mcp.BAD_REQUEST


@pytest.mark.parametrize("method", ["tools/nothing", "", None, 5, ["ping"], "__class__"])
def test_methods_that_do_not_exist(ai, method):
    reply = ai.post({"jsonrpc": "2.0", "id": 1, "method": method})
    assert reply.status_code == 200 and reply.json()["error"]["code"] == mcp.NO_METHOD


@pytest.mark.parametrize("params", [[], "x", {"name": "_open"}, {"name": "__init__"}, {"name": ["x"]}, {}])
def test_only_the_listed_tools_can_be_called(ai, params):
    reply = ai.post({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})
    assert reply.json()["error"]["code"] == mcp.BAD_ARGUMENTS


# --- The tools ----------------------------------------------------------------------------------------


def test_each_tool_answers(lab, ai):
    lab.push(New="new")
    lab.publish("v0002", faster_arm)
    assert "- demo: newest readable version v0002" in ai.call("list_projects")
    assert "| ARM | 5 | 4.8:1" in ai.call("get_cad_index", project="demo", section="Motors")
    assert "MOTOR_ARM_PORT" in ai.call("get_part", project="demo", name="27ABC-300 Arm")
    assert "(CAD.md > Motors > Named motors, v0002)" in ai.call(
        "find_parameter", project="demo", query="arm ratio"
    )
    assert "missing-parameter" in ai.call("get_violations", project="demo")
    assert "was 6:1" in ai.call("diff_versions", project="demo")
    assert "= 1225 rpm" in ai.call("calculate", expression="5880 rpm / 4.8", units="rpm")
    assert "| ARM | 5 | 6:1" in ai.call("find_parameter", project="demo", query="arm ratio", version="v0001")


def test_a_value_that_plank_does_not_know(ai):
    assert "not in cache" in ai.call("find_parameter", project="demo", query="shooter gear ratio")
    assert "not in cache" in ai.refused("get_cad_index", project="demo", version="v0099")


@pytest.mark.parametrize(
    "arguments, problem",
    [
        ({}, "Missing: project, query."),
        ({"project": "demo", "query": ""}, "Missing: query."),
        ({"project": "demo", "query": "arm", "path": "x"}, "takes only these arguments"),
        ({"project": "demo", "query": 5}, "must be a text"),
        ({"project": "demo", "query": ["arm"]}, "must be a text"),
        ({"project": "demo", "query": "x" * 501}, "at most 500"),
        ({"project": "nothing", "query": "arm"}, "There is no project named nothing"),
    ],
)  # fmt: skip
def test_wrong_arguments_are_explained(ai, arguments, problem):
    assert problem in ai.refused("find_parameter", **arguments)


# --- Who may ask --------------------------------------------------------------------------------------

HELLO = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def test_strangers_get_nothing(lab, ai, pat):
    for headers in ({}, {"Authorization": "Bearer plank_1.wrong"}, {"Authorization": "Basic YTpi"}):
        stranger = Tool(lab.app, headers)
        for message in (HELLO, b"{", b"x" * 50_000):
            reply = stranger.post(message, origin="http://testserver")
            assert reply.status_code == 401 and reply.json()["code"] == "not_signed_in"
            assert "demo" not in reply.text and "find_parameter" not in reply.text


def test_only_an_ai_tools_token_works(lab, pat):
    """So that nobody gives an AI tool a token that could push or download CAD files."""
    for person in (pat, lab.dev, lab.admin):
        reply = Tool(lab.app, person.token()).post(HELLO)
        assert reply.status_code == 403 and "kind AI tool" in reply.json()["message"]
        assert person.page.post(ADDRESS, json=HELLO).status_code == 403
        assert Tool(lab.app, person.token(TokenKind.AI)).post(HELLO).status_code == 200
    with lab.db.write() as con:
        host = accounts.create_host(con, "Another PC", "test")
    assert Tool(lab.app, {"Authorization": f"Bearer {host}"}).post(HELLO).status_code == 403


def test_a_cancelled_token_stops_at_once(pat, ai):
    assert ai.post(HELLO).status_code == 200
    (cancel,) = re.findall(r"/tokens/\d+/cancel", pat.page.get("/tokens").text)
    assert pat.page.post(cancel).status_code == 303
    assert ai.post(HELLO).status_code == 401


def test_a_project_that_is_not_open_to_ai(lab, ai):
    """With redaction off. It holds for every address, or an AI tool could just take another one."""
    lab.settings.ai_projects.clear()
    assert "no project that this tool may read" in ai.call("list_projects")
    for tool, more in (("get_cad_index", {}), ("find_parameter", {"query": "arm"}), ("diff_versions", {})):
        assert "demo is not open to AI tools" in ai.refused(tool, project="demo", **more)
    for end in (
        "cache",
        "cache/current/CAD.md",
        "cache/v0001/extraction.json",
        "versions",
        "versions/v0001/manifest",
    ):
        reply = ai.http.get(f"/api/projects/demo/{end}", headers=ai.headers)
        assert reply.status_code == 403 and reply.json()["code"] == "not_open_to_ai", end
        assert "27ABC" not in reply.text


def test_ai_gets_nothing_by_default(settings):
    assert settings.ai_projects == []


def test_web_pages_may_not_ask(ai):
    for origin in ("http://evil.example", "null", "https://testserver"):
        assert ai.post(HELLO, origin=origin).status_code == 403
    assert ai.post(HELLO, origin="http://testserver").status_code == 200


# --- Limits and logs ----------------------------------------------------------------------------------


def test_a_large_message_is_refused(ai):
    reply = ai.post(b" " * (mcp_routes.LARGEST_MESSAGE + 1))
    assert reply.status_code == 413


def test_many_questions_at_once(ai):
    with ThreadPoolExecutor(12) as pool:
        asked = [pool.submit(ai.post, HELLO | {"id": n}) for n in range(40)]
        assert sorted(reply.result().json()["id"] for reply in asked) == list(range(40))


def test_questions_values_and_tokens_are_never_logged(ai, lab, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    ai.call("find_parameter", project="demo", query="arm secretword")
    ai.refused("calculate", expression="secretword")

    def broken(self, project, query):
        raise KeyError(f"{query} {6}:1")

    monkeypatch.setattr(ContextTools, "find_parameter", broken)
    assert "Do not guess" in ai.refused("find_parameter", project="demo", query="secretword")
    assert "find_parameter answered" in caplog.text and "find_parameter stopped with KeyError" in caplog.text
    assert "in broken" in caplog.text
    token = re.search(r"plank_(.+)", ai.headers["Authorization"])[1]
    for secret in ("secretword", "6:1", token):
        assert secret not in caplog.text


@pytest.mark.parametrize("where", ["id", "project"])
def test_half_an_emoji_is_no_message(ai, where):
    """It cannot be written in a reply, which ended in an unexpected problem."""
    call = {"name": "get_cad_index", "arguments": {"project": "\\ud83d" if where == "project" else "demo"}}
    message = {
        "jsonrpc": "2.0",
        "id": "\\ud83d" if where == "id" else 1,
        "method": "tools/call",
        "params": call,
    }
    body = json.dumps(message).replace("\\\\", "\\")
    reply = ai.http.post("/api/mcp", content=body, headers=ai.headers)
    assert reply.status_code == 400 and "not one JSON-RPC" in reply.text
