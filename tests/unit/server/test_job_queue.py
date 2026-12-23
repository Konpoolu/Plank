"""The queue of versions for the Windows host: claims, leases, retries and the commands.

`JobLab` is also used by the other test_job_ files.
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from people import Person, browser
from test_files import Pusher, sha

from plank.server import __main__ as command
from plank.server import cache, clock
from plank.server.api import accounts
from plank.server.api.accounts import Role
from plank.server.api.app import create_app
from plank.server.jobs import queue
from plank.shared.extraction import Extraction
from plank.shared.gears import load_gear_words
from plank.shared.jobs import LEASE_HEADER, LEASE_SECONDS, Job, JobFiles
from plank.shared.schema import canonical_json

ROBOT, LIBRARY = "27ABC Robot", "FRC Parts Library"
ROBOT_JSON = Path(__file__).parents[2] / "fixtures" / "extraction" / "robot.json"


class FakeFolder:
    """Stands in for the real CacheFolder: keeps the published files in memory."""

    def __init__(self, root, keep_free=0):
        self.root, self.published, self.problem = root, {}, None

    def publish(self, project, version, files):
        if self.problem:
            raise self.problem
        self.published[project, version] = files

    def has(self, project, version):
        return (project, version) in self.published

    def state_of(self, project, version):
        return hash(self.read(project, version, "extraction.json"))

    def read(self, project, version, path):
        return self.published.get((project, version), {}).get(path)


def fake_render(extraction, release, convention):
    libraries = " ".join(f"{x.project} {x.version}" for x in release.libraries)
    index = f"# {extraction.project} {extraction.version} by {release.pushed_by} with {libraries}\n"
    return {"CAD.md": index, "parts/Arm.md": "# Arm\n", "extraction.json": canonical_json(extraction)}


class JobLab:
    """A server with the invented robot pushed as demo v0001, a clock that the test moves and a fake cache."""

    def __init__(self, settings, monkeypatch):
        self.settings, self.now = settings, datetime(2027, 1, 1, tzinfo=UTC)
        monkeypatch.setattr(clock, "now", lambda: self.now)
        monkeypatch.setattr(cache, "CacheFolder", FakeFolder)
        monkeypatch.setattr(cache, "render", fake_render)
        self.app = create_app(settings)
        self.db, self.cache = self.app.state.db, self.app.state.cache
        self.admin = Person(self.app, "Ada", Role.ADMIN)
        self.dev = Person(self.app, "Dev", Role.DESIGNER)
        self.robot = json.loads(ROBOT_JSON.read_text(encoding="utf-8"))
        files = {LIBRARY: {}, ROBOT: {}}
        for document in self.robot["documents"]:  # each file's pretend content is its own path
            folder, _, path = document["path"].partition("/")
            files[folder][path] = document["path"].encode()
        self.files = files[ROBOT]
        self.library = Pusher(self.app, self.dev, "parts", LIBRARY)
        self.library.create("library")
        assert self.library.push(files[LIBRARY]).status_code == 200
        self.design = Pusher(self.app, self.dev, "demo", ROBOT)
        self.design.create()
        self.push()

    def push(self, **extra):
        """The next version of the robot. Extra files are ones the top assembly does not use."""
        files = self.files | {f"{name}.ipt": text.encode() for name, text in extra.items()}
        for data in files.values():
            self.design.upload(data)
        pinned = [{"project": "parts", "version": "v0001"}]
        reply = self.design.release(files, self.design.latest(), libraries=pinned)
        assert reply.status_code == 200, reply.text
        return reply.json()["version"]

    def host(self, name="Shop PC") -> "Host":
        with self.db.write() as con:
            return Host(self.app, accounts.create_host(con, name, "test"))

    def wait(self, seconds):
        self.now += timedelta(seconds=seconds)

    def jobs(self):
        with self.db.read() as con:
            return {
                f"{row['project']} {row['number']}": (row["state"], row["attempt"])
                for row in con.execute("SELECT * FROM jobs ORDER BY project, number")
            }

    def extraction(self, version="v0001", **changes) -> bytes:
        """What a good host sends for this version."""
        sent = self.design.ask("GET", f"/api/projects/demo/versions/{version}/manifest").content
        robot = self.robot | {"version": version, "manifest_sha256": sha(sent)} | changes
        return canonical_json(Extraction.model_validate(robot)).encode()

    def status(self, project="demo"):
        return self.dev.page.get(f"/api/projects/{project}/cache").json()


class Host:
    """The Windows PC, as far as the server can tell."""

    def __init__(self, app, token):
        self.http, self.token = browser(app), token
        self.headers = {"Authorization": f"Bearer {token}"}

    def ask(self, method, address, lease=None, **options):
        headers = self.headers | ({LEASE_HEADER: lease} if lease else {})
        return self.http.request(method, f"/api/host{address}", headers=headers, **options)

    def claim(self) -> Job | None:
        reply = self.ask("POST", "/jobs/claim")
        assert reply.status_code in (200, 204), reply.text
        return Job.model_validate_json(reply.content) if reply.status_code == 200 else None

    def beat(self, job, step="reading") -> bool:
        body = {"lease_id": job.lease_id, "step": step}
        return self.ask("POST", f"/jobs/{job.id}/heartbeat", json=body).json()["lease_valid"]

    def fail(self, job, reason="Inventor closed"):
        return self.ask("POST", f"/jobs/{job.id}/fail", json={"lease_id": job.lease_id, "reason": reason})

    def send(self, job, result):
        return self.ask("PUT", f"/jobs/{job.id}/result", lease=job.lease_id, content=result)


@pytest.fixture
def lab(settings, monkeypatch):
    return JobLab(settings, monkeypatch)


@pytest.fixture
def host(lab):
    return lab.host()


@pytest.fixture
def run(lab, tmp_path):
    """Runs a command of `python -m plank.server` on the lab's data."""
    file = tmp_path / "settings.yaml"
    file.write_text(f"data_folder: '{lab.settings.data_folder.as_posix()}'\n")
    return lambda *arguments: command.main(["--settings", str(file), *arguments])


# --- Which jobs there are ---


def test_only_designs_get_a_job(lab):
    assert lab.jobs() == {"demo 1": ("queued", 0)}


def test_a_restored_version_is_read_too(lab):
    lab.push(New="new")
    body = {"base_version": "v0002", "message": "back"}
    assert lab.design.ask("POST", "/api/projects/demo/versions/v0001/restore", json=body).status_code == 200
    assert list(lab.jobs()) == ["demo 1", "demo 2", "demo 3"]


def test_a_claim_gives_everything_the_host_needs(lab, host, convention, gear_words):
    job = host.claim()
    assert (job.project, job.version, job.attempt, job.lease_seconds) == ("demo", "v0001", 1, LEASE_SECONDS)
    assert job.convention == convention and job.gear_words == gear_words
    assert load_gear_words(lab.settings.gear_words_file) == gear_words
    assert host.claim() is None  # it is running now


def test_the_newest_versions_come_first(lab, host):
    """Programmers need the newest version of every project before any old one."""
    other = Pusher(lab.app, lab.dev, "arm", "Arm")
    other.create()
    lab.wait(10)
    other.push({"a.iam": b"1"})
    lab.wait(10)
    lab.push(Two="2")
    lab.wait(10)
    lab.push(Two="2", Three="3")
    order = [host.claim() for _ in range(4)]
    assert [f"{job.project} {job.version}" for job in order] == [
        "demo v0003", "arm v0001", "demo v0002", "demo v0001"]  # fmt: skip


def test_many_claims_at_once_never_give_one_job_twice(lab):
    for number in range(3):
        lab.push(**{f"Part{n}": "x" for n in range(number + 1)})
    hosts = [lab.host(f"PC {number}") for number in range(8)]
    start = threading.Barrier(len(hosts))

    def claim(host):
        start.wait()
        return host.claim()

    with ThreadPoolExecutor(len(hosts)) as threads:
        jobs = [job for job in threads.map(claim, hosts) if job]
    assert sorted(job.version for job in jobs) == ["v0001", "v0002", "v0003", "v0004"]
    assert len({job.lease_id for job in jobs}) == 4


# --- Leases ---


def test_heartbeats_keep_the_job(lab, host):
    job = host.claim()
    for _ in range(10):
        lab.wait(LEASE_SECONDS - 1)
        assert host.beat(job, "opening the assembly")
    assert lab.jobs() == {"demo 1": ("running", 1)}
    assert lab.status()["step"] == "opening the assembly"


def test_a_host_that_went_away_loses_its_job(lab, host):
    other, old = lab.host("Other PC"), host.claim()
    lab.wait(LEASE_SECONDS - 1)
    assert other.claim() is None
    lab.wait(1)
    assert not host.beat(old)  # too late, even before someone else has it
    new = other.claim()
    assert (new.id, new.attempt) == (old.id, 2) and new.lease_id != old.lease_id
    # Nothing that the first host still sends changes anything
    assert not host.beat(old)
    assert host.fail(old).status_code == 409
    assert host.send(old, lab.extraction()).json()["code"] == "lease_lost"
    assert host.ask("GET", f"/jobs/{old.id}/files", lease=old.lease_id).status_code == 409
    assert lab.jobs() == {"demo 1": ("running", 2)} and not lab.cache.published
    assert other.beat(new)


def test_a_lease_works_only_for_the_host_that_got_it(lab, host):
    job, other = host.claim(), lab.host("Other PC")
    assert not other.beat(job)
    assert other.send(job, lab.extraction()).status_code == 409
    assert host.beat(job)


def test_two_lost_leases_are_a_failure_that_people_can_see(lab, host):
    for _ in range(2):
        assert host.claim()
        lab.wait(LEASE_SECONDS)
    status = lab.status()  # looking is enough; no host has to ask
    assert status["state"] == "failed" and "stopped answering" in status["reason"]
    assert host.claim() is None
    assert lab.jobs() == {"demo 1": ("failed", 2)}


def test_heartbeats_cannot_keep_a_job_for_ever(lab, host):
    """A stuck or stolen host would otherwise stop the design from ever being read."""
    job, started = host.claim(), lab.now
    while lab.now - started < queue.LONGEST_ATTEMPT - timedelta(seconds=100):
        assert host.beat(job)
        lab.wait(100)
    assert host.beat(job)
    lab.wait(100)
    assert not host.beat(job) and host.send(job, lab.extraction()).status_code == 409
    assert lab.status()["state"] == "queued"
    for _ in range(200):
        job = host.claim() or job
        host.beat(job)
        lab.wait(100)
    assert lab.status()["state"] == "failed" and "without finishing" in lab.status()["reason"]


def test_a_clock_that_is_set_back_does_not_keep_a_dead_hosts_job(lab, host, run):
    host.claim()
    lab.wait(-3600)
    assert lab.status()["state"] == "queued"
    assert run("extract", "demo") == 0


def test_a_small_correction_of_the_clock_costs_nothing(lab, host):
    job = host.claim()
    lab.wait(-30)
    assert host.beat(job) and lab.jobs() == {"demo 1": ("running", 1)}


def test_hidden_characters_from_the_host_become_visible(lab, host):
    """U+202E turns the text after it around, so a page could say something else than it holds."""
    job, text = host.claim(), "read \u202eing\u200b now"
    seen = "read {U+202E}ing{U+200B} now"
    assert host.beat(job, text) and lab.status()["step"] == seen
    host.fail(job, text)
    host.fail(host.claim(), text)
    told = {"worker_version": "1", "inventor_running": False, "signed_in": None, "inventor_build": None}
    host.ask("POST", "/status", json=told | {"problem": text})
    assert lab.status()["reason"] == seen
    page = lab.admin.page.get("/").text
    assert page.count(seen) == 2 and "\u202e" not in page


def test_a_failure_is_tried_once_more(lab, host):
    assert host.fail(host.claim(), "Inventor closed").json() == {"will_retry": True}
    assert lab.status()["state"] == "queued" and lab.status()["reason"] is None
    job = host.claim()
    assert job.attempt == 2
    assert host.fail(job, "The top assembly does not open").json() == {"will_retry": False}
    assert host.fail(job).status_code == 409  # sent again
    status = lab.status()
    assert (status["state"], status["reason"]) == ("failed", "The top assembly does not open")


@pytest.mark.parametrize("lease", ["", "x", "é", "None"])
def test_a_wrong_lease_opens_nothing(lab, host, lease):
    job = host.claim()
    for method, address in [("GET", "files"), ("GET", f"files/{'0' * 64}"), ("PUT", "result")]:
        reply = host.ask(method, f"/jobs/{job.id}/{address}", lease=lease.encode())
        assert reply.status_code == 409, address
    assert host.ask("GET", "/jobs/99/files", lease=job.lease_id).status_code == 409
    assert host.ask("GET", f"/jobs/{10**30}/files", lease=job.lease_id).status_code == 422


# --- Files of a job ---


def test_the_host_gets_the_files_of_its_job_and_no_others(lab, host):
    lab.push(Later="not in v0001")
    Pusher(lab.app, lab.dev, "other", "Other").create()
    secret = Pusher(lab.app, lab.dev, "other", "Other")
    secret.push({"Secret.iam": b"secret"})
    while (job := host.claim()).project != "demo" or job.version != "v0001":
        pass
    reply = host.ask("GET", f"/jobs/{job.id}/files", lease=job.lease_id)
    files = JobFiles.model_validate_json(reply.content)
    assert (files.design.version, files.design.manifest.folder) == ("v0001", ROBOT)
    assert [(x.version, x.manifest.folder) for x in files.libraries] == [("v0001", LIBRARY)]
    for released in (files.design, *files.libraries):
        for file in released.manifest.files:
            got = host.ask("GET", f"/jobs/{job.id}/files/{file.sha256}", lease=job.lease_id)
            assert got.content == f"{released.manifest.folder}/{file.path}".encode()
    for data in (b"secret", b"not in v0001", b"nowhere"):
        reply = host.ask("GET", f"/jobs/{job.id}/files/{sha(data)}", lease=job.lease_id)
        assert reply.status_code == 404 and data not in reply.content


def test_a_library_version_that_the_design_does_not_use_stays_closed(lab, host):
    lab.library.push({"Newer.ipt": b"newer"}, None)  # refused: no base
    reply = lab.library.ask("GET", "/api/projects/parts/versions/v0001/manifest").json()
    files = {f["path"]: f"{LIBRARY}/{f['path']}".encode() for f in reply["files"]} | {"Newer.ipt": b"newer"}
    assert lab.library.push(files, "v0001").json()["version"] == "v0002"
    job = host.claim()
    reply = host.ask("GET", f"/jobs/{job.id}/files/{sha(b'newer')}", lease=job.lease_id)
    assert reply.status_code == 404


# --- Hosts and commands ---


def test_the_status_of_a_host_is_kept(lab, host):
    sent = {"worker_version": "1", "inventor_running": False, "signed_in": None, "inventor_build": None,
            "problem": "Autodesk is signed out"}  # fmt: skip
    assert host.ask("POST", "/status", json=sent).status_code == 204
    with lab.db.read() as con:
        row = con.execute("SELECT * FROM hosts").fetchone()
    assert json.loads(row["status"])["problem"] == "Autodesk is signed out"
    assert row["last_seen_at"] == "2027-01-01T00:00:00Z"
    assert host.ask("POST", "/status", json=sent | {"extra": 1}).status_code == 422


def test_the_host_commands(lab, run, capsys):
    assert run("create-host", "Shop  PC") == 0
    token = next(word for word in capsys.readouterr().out.split() if word.startswith("plank_host_"))
    secret = token.split(".")[1]
    with lab.db.read() as con:
        assert secret not in str([tuple(row) for row in con.execute("SELECT * FROM hosts")])
    logs = "".join(f.read_text() for f in lab.settings.log_folder.glob("*.log"))
    assert "Shop PC" in logs and secret not in logs
    host = Host(lab.app, token)
    job = host.claim()
    assert run("create-host", "shop pc") == 1 and "already a host" in capsys.readouterr().err
    assert run("cancel-host", "shop pc") == 0
    assert host.ask("POST", "/jobs/claim").status_code == 401
    assert host.send(job, lab.extraction()).status_code == 401
    assert run("cancel-host", "shop pc") == 1 and "already cancelled" in capsys.readouterr().err
    assert run("create-host", "Shop PC") == 0  # a new token, and the old one stays cancelled
    assert host.ask("POST", "/jobs/claim").status_code == 401


def test_the_extract_command(lab, host, run, capsys):
    with lab.db.write() as con:
        con.execute("DELETE FROM jobs")  # released before there were jobs
    assert lab.status()["state"] is None and host.claim() is None
    assert run("extract", "demo") == 0 and "demo v0001 is queued" in capsys.readouterr().out
    job = host.claim()
    assert run("extract", "demo", "v0001") == 1 and "right now" in capsys.readouterr().err
    assert host.send(job, lab.extraction()).status_code == 204
    assert run("extract", "demo", "v0001") == 0  # its cache was lost
    assert host.send(job, lab.extraction()).status_code == 409  # the old lease is worth nothing now
    for _ in range(2):
        host.fail(host.claim())
    assert lab.jobs() == {"demo 1": ("failed", 2)}
    assert run("extract", "demo") == 0
    assert host.claim().attempt == 1
    lab.wait(LEASE_SECONDS)  # the host was switched off
    assert run("extract", "demo") == 0 and lab.jobs() == {"demo 1": ("queued", 0)}


@pytest.mark.parametrize(
    "arguments, words",
    [
        (["nothing"], "no project named"),
        (["parts"], "is a parts library"),
        (["empty"], "has no versions yet"),
        (["demo", "v0009"], "has no version v0009"),
        (["demo", "3"], "like v0003"),
        (["demo", "../x"], "like v0003"),
    ],
)
def test_the_extract_command_explains_what_it_cannot_do(lab, run, capsys, arguments, words):
    Pusher(lab.app, lab.dev, "empty", "Empty").create()
    assert run("extract", *arguments) == 1 and words in capsys.readouterr().err
    assert lab.jobs() == {"demo 1": ("queued", 0)}


# --- The log ---


def test_routine_messages_stay_out_of_the_log_and_nothing_from_the_cad_gets_in(lab, host, caplog):
    caplog.set_level("INFO")
    job = host.claim()
    host.beat(job, "reading Secret Plate")
    assert host.claim() is None
    host.ask("POST", "/status", json={"worker_version": "SecretVersion", "inventor_running": True,
             "signed_in": True, "inventor_build": None, "problem": "Secret problem"})  # fmt: skip
    host.fail(job, "Secret Plate.ipt does not open")
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("plank")]
    assert [line.split(" in ")[0] for line in logged] == [
        "Shop PC takes reading demo v0001, attempt 1",
        "POST /api/host/jobs/claim -> 200",
        "attempt 1 of reading demo v0001 failed; it will be tried again",
        "POST /api/host/jobs/{job}/fail -> 200",
    ]


def test_a_refused_claim_is_logged(lab, caplog):
    caplog.set_level("INFO")
    Host(lab.app, "plank_host_1.wrong").ask("POST", "/jobs/claim")
    assert "POST /api/host/jobs/claim -> 401" in caplog.text


def test_only_an_empty_project_can_be_deleted(lab, run, capsys):
    other = Pusher(lab.app, lab.dev, "typo", "Robto")
    other.create()
    assert run("delete-project", "demo") == 1 and "Only an empty project" in capsys.readouterr().err
    assert run("delete-project", "nothing") == 1
    assert run("delete-project", "typo") == 0
    Pusher(lab.app, lab.dev, "typo", "Robto").create()  # both names are free again
    assert lab.jobs() == {"demo 1": ("queued", 0)}
