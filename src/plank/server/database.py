"""The SQLite database: opening it, transactions and its tables.

WAL mode lets people read while someone writes. Only one write happens at a time, and that is what makes two
pushes at the same moment safe.
"""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

Connection = sqlite3.Connection

# Each entry runs once, in order. Never change an old one: databases already have it. Add a new one.
MIGRATIONS = [
    # 1: accounts (docs/accounts.md)
    """
    CREATE TABLE people (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL UNIQUE,  -- lower case, so that Ana and ana are one person
        password TEXT,                  -- scrypt hash; NULL until the person chooses one
        created_at TEXT NOT NULL,
        disabled_at TEXT                -- set instead of deleting, so that history keeps the name
    );
    CREATE TABLE roles (
        person INTEGER NOT NULL REFERENCES people,
        role TEXT NOT NULL CHECK (role IN ('admin', 'designer', 'programmer')),
        PRIMARY KEY (person, role)
    );
    CREATE TABLE sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES people,
        secret_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES people,
        secret_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person INTEGER NOT NULL REFERENCES people,
        name TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('files', 'ai')),
        secret_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        cancelled_at TEXT
    );
    """,
    # 2: projects and released versions
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        id_key TEXT NOT NULL UNIQUE,      -- lower case; the id and the folder become names on Windows
        folder TEXT NOT NULL,
        folder_key TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL CHECK (kind IN ('design', 'library')),
        created_by INTEGER NOT NULL REFERENCES people,
        created_at TEXT NOT NULL
    );
    -- A row here is the release record. Until it is committed, nobody can see the version.
    CREATE TABLE versions (
        project TEXT NOT NULL REFERENCES projects,
        number INTEGER NOT NULL,
        base INTEGER,
        manifest TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL,
        message TEXT NOT NULL,
        person INTEGER NOT NULL REFERENCES people,
        released_at TEXT NOT NULL,
        files INTEGER NOT NULL,
        bytes INTEGER NOT NULL,
        PRIMARY KEY (project, number)
    );
    -- Which contents belong to released versions. Only these can be downloaded.
    CREATE TABLE version_files (
        sha256 TEXT NOT NULL,
        project TEXT NOT NULL,
        number INTEGER NOT NULL,
        size INTEGER NOT NULL,
        PRIMARY KEY (sha256, project, number),
        FOREIGN KEY (project, number) REFERENCES versions
    ) WITHOUT ROWID;
    CREATE TRIGGER versions_stay BEFORE UPDATE ON versions
        BEGIN SELECT RAISE(ABORT, 'released versions never change'); END;
    CREATE TRIGGER versions_are_kept BEFORE DELETE ON versions
        BEGIN SELECT RAISE(ABORT, 'released versions never change'); END;
    CREATE TRIGGER version_files_stay BEFORE UPDATE ON version_files
        BEGIN SELECT RAISE(ABORT, 'released versions never change'); END;
    CREATE TRIGGER version_files_are_kept BEFORE DELETE ON version_files
        BEGIN SELECT RAISE(ABORT, 'released versions never change'); END;
    """,
    # 3: check-out
    """
    CREATE TABLE locks (
        project TEXT NOT NULL REFERENCES projects,
        path_key TEXT NOT NULL,
        path TEXT NOT NULL,
        person INTEGER NOT NULL REFERENCES people,
        since TEXT NOT NULL,
        PRIMARY KEY (project, path_key)  -- one person at a time
    );
    """,
    # 4: whether Inventor had checked the design for missing files before the push
    """
    ALTER TABLE versions ADD COLUMN references_checked INTEGER NOT NULL DEFAULT 0;
    """,
    # 5: Windows hosts, and the versions they must read (docs/server-host-protocol.md)
    """
    CREATE TABLE hosts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL,
        secret_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_seen_at TEXT,
        cancelled_at TEXT,
        status TEXT                     -- the last HostStatus it sent, as JSON
    );
    CREATE UNIQUE INDEX one_host_per_name ON hosts (name_key) WHERE cancelled_at IS NULL;
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project TEXT NOT NULL,
        number INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed')),
        attempt INTEGER NOT NULL DEFAULT 0,  -- how many have started
        host INTEGER REFERENCES hosts,       -- who has it, or had it last
        lease_hash TEXT,                     -- kept when done, to recognise the same result sent twice
        lease_ends_at TEXT,
        step TEXT,
        reason TEXT,                         -- why the last attempt failed
        queued_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        UNIQUE (project, number),
        FOREIGN KEY (project, number) REFERENCES versions ON DELETE CASCADE
    );
    """,
    # 6: proposed edits (docs/edits.md), and jobs that apply one. A job no longer needs to be the only one of
    # its version: an edit job works on the files of the version that its proposal was made on
    """
    CREATE TABLE proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project TEXT NOT NULL REFERENCES projects,
        base INTEGER NOT NULL,              -- the released version it was made on
        operations TEXT NOT NULL,           -- JSON, as plank.shared.edits checked it
        reason TEXT NOT NULL,
        person INTEGER NOT NULL REFERENCES people,
        by_ai INTEGER NOT NULL,             -- sent with an AI tool's token
        proposed_at TEXT NOT NULL,
        state TEXT NOT NULL
            CHECK (state IN ('proposed', 'approved', 'ready', 'accepted', 'rejected', 'failed')),
        approved_by INTEGER REFERENCES people,
        approved_at TEXT,
        manifest TEXT,                      -- the proposed version, once the host applied the operations
        files TEXT,                         -- JSON: the changed files, with their hashes before and after
        read_back TEXT,                     -- JSON: what Inventor held after each operation
        decided_by INTEGER REFERENCES people,
        decided_at TEXT,
        version INTEGER,                    -- the version that an accepted proposal became
        FOREIGN KEY (project, base) REFERENCES versions
    );
    CREATE INDEX proposals_of_project ON proposals (project, state);
    CREATE TABLE new_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project TEXT NOT NULL,
        number INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed')),
        attempt INTEGER NOT NULL DEFAULT 0,
        host INTEGER REFERENCES hosts,
        lease_hash TEXT,
        lease_ends_at TEXT,
        step TEXT,
        reason TEXT,
        queued_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        proposal INTEGER REFERENCES proposals,  -- NULL for a reading
        FOREIGN KEY (project, number) REFERENCES versions ON DELETE CASCADE
    );
    INSERT INTO new_jobs (id, project, number, state, attempt, host, lease_hash, lease_ends_at, step, reason,
        queued_at, started_at, finished_at)
        SELECT id, project, number, state, attempt, host, lease_hash, lease_ends_at, step, reason, queued_at,
        started_at, finished_at FROM jobs;
    DROP TABLE jobs;
    ALTER TABLE new_jobs RENAME TO jobs;
    CREATE UNIQUE INDEX one_reading_per_version ON jobs (project, number) WHERE proposal IS NULL;
    CREATE UNIQUE INDEX one_job_per_proposal ON jobs (proposal) WHERE proposal IS NOT NULL;
    """,
]


KEPT_OPEN = 8  # connections. Opening one took most of the time of a short question


class Database:
    def __init__(self, file: Path):
        self.file = file
        self._idle: list[Connection] = []  # open, and in no transaction
        self._lock = threading.Lock()

    def close(self) -> None:
        """Close what is kept open. The database can still be used afterwards."""
        with self._lock:
            idle, self._idle = self._idle, []
        for connection in idle:
            connection.close()

    def __del__(self):
        for connection in getattr(self, "_idle", ()):
            connection.close()

    def prepare(self) -> None:
        """Create the database, or bring an older one up to date. Call once when the program starts."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        connection = self._open()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            for number, script in enumerate(MIGRATIONS, start=1):
                connection.execute("BEGIN IMMEDIATE")
                done = connection.execute("PRAGMA user_version").fetchone()[0]
                if done > len(MIGRATIONS):
                    raise RuntimeError(f"{self.file} was made by a newer Plank. Update Plank here.")
                if number > done:
                    for statement in _statements(script):
                        connection.execute(statement)
                    connection.execute(f"PRAGMA user_version = {number}")
                connection.execute("COMMIT")
        finally:
            connection.close()

    @contextmanager
    def read(self) -> Iterator[Connection]:
        """Everything read inside sees the database as it was at one moment."""
        with self._transaction("BEGIN") as connection:
            yield connection

    @contextmanager
    def write(self) -> Iterator[Connection]:
        """All changes inside are saved together, or none if anything fails. One at a time."""
        with self._transaction("BEGIN IMMEDIATE") as connection:
            yield connection

    @contextmanager
    def _transaction(self, begin: str) -> Iterator[Connection]:
        with self._lock:
            connection = self._idle.pop() if self._idle else None
        connection = connection or self._open()
        try:
            connection.execute(begin)
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            connection.close()  # undoes everything, and a connection with a problem is never used again
            raise
        with self._lock:
            if len(self._idle) < KEPT_OPEN:
                self._idle.append(connection)
                return
        connection.close()

    def _open(self) -> Connection:
        # isolation_level=None: we begin and commit ourselves. FastAPI may finish a request on another thread.
        connection = sqlite3.connect(self.file, timeout=15, isolation_level=None, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")  # a released version survives a power cut
        return connection


def _statements(script: str) -> Iterator[str]:
    """Split a script. Python's executescript would commit half way through a migration."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
