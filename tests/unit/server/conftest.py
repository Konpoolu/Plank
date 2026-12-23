import logging

import pytest
from people import Person, browser

from plank.server import credentials
from plank.server.api.accounts import Role
from plank.server.api.app import create_app
from plank.server.settings import ServerSettings


@pytest.fixture(autouse=True)
def quick_passwords(monkeypatch):
    """scrypt is slow on purpose, so tests use a cheaper setting."""
    monkeypatch.setattr(credentials, "_N", 16)
    monkeypatch.setattr(credentials, "_NOBODY", f"scrypt$16$8$3${'00' * 16}${'00' * 64}")


@pytest.fixture(autouse=True)
def put_logging_back():
    """Running a command starts logging for the whole process."""
    root = logging.getLogger()
    before = root.handlers[:]
    yield
    for handler in [h for h in root.handlers if h not in before]:
        root.removeHandler(handler)
        handler.close()


@pytest.fixture
def settings(tmp_path):
    return ServerSettings(data_folder=tmp_path / "server", public_url="http://testserver")


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def anyone(app):
    return browser(app)


@pytest.fixture
def admin(app):
    return Person(app, "Ada", Role.ADMIN)


@pytest.fixture
def designer(app, admin):
    return Person(app, "Dev", Role.DESIGNER)


@pytest.fixture
def programmer(app, admin):
    return Person(app, "Pat", Role.PROGRAMMER)
