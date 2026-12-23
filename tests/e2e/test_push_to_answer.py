"""The core loop of docs/PLAN.md: a designer changes a ratio and pushes, and a programmer's AI tool gets the
new value with its section and version. Everything is real except Inventor and the AI itself."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from plank_lab import Lab
from test_push_to_cad_md import (  # noqa: F401  the fixtures
    PROJECT,
    ROBOT,
    dana,
    documents,
    host,
    push,
)

from plank.server.api.accounts import Role, TokenKind

LIFT = "27ABC-400/27ABC-400 Lift.iam"


class AiTool:
    """Sends the same messages as Claude Code."""

    def __init__(self, lab: Lab):
        token = lab.token("Pia", Role.PROGRAMMER, kind=TokenKind.AI)
        self.http = httpx.Client(
            base_url=lab.address, headers={"Authorization": f"Bearer {token}"}, timeout=60, trust_env=False
        )

    def ask(self, tool: str, **arguments) -> str:
        parameters = {"name": tool, "arguments": {"project": PROJECT, **arguments}}
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": parameters}
        headers = {"mcp-protocol-version": "2025-11-25"}
        reply = self.http.post("/api/mcp", json=message, headers=headers).raise_for_status()
        return reply.json()["result"]["content"][0]["text"]


@pytest.fixture
def ai(lab):
    ai = AiTool(lab)
    yield ai
    ai.http.close()


def _ratio(lab, answer: str, version: str, real: str) -> str:
    """The placeholder for the ratio of the lift. Redaction is on, as on the real server, so the AI tool must
    not see the ratio itself, which the cache does have."""
    assert f"| {real}:1 | parameter." in (lab.settings.cache_folder / PROJECT / version / "CAD.md").read_text(
        "utf-8"
    )
    assert f"{real}:1" not in answer
    return re.search(r"\| (PLANK_N_[A-Z2-7]{10}):1 \| parameter\.", answer)[1]


def test_a_new_ratio_reaches_the_programmers_ai_tool(lab, host, dana, ai, documents):  # noqa: F811
    push(dana, "first")
    assert "There is no CAD.md yet. Version v0001 is queued" in ai.ask("find_parameter", query="lift ratio")
    host.start()
    host.wait(lambda: "v0001)" in ai.ask("find_parameter", query="lift ratio"))
    old = _ratio(lab, ai.ask("find_parameter", query="lift gear ratio"), "v0001", "12")

    # The designer types 9 instead of 12. What the pretend Inventor reads changes with the file
    host.kill()
    lift = next(d for d in documents["documents"] if d["path"].endswith(LIFT))
    ratio = next(p for p in lift["parameters"] if p["name"] == "MOTOR_LIFT_RATIO")
    ratio |= {"value": 9, "expression": "9 ul"}
    changed = b"a lift with another ratio"
    lift["sha256"] = hashlib.sha256(changed).hexdigest()
    host.reading.write_text(json.dumps(documents), encoding="utf-8")
    dana.write({LIFT: changed}, ROBOT)
    push(dana, "faster lift")
    waiting = ai.ask("find_parameter", query="lift gear ratio")
    assert "WARNING, say this in your answer: This describes v0001, not the newest version v0002" in waiting

    host.start()
    host.wait(lambda: "v0002)" in ai.ask("find_parameter", query="lift ratio"))
    answer = ai.ask("find_parameter", query="lift gear ratio")
    assert "From (CAD.md > Motors > Named motors, v0002):" in answer and "WARNING" not in answer
    new = _ratio(lab, answer, "v0002", "9")
    assert new != old and old not in answer
    assert f"LIFT, Gear ratio: was {old}:1, now {new}:1" in ai.ask("diff_versions")
    assert "not in cache" in ai.ask("find_parameter", query="shooter gear ratio")


def test_forty_questions_at_once(lab, ai):
    """Two are worked on at a time. The others wait, and the server still answers everyone else."""
    with ThreadPoolExecutor(20) as pool:
        answers = [pool.submit(ai.ask, "find_parameter", query=f"part {number}") for number in range(40)]
        assert ai.http.get("/sign-in").status_code == 200
        assert all("There is no project named demo" in answer.result(timeout=60) for answer in answers)
