"""Connections that are kept open between questions."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from plank.server import database
from plank.server.database import Database


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "plank.sqlite3")
    db.prepare()
    with db.write() as con:
        con.execute("CREATE TABLE notes (text TEXT UNIQUE)")
    yield db
    db.close()


def notes(db):
    with db.read() as con:
        return [row["text"] for row in con.execute("SELECT text FROM notes ORDER BY text")]


def test_a_connection_is_used_again(db):
    with db.read() as first:
        pass
    with db.read() as second:
        assert second is first


def test_a_failed_change_leaves_nothing_behind(db):
    with pytest.raises(ZeroDivisionError), db.write() as con:
        con.execute("INSERT INTO notes VALUES ('half')")
        raise ZeroDivisionError
    assert notes(db) == []
    with pytest.raises(sqlite3.IntegrityError), db.write() as con:
        con.execute("INSERT INTO notes VALUES ('a')")
        con.execute("INSERT INTO notes VALUES ('a')")
    with db.write() as con:
        con.execute("INSERT INTO notes VALUES ('b')")
    assert notes(db) == ["b"]


def test_what_another_program_writes_is_seen(db):
    assert notes(db) == []
    other = Database(db.file)
    with other.write() as con:
        con.execute("INSERT INTO notes VALUES ('theirs')")
    other.close()
    assert notes(db) == ["theirs"]


def test_many_at_once(db):
    def add(number):
        with db.write() as con:
            con.execute("INSERT INTO notes VALUES (?)", (f"{number:03d}",))
        return len(notes(db))

    with ThreadPoolExecutor(20) as threads:
        list(threads.map(add, range(100)))
    assert len(notes(db)) == 100 and len(db._idle) <= database.KEPT_OPEN
