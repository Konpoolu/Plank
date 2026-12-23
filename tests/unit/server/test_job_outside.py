"""The host's and the cache's addresses, as someone on the internet sees them through the proxy."""

import pytest
from test_job_queue import JobLab
from test_outside import PUBLIC, visitor

from plank.server.api import guard
from plank.shared.jobs import LEASE_HEADER

HOST_ADDRESSES = [
    ("POST", "/api/host/status"),
    ("POST", "/api/host/jobs/claim"),
    ("GET", "/api/host/jobs/1/files"),
    ("GET", f"/api/host/jobs/1/files/{'0' * 64}"),
    ("POST", "/api/host/jobs/1/heartbeat"),
    ("PUT", "/api/host/jobs/1/result"),
    ("POST", "/api/host/jobs/1/fail"),
    ("GET", "/api/projects/demo/cache"),
    ("GET", "/api/projects/demo/cache/current/CAD.md"),
]


@pytest.fixture
def lab(settings, monkeypatch):
    lab = JobLab(settings, monkeypatch)
    # Open to the internet from here on. The people above signed in over plain HTTP
    lab.app.state.settings = settings.model_copy(update={"public_url": PUBLIC, "secure_cookies": True})
    return lab


@pytest.mark.parametrize("method, path", HOST_ADDRESSES)
@pytest.mark.parametrize(
    "token", [None, "x", "plank_host_1.wrong", "plank_host_9.x", "plank_host_", "plank_host_é.x"]
)
def test_a_stranger_gets_nothing(lab, method, path, token):
    lab.host().claim()
    headers = {"Authorization": f"Bearer {token}".encode()} if token else {}
    reply = visitor(lab.app).request(method, path, headers=headers)
    assert reply.status_code == 401 and reply.json()["code"] == "not_signed_in"
    assert "demo" not in reply.text
    assert lab.jobs() == {"demo 1": ("running", 1)}


def test_a_stranger_cannot_send_much(lab):
    body = b"x" * (guard.LARGEST_FROM_STRANGERS + 1)
    page = visitor(lab.app)
    for path in (
        "/api/host/status",
        "/api/host/jobs/claim",
        "/api/host/jobs/1/fail",
        "/api/host/jobs/1/x/result",
    ):
        for token in ("x", lab.host(path).token):  # a host's other messages are small too
            reply = page.post(path, content=body, headers={"Authorization": f"Bearer {token}"})
            assert reply.status_code == 413, path
    assert page.put("/api/host/jobs/1/result", content=body).status_code == 401


def test_the_host_works_from_outside_too(lab):
    host = lab.host()
    host.http = visitor(lab.app)
    job = host.claim()
    assert host.beat(job) and host.ask("GET", f"/jobs/{job.id}/files", lease=job.lease_id).status_code == 200
    assert host.send(job, lab.extraction()).status_code == 204
    assert lab.jobs() == {"demo 1": ("done", 1)}


def test_a_host_token_opens_nothing_else(lab):
    host = lab.host()
    page = visitor(lab.app, **{"authorization": f"Bearer {host.token}", LEASE_HEADER: "x"})
    for path in ("/", "/accounts", "/tokens", "/api/me", "/api/projects", "/api/projects/demo/cache"):
        assert page.get(path).status_code == 403, path
