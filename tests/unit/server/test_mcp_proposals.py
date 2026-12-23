"""propose_edit over MCP (decision 70), on the invented robot 27ABC. With redaction on, the AI tool sends
placeholders: the server puts the values back, and no value goes back in the reply."""

import json

import pytest
from people import Person
from test_mcp import Tool
from test_proposals import PLATE, EditLab

from plank.server.api.accounts import Role, TokenKind
from plank.server.redaction.text import PLACEHOLDER

SECRETS = ("27ABC", "Arm Plate")  # parameter names are not hidden


@pytest.fixture
def lab(settings, monkeypatch):
    assert settings.redaction
    return EditLab(settings, monkeypatch)


def tool(lab, role=Role.PROGRAMMER, name="Sam"):
    return Tool(lab.app, Person(lab.app, name, role).token(TokenKind.AI))


def rows(lab):
    with lab.db.read() as con:
        return con.execute("SELECT operations, by_ai, state FROM proposals").fetchall()


def hidden(lab, text: str) -> str:
    return lab.app.state.redaction_book.table().redact(text)


def test_an_ai_tool_proposes_with_placeholders_and_gets_no_value_back(lab):
    file, name = hidden(lab, PLATE), "MOUNT_CAMERA_X"
    assert PLACEHOLDER.search(file)  # what the AI saw in get_part
    reply = tool(lab).call(
        "propose_edit", project="demo", file=file, name=name, value="5", unit="in", reason="camera moved"
    )
    assert "Proposal 1" in reply and "Nothing in the CAD has changed" in reply
    assert not any(secret in reply for secret in SECRETS)
    ((operations, by_ai, state),) = rows(lab)
    (operation,) = json.loads(operations)
    assert (operation["file"], operation["name"], operation["value"]) == (PLATE, "MOUNT_CAMERA_X", "5")
    assert by_ai and state == "proposed"


def test_a_property_needs_no_unit(lab):
    tool(lab).call(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name="Description", value="Plate", reason="r"
    )
    assert json.loads(rows(lab)[0][0])[0]["op"] == "set_property"


def test_a_placeholder_plank_never_gave_is_refused(lab):
    said = tool(lab).refused(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name="Description",
        value="PLANK_S_ZZZZZZZZZZ", reason="r",
    )  # fmt: skip
    assert "not one that Plank gave out" in said and not rows(lab)


def test_the_servers_checks_apply_and_their_answer_is_redacted(lab):
    ai = tool(lab)
    no_unit = ai.refused(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name="X", value="5", reason="r"
    )
    assert "cannot be proposed" in no_unit
    wrong = ai.refused(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name=hidden(lab, "MOUNT_CAMERA_X"),
        value="5", unit="kg", reason="r",
    )  # fmt: skip
    assert not [secret for secret in SECRETS if secret in wrong], wrong
    assert not rows(lab)


def test_an_admins_ai_token_may_not_propose(lab):
    said = tool(lab, Role.ADMIN, "Ari").refused(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name="Description", value="Plate", reason="r"
    )
    assert "may not propose" in said and not rows(lab)


def test_no_ai_tool_can_approve_or_accept(lab):
    ai = tool(lab)
    ai.call(
        "propose_edit", project="demo", file=hidden(lab, PLATE), name="Description", value="P", reason="r"
    )
    for action in ("approve", "accept", "reject"):
        reply = ai.http.post(f"/designs/demo/proposals/1/{action}", headers=ai.headers)
        assert reply.status_code in (401, 403)
    assert rows(lab)[0][2] == "proposed"


def test_a_file_named_with_the_design_s_folder_in_front_is_found(lab):
    # As get_part names it. Found in the first live try: the AI tool sent the path it had been given
    folder = lab.manifest("v0001")["folder"]
    reply = tool(lab).call(
        "propose_edit", project="demo", file=hidden(lab, f"{folder}/{PLATE}"), name="Description",
        value="Plate", reason="r",
    )  # fmt: skip
    assert "Proposal 1" in reply
    ((operations, _, _),) = rows(lab)
    assert json.loads(operations)[0]["file"] == PLATE  # the Windows host opens it inside the folder
