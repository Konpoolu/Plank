import logging

import pytest
from plank_lab import ROBOT, Lab, Pc

from plank.client import pull, push
from plank.client import server as client_server


@pytest.fixture(autouse=True)
def put_logging_back():
    """Every command starts logging for the whole process."""
    root = logging.getLogger()
    before = root.handlers[:]
    yield
    for handler in [h for h in root.handlers if h not in before]:
        root.removeHandler(handler)
        handler.close()


@pytest.fixture(autouse=True)
def no_inventor_running(monkeypatch):
    """The tests must not depend on whether Inventor is open on this PC."""
    monkeypatch.setattr(pull, "files_in_inventor", set)
    monkeypatch.setattr(push, "unsaved_in_inventor", set)
    monkeypatch.setattr(pull, "make_project_file", lambda workspace, progress: None)


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(client_server, "WAITS", (0.1, 0.2))


@pytest.fixture
def lab(tmp_path, request):
    lab = Lab(tmp_path, own_process=request.node.get_closest_marker("own_process") is not None)
    lab.start()
    yield lab
    lab.kill()


@pytest.fixture
def ana(lab):
    """A designer who has pushed the robot once."""
    ana = Pc(lab, "Ana")
    ana.write(ROBOT)
    ana.ok("create", "robot", "27ABC Robot")
    ana.ok("push", "-m", "first")
    return ana


@pytest.fixture
def ben(lab, ana):
    """Another designer, with Ana's first version."""
    ben = Pc(lab, "Ben")
    ben.ok("pull", "robot")
    return ben
