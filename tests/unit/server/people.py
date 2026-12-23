"""People who use the server in tests."""

import re

from fastapi.testclient import TestClient

from plank.server.api import accounts
from plank.server.api.accounts import TokenKind

PASSWORD = "correct horse battery"


class Person:
    """`page` is their browser, already signed in. `token` makes the header a program sends."""

    def __init__(self, app, name, *roles):
        self.name, db = name, app.state.db
        with db.write() as con:
            self.id = accounts.create_person(con, name, set(roles), "test")
            self.link = accounts.make_link(con, self.id, 24, "test")
        accounts.choose_password(db, self.link, PASSWORD)
        self.page = browser(app)
        assert self.page.post("/sign-in", data={"name": name, "password": PASSWORD}).status_code == 303

    def token(self, kind=TokenKind.FILES) -> dict:
        reply = self.page.post("/tokens", data={"name": "test", "kind": kind})
        return {"Authorization": f"Bearer {re.search(r'plank_[^<]+', reply.text)[0]}"}


def browser(app) -> TestClient:
    """Like a browser: keeps cookies and says which site a form came from."""
    return TestClient(
        app, headers={"origin": "http://testserver"}, follow_redirects=False, raise_server_exceptions=False
    )
