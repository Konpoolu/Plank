"""Milestone 3: a designer's push becomes a correct CAD.md, and nobody has to do anything for it.

The server, the file manager and the worker are the real ones. Only Inventor is pretended: the worker gets
`--fake-reader` with the invented robot of tests/fixtures/extraction. In that robot every file's content is
its own path, so files written that way have exactly the hashes that the pretend reading names.
"""

import hashlib
import json
import re
import subprocess
import sys

import httpx
import pytest
from plank_lab import REPOSITORY, Lab, Pc, WindowsHost

from plank.server.api import accounts
from plank.server.api.accounts import Role, TokenKind

PROJECT = "demo"  # the same name as in the expected files
ROBOT, LIBRARY = "27ABC Robot", "FRC Parts Library"
ARM = "27ABC-300/27ABC-300 Arm.iam"
OLD_PLATE = "27ABC-300/27ABC-300-001 Arm Plate V1.ipt"  # in the folder, but the top assembly does not use it
READING_STEP = "reading the design in Inventor"


class Programmer:
    """Someone with the role programmer, who reads the CAD cache over HTTP."""

    def __init__(self, lab: Lab):
        self.http = httpx.Client(
            base_url=f"{lab.address}/api/projects/{PROJECT}",
            headers={"Authorization": f"Bearer {lab.token('Pia', Role.PROGRAMMER)}"},
            timeout=60,
            trust_env=False,
        )

    def status(self) -> dict:
        return self.http.get("/cache").raise_for_status().json()

    def read(self, path: str = "CAD.md", version: str = "current") -> str:
        reply = self.http.get(f"/cache/{version}/{path}")
        assert reply.status_code == 200, reply.text
        return reply.content.decode("utf-8")

    def sees(self, version: str) -> bool:
        return self.status()["current"] == version

    def waits_in_inventor(self) -> bool:
        return self.status()["step"] == READING_STEP


@pytest.fixture
def documents(fixtures):
    """The pretend reading as plain JSON."""
    return json.loads((fixtures / "robot.json").read_text(encoding="utf-8"))


@pytest.fixture
def host(lab, fixtures):
    host = WindowsHost(lab, (fixtures / "robot.json").read_text(encoding="utf-8"))
    yield host
    host.kill()


@pytest.fixture
def dana(lab, documents):
    """A designer with the whole robot in her workspace and its parts library pushed. Not the robot itself."""
    dana = Pc(lab, "Dana")
    paths = [document["path"] for document in documents["documents"]] + [f"{ROBOT}/{OLD_PLATE}"]
    for folder in (ROBOT, LIBRARY):
        inside = [path for path in paths if path.startswith(f"{folder}/")]
        dana.write({path.removeprefix(f"{folder}/"): path.encode() for path in inside}, folder)
    dana.ok("create", "frc-parts-library", LIBRARY, "--library")
    dana.ok("push", "frc-parts-library", "-m", "parts")
    dana.ok("create", PROJECT, ROBOT)
    dana.ok("libraries", PROJECT, "--add", "frc-parts-library")
    return dana


@pytest.fixture
def pia(lab):
    pia = Programmer(lab)
    yield pia
    pia.http.close()


def push(dana: Pc, message: str) -> None:
    dana.ok("push", PROJECT, "-m", message)


def push_again(dana: Pc) -> None:
    """A new version of the same robot: only an old plate changed, which Inventor does not open."""
    dana.write({OLD_PLATE: b"an even older plate"}, ROBOT)
    push(dana, "tidied up")


def job(lab: Lab, number: int) -> dict:
    with lab.db.read() as con:
        query = "SELECT * FROM jobs WHERE project = ? AND number = ?"
        return dict(con.execute(query, (PROJECT, number)).fetchone())


def let_the_lease_end(lab: Lab) -> None:
    """As if two minutes went by. Everything that follows from it is left to the server."""
    with lab.db.write() as con:
        ended = "UPDATE jobs SET lease_ends_at = '2000-01-01T00:00:00Z' WHERE state = 'running'"
        changed = con.execute(ended)
        assert changed.rowcount == 1


def files_of(lab: Lab, version: str) -> dict[str, bytes]:
    folder = lab.settings.cache_folder / PROJECT / version
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def without_version(files: dict[str, bytes], version: str) -> dict[str, str]:
    """The same files with the two things that may differ between versions taken out."""
    manifest = json.loads(files["extraction.json"])["manifest_sha256"]
    named = re.compile(rf"(version\W+){version}\b")
    texts = {path: data.decode("utf-8").replace(manifest, "HASH") for path, data in files.items()}
    return {path: named.sub(r"\1VERSION", text) for path, text in texts.items()}


# --- 1. A push becomes CAD.md ---


def test_a_push_becomes_cad_md_by_itself(lab, host, dana, pia, fixtures):
    host.start()
    push(dana, "first")
    host.wait(lambda: pia.sees("v0001"))

    text = pia.read()
    with lab.db.read() as con:
        query = "SELECT manifest_sha256 FROM versions WHERE project = ? AND number = 1"
        manifest = con.execute(query, (PROJECT,)).fetchone()[0]
    assert text.startswith('---\nproject: demo\nversion: v0001\npushed_by: "Dana"\n')
    assert f"manifest_sha256: {manifest}\n" in text
    assert "libraries: frc-parts-library v0001\n" in text
    assert "| Calculated by Inventor | 6.500 kg | **Calculated by Inventor, not a measured weight.**" in text
    assert "| Measured by the team | 7.257 kg |" in text
    assert re.search(
        r"^\| ARM \| 5 \| 6:1, to the last driven part, named .*worked out from gears", text, re.M
    )
    assert "10T -> 60T = 6:1" in text
    assert re.search(r"^\| LIFT \| not extracted: .*MOTOR_LIFT_PORT.* \| 12:1 \|", text, re.M)
    assert "violations: 4\n" in text
    assert "missing required parameter 'MOTOR_LIFT_PORT'" in text
    assert "'Example Bracket.ipt' is used 1 time(s) but was not found" in text

    # And every other value: after the header, all is as in the files that people checked
    expected = fixtures / "expected"
    paths = [p.relative_to(expected).as_posix() for p in expected.rglob("*.md")]
    assert len(paths) == 9
    for path in paths:
        wanted = (expected / path).read_bytes().decode("utf-8").replace("version v0013", "version v0001")
        assert _body(pia.read(path)) == _body(wanted), path
    assert files_of(lab, "v0001").keys() == {*paths, "extraction.json", "manifest-sha256.txt"}

    extraction = json.loads(pia.read("extraction.json"))
    assert (extraction["project"], extraction["version"]) == (PROJECT, "v0001")
    assert extraction["manifest_sha256"] == manifest
    assert pia.status()["notice"] is None and job(lab, 1)["attempt"] == 1


def _body(text: str) -> str:
    """Without the lines between the two `---` at the top of CAD.md."""
    return text.split("\n---\n", 1)[1] if text.startswith("---\n") else text


# --- 2. The same input gives the same bytes ---


def test_the_same_design_gives_the_same_bytes(lab, host, dana, pia):
    host.start()
    push(dana, "first")
    host.wait(lambda: pia.sees("v0001"))
    push_again(dana)
    host.wait(lambda: pia.sees("v0002"))
    dana.ok("restore", PROJECT, "--version", "v0001")  # exactly the files of the first version
    host.wait(lambda: pia.sees("v0003"))

    first = files_of(lab, "v0001")
    same = without_version(first, "v0001")
    for version in ("v0002", "v0003"):
        other = files_of(lab, version)
        assert other != first
        assert without_version(other, version) == same


def test_reading_a_version_again_gives_the_same_bytes(lab, host, dana, pia):
    host.start()
    push(dana, "first")
    push_again(dana)
    host.wait(lambda: job(lab, 1)["state"] == job(lab, 2)["state"] == "done")
    before, lease = files_of(lab, "v0001"), job(lab, 1)["lease_hash"]
    # A mark on the old files, to be sure that they are really written again
    (lab.settings.cache_folder / PROJECT / "v0001" / "CAD.md").write_bytes(b"from the first time")

    command = [sys.executable, "-m", "plank.server", "--settings", str(lab.settings_file)]
    subprocess.run([*command, "extract", PROJECT, "v0001"], cwd=REPOSITORY, check=True, capture_output=True)
    host.wait(lambda: job(lab, 1)["state"] == "done" and job(lab, 1)["lease_hash"] != lease)
    assert files_of(lab, "v0001") == before
    assert pia.sees("v0002")


# --- 3. A version that cannot be read ---


def test_a_failed_version_keeps_the_last_good_one(lab, host, dana, pia, documents):
    host.start()
    push(dana, "first")
    host.wait(lambda: pia.sees("v0001"))
    good = pia.read()

    # The pretend Inventor still reads the old arm, so the reading does not fit what was pushed
    dana.write({ARM: b"a new arm"}, ROBOT)
    push(dana, "new arm")
    host.wait(lambda: pia.status()["state"] == "failed")
    assert job(lab, 2)["attempt"] == 2
    status = pia.status()
    assert (status["latest"], status["current"]) == ("v0002", "v0001")
    assert "27ABC-300 Arm.iam" in status["reason"]
    warning, _, rest = pia.read().partition("\n\n")
    assert warning.startswith("> **Warning:** This describes v0001, not the newest version v0002, which fail")
    assert rest == good
    assert files_of(lab, "v0002") == {}

    # The next push can be read
    arm = next(d for d in documents["documents"] if d["path"].endswith(ARM))
    arm["sha256"] = hashlib.sha256(b"a new arm").hexdigest()
    host.reading.write_text(json.dumps(documents), encoding="utf-8")
    push_again(dana)
    host.wait(lambda: pia.sees("v0003"))
    assert pia.read().startswith("---\nproject: demo\nversion: v0003\n")
    assert pia.status()["notice"] is None


def test_an_inventor_that_crashes_and_works_again_later(lab, host, dana, pia):
    """The reader ends without an answer. The job waits, and is read as soon as Inventor works again."""
    reading = host.reading.read_text(encoding="utf-8")
    host.reading.write_text("not a reading", encoding="utf-8")
    host.start()
    push(dana, "first")
    host.wait(lambda: "taking no jobs" in host.log())
    assert (pia.status()["state"], pia.status()["current"]) == ("queued", None)
    missing = pia.http.get("/cache/current/CAD.md")
    assert missing.status_code == 404 and "waits for the Windows host" in missing.json()["message"]

    host.reading.write_text(reading, encoding="utf-8")
    host.wait(lambda: pia.sees("v0001"))
    assert "10T -> 60T = 6:1" in pia.read()


# --- 4. The plug is pulled in the middle of a job ---


def test_the_worker_is_killed_during_a_job(lab, host, dana, pia):
    push(dana, "first")
    host.start(held=True)
    host.wait(pia.waits_in_inventor)
    host.kill()
    let_the_lease_end(lab)
    assert pia.status()["state"] == "queued"
    host.go_on()
    host.start()
    host.wait(lambda: pia.sees("v0001"))
    assert "10T -> 60T = 6:1" in pia.read()
    assert job(lab, 1)["attempt"] == 2


@pytest.mark.own_process
def test_the_server_is_killed_during_a_job(lab, host, dana, pia):
    """The worker finishes its reading, and waits with the result until the server is back."""
    push(dana, "first")
    host.start(held=True)
    host.wait(pia.waits_in_inventor)
    lab.kill()
    host.go_on()
    host.wait(lambda: "the server cannot take this now" in host.log())
    lab.start()
    host.wait(lambda: pia.sees("v0001"))
    assert "10T -> 60T = 6:1" in pia.read()
    assert job(lab, 1)["attempt"] == 1, "a short restart must not cost an attempt"


@pytest.mark.own_process
def test_the_server_is_away_for_longer_than_the_lease(lab, host, dana, pia):
    push(dana, "first")
    host.start(held=True)
    host.wait(pia.waits_in_inventor)
    lab.kill()
    let_the_lease_end(lab)
    lab.start()
    host.wait(lambda: job(lab, 1)["attempt"] == 2)
    host.go_on()
    host.wait(lambda: pia.sees("v0001"))
    assert "10T -> 60T = 6:1" in pia.read()


# --- 5. Two pushes shortly after each other ---


def follow(lab: Lab, host: WindowsHost, pia: Programmer) -> list[str]:
    """Every version a programmer sees, in order, until both versions were read."""
    seen = []

    def both_done():
        done = job(lab, 1)["state"] == job(lab, 2)["state"] == "done"  # first, so that the end is seen too
        version = pia.status()["current"]
        if version and version not in seen[-1:]:
            seen.append(version)
        return done

    host.wait(both_done)
    return seen


def test_a_push_while_the_one_before_is_read(lab, host, dana, pia):
    push(dana, "first")
    host.start(held=True)
    host.wait(pia.waits_in_inventor)
    push_again(dana)
    host.go_on()
    assert follow(lab, host, pia) in (["v0001", "v0002"], ["v0002"])  # the first may be too short to see
    assert "version: v0002\n" in pia.read() and not pia.read().startswith(">")


def test_two_versions_waiting_are_read_newest_first(lab, host, dana, pia):
    push(dana, "first")
    push_again(dana)
    host.start()
    assert follow(lab, host, pia) == ["v0002"], "it must never go back to the older one"
    assert "version: v0001\n" in pia.read(version="v0001")
    assert "version: v0002\n" in pia.read() and not pia.read().startswith(">")


# --- 6. Who gets nothing ---


def test_nobody_without_rights_gets_anything(lab, host, dana, pia):
    push(dana, "first")
    host.start(held=True)
    host.wait(pia.waits_in_inventor)
    number = job(lab, 1)["id"]
    contents = hashlib.sha256(f"{ROBOT}/{ARM}".encode()).hexdigest()
    ends = ("", "/current/CAD.md", "/v0001/CAD.md", "/v0001/extraction.json")
    cache = [("GET", f"/api/projects/{PROJECT}/cache{end}") for end in ends]
    of_host = [
        ("POST", "/api/host/status"),
        ("POST", "/api/host/jobs/claim"),
        ("GET", f"/api/host/jobs/{number}/files"),
        ("GET", f"/api/host/jobs/{number}/files/{contents}"),
        ("POST", f"/api/host/jobs/{number}/heartbeat"),
        ("PUT", f"/api/host/jobs/{number}/result"),
        ("POST", f"/api/host/jobs/{number}/fail"),
    ]

    def refused(status: int, token: str | None, requests: list[tuple[str, str]]) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        for method, address in requests:
            # A browser always says where a form came from; without it, only that would be refused here
            headers["Origin"] = lab.address
            reply = httpx.request(method, lab.address + address, headers=headers, timeout=60, trust_env=False)
            assert reply.status_code == status, (method, address, reply.text)
            assert "27ABC" not in reply.text and reply.json().keys() == {"code", "message", "files"}

    gone = lab.token("Gus", Role.PROGRAMMER)
    with lab.db.write() as con:
        gus = accounts.Caller(accounts.find_person(con, "Gus"), "Gus", frozenset())
        accounts.cancel_token(con, gus, accounts.list_tokens(con, gus)[0]["id"])
    for token in (None, "nonsense", host.token[:-1], gone):
        refused(401, token, cache + of_host)
    for name, role in (("Ada", Role.ADMIN), ("Des", Role.DESIGNER), ("Pro", Role.PROGRAMMER)):
        refused(403, lab.token(name, role), of_host)
        refused(403, lab.token(name, role, kind=TokenKind.AI), of_host)
    refused(403, host.token, cache)

    # None of it disturbed the job
    host.go_on()
    host.wait(lambda: pia.sees("v0001"))
    assert job(lab, 1)["attempt"] == 1
    refused(401, None, cache + of_host)
    refused(403, host.token, cache)
