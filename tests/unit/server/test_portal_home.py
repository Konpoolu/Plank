"""The portal's first page: what is read, what failed, and how the Windows computer is doing."""

import pytest
from test_job_queue import JobLab

from plank.server.jobs import status
from plank.shared.jobs import HostStatus


@pytest.fixture
def lab(settings, monkeypatch):
    return JobLab(settings, monkeypatch)


def report(lab, **changes):
    values = {"worker_version": "1", "inventor_running": False, "signed_in": True, "inventor_build": "31"}
    sent = HostStatus(**(values | changes)).model_dump(mode="json")
    assert lab.pc.ask("POST", "/status", json=sent).status_code == 204


def test_before_a_host_is_connected(lab):
    page = lab.dev.page.get("/").text
    assert "None is connected" in page
    assert "nothing yet" in page and "queued" in page and "v0001" in page


def test_health_of_the_host(lab):
    lab.pc = lab.host()
    assert "has never connected" in lab.dev.page.get("/").text
    report(lab)
    assert "is ready." in lab.dev.page.get("/").text
    report(lab, job_id="1")
    assert "is reading a design." in lab.dev.page.get("/").text
    report(lab, problem="<b>Autodesk</b> is signed out")
    page = lab.dev.page.get("/").text
    assert "takes no work: &lt;b&gt;Autodesk" in page and "<b>Autodesk" not in page
    lab.wait(status.SILENT_AFTER.total_seconds() + 5)
    assert "has been silent since" in lab.dev.page.get("/").text
