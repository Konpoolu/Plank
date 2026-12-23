"""What the Windows host sends back: extraction.json is received, checked and published, or refused."""

import asyncio
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_job_queue import FakeFolder, JobLab, fake_render

from plank.server import cache
from plank.server.api import guard
from plank.server.jobs import queue, results
from plank.shared.jobs import LEASE_HEADER, LEASE_SECONDS


@pytest.fixture
def lab(settings, monkeypatch):
    return JobLab(settings, monkeypatch)


@pytest.fixture
def host(lab):
    return lab.host()


def left_over(lab):
    return list((lab.settings.data_folder / "results").iterdir())


def changed(lab, **changes) -> bytes:
    return json.dumps(json.loads(lab.extraction()) | changes).encode()


# --- Results that are used ---


def test_a_good_result_becomes_the_cache(lab, host):
    job, sent = host.claim(), lab.extraction()
    assert host.send(job, sent).status_code == 204
    files = lab.cache.published["demo", "v0001"]
    assert files["CAD.md"] == "# demo v0001 by Dev with parts v0001\n"
    assert files["extraction.json"].encode() == sent
    status = lab.status()
    assert (status["state"], status["current"], status["notice"]) == ("done", "v0001", None)
    assert left_over(lab) == [] and host.claim() is None


def test_the_same_result_again_is_accepted_and_ignored(lab, host):
    """The reply to the first one was lost."""
    job, sent = host.claim(), lab.extraction()
    host.send(job, sent)
    lab.cache.problem = AssertionError("published twice")
    lab.wait(LEASE_SECONDS * 10)
    assert host.send(job, sent).status_code == 204
    assert host.send(job, b"anything").status_code == 204
    assert lab.jobs() == {"demo 1": ("done", 1)}
    assert lab.host("Other PC").send(job, sent).status_code == 409


def test_a_second_result_for_a_job_that_is_being_checked_waits_outside(lab, host, monkeypatch):
    """Many at once would occupy every thread of the server, and all its memory."""
    job, sent = host.claim(), lab.extraction()
    checking, go_on = threading.Event(), threading.Event()

    def slow_render(*values):
        checking.set()
        assert go_on.wait(20)
        return fake_render(*values)

    monkeypatch.setattr(cache, "render", slow_render)
    with ThreadPoolExecutor(1) as threads:
        first = threads.submit(host.send, job, sent)
        assert checking.wait(20)
        try:
            for _ in range(40):
                reply = host.send(job, sent)
                assert reply.status_code == 503 and reply.json()["code"] == "busy"
            assert lab.jobs() == {"demo 1": ("running", 1)}
        finally:
            go_on.set()
        assert first.result().status_code == 204
    assert host.send(job, sent).status_code == 204  # the worker tries again and hears that it is done
    assert left_over(lab) == []


def test_results_of_two_jobs_are_checked_one_after_the_other(lab, host, monkeypatch):
    lab.push(New="new")
    jobs, inside, most = [host.claim(), host.claim()], [], []

    def counting_render(*values):
        inside.append(1)
        time.sleep(0.1)
        most.append(len(inside))
        inside.pop()
        return fake_render(*values)

    monkeypatch.setattr(cache, "render", counting_render)
    with ThreadPoolExecutor(2) as threads:
        replies = list(threads.map(lambda job: host.send(job, lab.extraction(job.version)), jobs))
    assert [reply.status_code for reply in replies] == [204, 204] and most == [1, 1]


def test_an_older_version_that_finishes_later_does_not_become_current(lab, host):
    old = host.claim()
    lab.push(New="new")
    new = lab.host("Other PC").claim()
    assert (old.version, new.version) == ("v0001", "v0002")
    other = new
    host.send(old, lab.extraction("v0001"))
    assert lab.status()["current"] == "v0001" and "v0002, which is running" in lab.status()["notice"]
    lab.wait(LEASE_SECONDS)  # v0002 goes back to the queue
    new = host.claim()
    assert new.id == other.id
    host.send(new, lab.extraction("v0002"))
    assert lab.status()["current"] == "v0002"


def test_a_newer_version_first_and_then_the_older_one(lab, host):
    lab.push(New="new")
    new, old = host.claim(), host.claim()
    assert host.send(new, lab.extraction("v0002")).status_code == 204
    assert host.send(old, lab.extraction("v0001")).status_code == 204
    assert lab.status()["current"] == "v0002" and lab.cache.has("demo", "v0001")


def test_windows_spelling_of_a_path_is_accepted(lab, host):
    """Inventor may write capitals differently than the designer's folder."""
    sent = lab.extraction().replace(
        b"/27ABC-300/27ABC-300-001 Arm Plate.ipt", b"/27abc-300/27ABC-300-001 arm plate.IPT"
    )
    assert host.send(host.claim(), sent).status_code == 204


# --- Results that are refused ---

BAD = [
    (lambda lab: b"", "right form"),
    (lambda lab: b"not json", "right form"),
    (lambda lab: b"\xff\xfe", "right form"),
    (lambda lab: b"[" * 100_000, "right form"),
    (lambda lab: changed(lab, extra=1), "right form"),
    (lambda lab: lab.extraction().replace(b'"mass_kg": 1.2', b'"mass_kg": NaN'), "right form"),
    (lambda lab: changed(lab, documents=[]), "right form"),
    (lambda lab: changed(lab, project="parts"), "another version"),
    (lambda lab: changed(lab, version="v0002"), "another version"),
    (lambda lab: changed(lab, manifest_sha256="0" * 64), "another list of files"),
    (lambda lab: lab.extraction().replace(b"27ABC-400-001 Carriage.ipt", b"Unknown.ipt"), "Unknown.ipt"),
    (lambda lab: lab.extraction().replace(b"27ABC Robot/", b"Other Robot/"), "not in this version"),
    (lambda lab: other_contents(lab), "other contents"),
    (lambda lab: changed(lab, top_assembly="27ABC Robot/27ABC-300/27ABC-300 Arm.iam"), "top assembly"),
]


def other_contents(lab):
    robot = json.loads(lab.extraction())
    robot["documents"][3]["sha256"] = "0" * 64
    return json.dumps(robot).encode()


@pytest.mark.parametrize("make, words", BAD)
def test_a_wrong_result_is_a_failed_attempt(lab, host, make, words):
    job = host.claim()
    reply = host.send(job, make(lab))
    assert reply.status_code == 422 and words in reply.json()["message"]
    assert not lab.cache.published and left_over(lab) == []
    assert lab.jobs() == {"demo 1": ("queued", 1)}
    assert host.send(job, lab.extraction()).status_code == 409  # that attempt is over


def test_the_old_cache_stays_when_the_new_version_fails(lab, host):
    host.send(host.claim(), lab.extraction())
    before = dict(lab.cache.published)
    lab.push(New="new")
    for _ in range(2):
        host.send(host.claim(), b"broken")
    status = lab.status()
    assert (status["latest"], status["current"], status["state"]) == ("v0002", "v0001", "failed")
    assert "right form" in status["reason"] and lab.cache.published == before


@pytest.mark.parametrize("where", ["render", "publish"])
def test_a_mistake_in_our_own_code_ends_the_attempt(lab, host, monkeypatch, caplog, where):
    def broken(*_):
        raise KeyError("Secret Plate.ipt")

    monkeypatch.setattr(
        *((cache, "render", broken) if where == "render" else (FakeFolder, "publish", broken))
    )
    reply = host.send(host.claim(), lab.extraction())
    assert reply.status_code == 422 and "KeyError" in reply.json()["message"]
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("plank"))
    assert "results.py:" in logged and "Secret" not in logged + caplog.text.split("httpx")[-1]
    assert lab.jobs() == {"demo 1": ("queued", 1)}


def test_a_stop_between_publishing_and_finishing_heals(lab, host, monkeypatch):
    def power_cut(*_):
        raise sqlite3.OperationalError("stopped here")

    with monkeypatch.context() as patch:
        patch.setattr(queue, "finish", power_cut)
        assert host.send(host.claim(), lab.extraction()).status_code == 500
    first = dict(lab.cache.published)
    assert first and lab.jobs() == {"demo 1": ("running", 1)}
    lab.wait(LEASE_SECONDS)
    assert host.send(host.claim(), lab.extraction()).status_code == 204
    assert lab.cache.published == first and lab.jobs() == {"demo 1": ("done", 2)}


def test_a_lease_that_ends_while_the_server_works_changes_nothing(lab, host, monkeypatch):
    def slow_render(*values):
        lab.wait(LEASE_SECONDS)
        return fake_render(*values)

    monkeypatch.setattr(cache, "render", slow_render)
    assert host.send(host.claim(), lab.extraction()).json()["code"] == "lease_lost"
    assert not lab.cache.published and lab.status()["state"] == "queued"


def test_receiving_the_result_renews_the_lease(lab, host):
    job = host.claim()
    lab.wait(LEASE_SECONDS - 1)
    host.http.app.state.cache.publish = lambda *_: lab.wait(LEASE_SECONDS - 1)
    assert host.send(job, lab.extraction()).status_code == 204


# --- Size, time and who may send at all ---

WRONG = 200_000


@pytest.mark.parametrize(
    "where, wrong",
    [
        (b'"missing_files": [', b"{}," * WRONG),
        (b'"documents": [', b"{}," * WRONG),
        (b'"occurrences": [', b"{}," * WRONG),
        (b'"joints": [', b"{}," * WRONG),
        (b'"path": [', b"0," * WRONG),
        (b'"properties": {', b",".join(b'"%d": 0' % n for n in range(WRONG)) + b","),
        (b"{", b",".join(b'"%d": 0' % n for n in range(WRONG)) + b","),
    ],
)
def test_a_result_full_of_mistakes_does_not_fill_the_memory(lab, host, monkeypatch, where, wrong):
    """Pydantic keeps more than 700 bytes for each mistake, so 64 MB of them would need many GB."""
    counts = []
    monkeypatch.setattr(results, "_describe", lambda error: counts.append(error.error_count()) or "")
    sent = json.dumps(json.loads(lab.extraction()), indent=1).encode()
    assert where in sent
    reply = host.send(host.claim(), sent.replace(where, where + wrong, 1))
    assert reply.status_code == 422 and sum(counts) < 20


def test_a_result_with_far_too_many_values(lab, host, monkeypatch):
    monkeypatch.setattr(results, "MOST_VALUES", 1000)
    reply = host.send(host.claim(), lab.extraction() + b" " + b"0," * 1000)
    assert reply.status_code == 422 and "more than 1,000 values" in reply.json()["message"]


def test_our_own_files_stay_within_the_most_values(lab):
    """The limit is for the whole file, so a real one must reach LARGEST_RESULT first."""
    sent = lab.extraction()
    assert sent.count(b",") / len(sent) * results.LARGEST_RESULT < results.MOST_VALUES


def test_a_result_that_is_too_large(lab, host, monkeypatch):
    monkeypatch.setattr(results, "LARGEST_RESULT", 1000)
    for body in (b"x" * 1001, iter([b"x" * 600, b"x" * 600])):  # with its size announced, and without
        reply = host.send(host.claim(), body)
        assert reply.status_code == 422 and "larger than" in reply.json()["message"]
        assert left_over(lab) == []
    assert lab.jobs() == {"demo 1": ("failed", 2)}


def test_a_result_may_be_larger_than_other_requests(lab, host, monkeypatch):
    monkeypatch.setattr(guard, "LARGEST_BODY", 1000)
    sent = lab.extraction()
    assert len(sent) > 1000 and host.send(host.claim(), iter([sent])).status_code == 204


def send_raw(lab, receive, *headers):
    """Straight to the application, to see when it asks for the body. Returns the status.

    The visitor leaves after the reply, because the server then still reads and drops the rest of the body.
    """
    path = "/api/host/jobs/1/result"
    scope = {"type": "http", "method": "PUT", "path": path, "raw_path": path.encode(), "scheme": "http",
             "query_string": b"", "root_path": "", "client": ("1.2.3.4", 1), "server": ("testserver", 80),
             "headers": [(b"host", b"testserver"), (b"content-length", b"5000"), *headers],
             "http_version": "1.1"}  # fmt: skip
    sent = []

    async def send(message):
        sent.append(message)

    async def receive_until_reply():
        return {"type": "http.disconnect"} if sent else await receive()

    asyncio.run(asyncio.wait_for(lab.app(scope, receive_until_reply, send), 10))
    return sent[0]["status"]


def test_nothing_is_read_without_a_token_and_a_lease(lab, host):
    async def never():
        raise AssertionError("the body was read")

    host.claim()
    token = (b"authorization", f"Bearer {host.token}".encode())
    person = (b"authorization", lab.dev.token()["Authorization"].encode())
    assert send_raw(lab, never, (b"origin", b"http://testserver")) == 401
    assert send_raw(lab, never, person) == 403
    assert send_raw(lab, never, token) == 409
    assert send_raw(lab, never, token, (LEASE_HEADER.lower().encode(), b"x")) == 409


def test_a_result_that_arrives_too_slowly_is_given_up(lab, host, monkeypatch):
    job = host.claim()

    async def drip():
        await asyncio.sleep(0.05)
        return {"type": "http.request", "body": b"n", "more_body": True}

    headers = [(b"authorization", f"Bearer {host.token}".encode()),
               (LEASE_HEADER.lower().encode(), job.lease_id.encode())]  # fmt: skip
    with monkeypatch.context() as patch:
        patch.setattr(guard, "SECONDS_FOR_RESULT", 0.3)
        assert send_raw(lab, drip, *headers) == 499
    assert left_over(lab) == [] and lab.jobs() == {"demo 1": ("running", 1)}
    assert host.send(job, lab.extraction()).status_code == 204  # the lease still holds, so it can try again


def test_a_full_disk(lab, host, monkeypatch):
    job = host.claim()
    with monkeypatch.context() as patch:
        patch.setattr(lab.app.state.store, "keep_free", 10**18)
        assert host.send(job, lab.extraction()).status_code == 507
        assert host.send(job, iter([lab.extraction()])).status_code == 507
    assert left_over(lab) == [] and host.send(job, lab.extraction()).status_code == 204


def test_left_overs_of_a_crash_are_removed(tmp_path):
    folder = results.ResultFolder(tmp_path / "results")
    (folder.folder / "half").write_bytes(b"x")
    results.ResultFolder(tmp_path / "results")
    assert list(folder.folder.iterdir()) == []
