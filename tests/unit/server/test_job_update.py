"""A database made by the Plank before there were jobs is brought up to date, and nothing in it is lost."""

import sqlite3
from contextlib import closing

from people import PASSWORD, Person, browser
from test_files import FILES, Pusher

from plank.server import database
from plank.server.api import accounts
from plank.server.api.accounts import Role
from plank.server.api.app import create_app
from plank.server.files import versions

TABLES = ["people", "roles", "sessions", "links", "tokens", "projects", "versions", "version_files", "locks"]


def contents(settings):
    with closing(sqlite3.connect(settings.database_file)) as con:
        return {table: con.execute(f"SELECT * FROM {table}").fetchall() for table in TABLES}


def test_a_database_from_before_jobs_keeps_everything(settings, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(database, "MIGRATIONS", database.MIGRATIONS[:4])
        before.setattr(versions, "_start_job", lambda *_: None)
        app = create_app(settings)
        ada, dev = Person(app, "Ada", Role.ADMIN), Person(app, "Dev", Role.DESIGNER)
        with app.state.db.write() as con:
            accounts.make_link(con, ada.id, 24, "test")
        library = Pusher(app, dev, "parts", "Parts")
        library.create("library")
        library.push({"Bolt.ipt": b"bolt"})
        design = Pusher(app, dev)
        design.create()
        assert design.push(FILES).status_code == 200
        assert design.check_out("27ABC-000 Robot.iam").status_code == 204
        with app.state.db.read() as con:
            assert con.execute("PRAGMA user_version").fetchone()[0] == 4
            assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'jobs'").fetchall()
    old = contents(settings)
    assert all(old.values()), "every table must hold something, or this test proves nothing"

    app = create_app(settings)  # the new Plank starts
    assert contents(settings) == old
    with app.state.db.read() as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == len(database.MIGRATIONS)
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            con.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
        )  # old versions wait to be asked for
    # The people, their tokens, their password and the check-out still work
    reply = browser(app).post("/sign-in", data={"name": "Dev", "password": PASSWORD})
    assert reply.status_code == 303
    http = browser(app)
    changed = design.body(FILES | {"27ABC-000 Robot.iam": b"top 2"}, "v0001")
    assert http.put(f"/api/files/{changed['manifest']['files'][0]['sha256']}", content=b"top 2",
                    headers=design.headers).status_code == 204  # fmt: skip
    reply = http.post("/api/projects/robot/versions", json=changed, headers=design.headers)
    assert reply.json()["version"] == "v0002"
    with app.state.db.read() as con:
        assert [tuple(r) for r in con.execute("SELECT project, number, state FROM jobs")] == [
            ("robot", 2, "queued")
        ]


def test_every_migration_ends_completely():
    """An unfinished last statement would be skipped without a word."""
    for script in database.MIGRATIONS:
        assert "".join(database._statements(script)).strip() == script.strip()


def test_starting_twice_changes_nothing(settings):
    create_app(settings)
    before = contents(settings)
    create_app(settings)
    assert contents(settings) == before
