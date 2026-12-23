"""The MCP endpoint with redaction on (decision 67): AI tools get placeholders, never the invented robot's
values."""

import re

import pytest
from people import Person
from test_context_tools import Design
from test_mcp import Tool

from plank.server.api.accounts import Role, TokenKind
from plank.server.context import ContextTools
from plank.server.redaction.text import PLACEHOLDER

# Values of the invented robot that the tools show without redaction (test_mcp.py)
SECRETS = ("27ABC", "Arm Plate", "MOTOR_ARM_PORT", "4.8:1", "5880")


@pytest.fixture
def lab(settings, monkeypatch, convention):
    assert settings.redaction and settings.ai_projects == []  # the defaults: no admin opened anything
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")
    return lab


@pytest.fixture
def ai(lab):
    return Tool(lab.app, Person(lab.app, "Pat", Role.PROGRAMMER).token(TokenKind.AI))


def _placeholders(text):
    return [match[0] for match in PLACEHOLDER.finditer(text)]


def test_every_tool_answers_with_placeholders_only(ai):
    answers = [
        ai.call("list_projects"),
        ai.call("get_cad_index", project="demo"),
        ai.call("get_cad_index", project="demo", section="Motors"),
        ai.call("find_parameter", project="demo", query="arm ratio"),
        ai.call("get_violations", project="demo"),
    ]
    for text in answers:
        for secret in SECRETS:
            assert secret not in text
    assert all(_placeholders(text) for text in answers[1:4])
    assert "demo" in answers[0]  # the project's id is not a secret: it is the address


def test_placeholders_work_as_arguments(ai):
    index = ai.call("get_cad_index", project="demo")
    part = next(p for p in _placeholders(index) if p.startswith("PLANK_S_"))
    assert "not in cache" not in ai.call("get_part", project="demo", name=part).lower()


def test_a_result_worked_out_from_a_secret_stays_hidden(ai, lab):
    found = ai.call("find_parameter", project="demo", query="arm ratio")
    ratio = re.search(r"(PLANK_N_[A-Z2-7]{10}):1", found)[1]  # 6:1 in v0001
    answer = ai.call("calculate", expression=f"5880 rpm / {ratio}", units="rpm")
    result = answer.split(" = ", 1)[1].split()[0]
    assert PLACEHOLDER.fullmatch(result), answer
    assert "980" not in answer
    table = lab.app.state.redaction_book.table()
    assert table.restore(result) == "980"
    assert table.restore(answer.splitlines()[0]) == "5880 rpm / 6 = 980 rpm"


def test_a_calculation_of_plain_numbers_is_not_hidden(ai):
    assert ai.call("calculate", expression="2 * 3").startswith("2 * 3 = 6\n")


def test_the_explanation_is_in_the_instructions(ai):
    hello = ai.ask("initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo={})["result"]
    assert "PLANK_N_" in hello["instructions"] and len(hello["instructions"]) < 4096


def test_redaction_that_cannot_be_trusted_answers_nothing(ai, lab):
    lab.cache.published["demo", "v0001"]["extraction.json"] = "{broken"
    lab.app.state.redaction_book._read.clear()
    text = ai.refused("get_cad_index", project="demo")
    assert "Redaction is not ready" in text and not re.search("Arm|27ABC", text)


@pytest.mark.parametrize(
    "end",
    ["cache", "cache/current/CAD.md", "cache/v0001/extraction.json", "versions", "versions/v0001/manifest"],
)
def test_other_addresses_are_closed_to_ai_tools(ai, lab, end):
    """They show values and file names unredacted (K19), even for a project an admin opened."""
    lab.settings.ai_projects.append("demo")
    reply = ai.http.get(f"/api/projects/demo/{end}", headers=ai.headers)
    assert reply.status_code == 403 and reply.json()["code"] == "redacted_only"


def test_people_still_see_everything(lab):
    pat = Person(lab.app, "Pat", Role.PROGRAMMER)
    assert "27ABC" in pat.page.get("/api/projects/demo/cache/current/CAD.md").text


def test_tool_definitions_hold_no_name_from_the_cad(ai, lab):
    """The gateway sends tool definitions unchanged, so Plank's own must hold no CAD names (leak test)."""
    definitions = str(ai.ask("tools/list")["result"]).lower()
    table = lab.app.state.redaction_book.table()
    names = [value for placeholder, value in table.value_of.items() if placeholder.startswith("PLANK_S_")]
    assert names and not [name for name in names if name.lower() in definitions]


def test_the_pusher_s_name_stays_here(ai):
    index = ai.call("get_cad_index", project="demo")
    assert "pushed_by: (hidden)" in index and "Dev" not in index


def test_a_version_that_is_published_while_a_tool_reads_is_hidden_too(ai, lab, monkeypatch):
    """The list of secrets was made before the tool ran, so the new version's values were not in it."""
    lab.push(New="x")
    real = ContextTools.get_cad_index

    def slow(self, *arguments, **named):
        lab.publish("v0002", lambda robot: robot["documents"][0]["mass"].update(mass_kg=77.123))
        return real(self, *arguments, **named)

    monkeypatch.setattr(ContextTools, "get_cad_index", slow)
    assert "77.123" not in ai.call("get_cad_index", project="demo")
