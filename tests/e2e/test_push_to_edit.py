"""Milestone 6: an AI tool proposes an edit, a designer approves it, the Windows host applies it to its own
copy, and the designer accepts it as the next version. The pushed files keep their bytes. Everything is real
except Inventor, whose pretend edit adds a line to the file, and the AI itself."""

import hashlib
import time

import httpx
import pytest
from plank_lab import Lab
from test_push_to_answer import AiTool, ai  # noqa: F401  the fixtures
from test_push_to_cad_md import (  # noqa: F401  the fixtures
    PROJECT,
    ROBOT,
    dana,
    documents,
    host,
    push,
)

from plank.server.api import accounts
from plank.server.api.accounts import Role

PLATE = "27ABC-300/27ABC-300-001 Arm Plate.ipt"
EDITED = b"\nedited by the fake Inventor"  # what the pretend Inventor adds (inventor/fake.py)
PASSWORD = "correct horse battery"


class Designer:
    """Dee, signed in on the portal with a password, as approving and accepting need."""

    def __init__(self, lab: Lab):
        with lab.db.write() as con:
            person = accounts.create_person(con, "Dee", {Role.DESIGNER}, "test")
            link = accounts.make_link(con, person, 24, "test")
        accounts.choose_password(lab.db, link, PASSWORD)
        self.http = httpx.Client(
            base_url=lab.address, headers={"origin": lab.address}, timeout=60, trust_env=False
        )
        signed_in = self.http.post("/sign-in", data={"name": "Dee", "password": PASSWORD})
        assert signed_in.status_code == 303, signed_in.text

    def decide(self, number: int, action: str) -> None:
        reply = self.http.post(f"/designs/{PROJECT}/proposals/{number}/{action}")
        assert reply.status_code == 303, reply.text


@pytest.fixture
def dee(lab):
    dee = Designer(lab)
    yield dee
    dee.http.close()


def state(lab: Lab, number: int) -> str:
    with lab.db.read() as con:
        return con.execute("SELECT state FROM proposals WHERE id = ?", (number,)).fetchone()[0]


def released(lab: Lab) -> int:
    with lab.db.read() as con:
        return con.execute("SELECT count(*) FROM versions WHERE project = ?", (PROJECT,)).fetchone()[0]


def wait(happened, seconds: float = 120) -> None:
    end = time.monotonic() + seconds
    while not happened():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.05)


def test_a_proposed_edit_becomes_the_next_version_and_the_pushed_files_stay(lab, host, dana, ai, dee):  # noqa: F811
    host.start()
    push(dana, "first")
    wait(lambda: state_of_cache(lab) == "v0001")
    pushed = dana.files(ROBOT)
    plate = pushed[PLATE]

    reply = ai.ask(
        "propose_edit", file=PLATE, name="MOUNT_CAMERA_X", value="5", unit="in", reason="camera moved"
    )
    assert "Proposal 1" in reply and "Arm Plate" not in reply  # redaction is on, as on the real server
    assert released(lab) == 1

    dee.decide(1, "approve")
    host.wait(lambda: state(lab, 1) == "ready")
    assert released(lab) == 1  # nobody can see it before it is accepted (rule 7)
    dee.decide(1, "accept")
    assert state(lab, 1) == "accepted" and released(lab) == 2

    dana.ok("pull", PROJECT)
    now = dana.files(ROBOT)
    assert now[PLATE] == plate + EDITED
    assert {path: data for path, data in now.items() if path != PLATE} == {
        path: data for path, data in pushed.items() if path != PLATE
    }
    # The pushed plate is still in the store, unchanged (rule 6)
    sha = hashlib.sha256(plate).hexdigest()
    assert (lab.settings.file_folder / sha[:2] / sha).read_bytes() == plate


def state_of_cache(lab: Lab) -> str | None:
    with lab.db.read() as con:
        row = con.execute(
            "SELECT number FROM jobs WHERE project = ? AND state = 'done' AND proposal IS NULL", (PROJECT,)
        ).fetchone()
    return f"v{row[0]:04}" if row else None
