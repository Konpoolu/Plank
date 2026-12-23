"""The queue of the Windows host: versions to read, and approved proposals to apply (docs/edits.md).

A host that claims a job gets a lease: a secret that ends after LEASE_SECONDS unless heartbeats renew it. Only
the lease in force can change the job, so a host that was away too long cannot disturb the one that took over.
Heartbeats cannot hold a job longer than LONGEST_ATTEMPT. No timer watches the leases. Whoever claims a job or
looks at the status first tidies up those that ended.

Functions that take a connection run inside the caller's transaction. SQLite allows one writer at a time, and
that is why two hosts never get the same job.

What a host writes (steps, reasons) is kept only with its hidden characters made visible. They could turn the
text around them on the portal's page, or hide something from people that AI tools would read.

Never log what a host sends (steps, reasons): it can hold names and values from the CAD.
"""

import logging
from datetime import datetime, timedelta
from sqlite3 import Row

from pydantic import TypeAdapter, ValidationError

from plank.server import clock
from plank.server.api.accounts import Caller
from plank.server.cache.text import visible
from plank.server.clock import stamp
from plank.server.credentials import new_secret, secret_matches
from plank.server.database import Connection, Database
from plank.server.errors import Refused
from plank.server.files import versions
from plank.server.files.versions import version_id, version_number
from plank.shared.api import ProjectKind
from plank.shared.jobs import LEASE_SECONDS, MAX_ATTEMPTS, HostStatus, JobState
from plank.shared.manifest import LibraryVersion
from plank.shared.schema import VersionId

log = logging.getLogger("plank.server.jobs")

HOST_WENT_AWAY = (
    "The Windows host stopped answering while it read this version. Check that the host is on, signed in and"
    " connected."
)
# The worker reads at most twice, 15 minutes each, with some minutes to close Inventor: about 40 minutes. The
# rest is for the first download of a large library (14 GB takes 95 minutes at 20 Mbit/s). What was downloaded
# stays on the host, so a second attempt needs less.
LONGEST_ATTEMPT = timedelta(hours=3)
TOOK_TOO_LONG = (
    f"The Windows host worked on this version for {LONGEST_ATTEMPT.total_seconds() / 3600:g} hours without"
    " finishing. Look at its window or log to see where it stops."
)

# Edits first, because a person waits for each and they are quick. Then the newest version of each project
# before older ones, then the most recently released first
_NEXT = """
    SELECT jobs.* FROM jobs JOIN versions USING (project, number) WHERE state = 'queued'
    ORDER BY proposal IS NOT NULL DESC,
        number = (SELECT max(number) FROM versions AS v WHERE v.project = jobs.project) DESC,
        released_at DESC, jobs.id DESC
    LIMIT 1
"""


# --- For the host -------------------------------------------------------------------------------------


def save_status(con: Connection, host: Caller, status: HostStatus) -> None:
    con.execute(
        "UPDATE hosts SET last_seen_at = ?, status = ? WHERE id = ?",
        (stamp(), status.model_dump_json(), host.id),
    )


def claim(db: Database, host: Caller) -> tuple[Row, str] | None:
    """Give this host the next job and a new lease, or None if there is nothing to do."""
    tidy_up(db)
    with db.read() as con:  # most claims find nothing, and need not wait for a turn to write
        if con.execute(_NEXT).fetchone() is None:
            return None
    with db.write() as con:
        found = con.execute(_NEXT).fetchone()
        if found is None:
            return None  # another host was quicker
        lease, lease_hash = new_secret()
        con.execute(
            "UPDATE jobs SET state = 'running', attempt = attempt + 1, host = ?, lease_hash = ?,"
            " lease_ends_at = ?, step = NULL, started_at = ?, finished_at = NULL WHERE id = ?",
            (host.id, lease_hash, _lease_end(), stamp(), found["id"]),
        )
        job = _job(con, found["id"])
    log.info("%s takes %s, attempt %s", host.name, _name(job), job["attempt"])
    return job, lease


def renew(con: Connection, job: int, lease: str, host: Caller, step: str) -> bool:
    """A sign of life: the lease starts again. False if the job is no longer this host's."""
    if not _holds(_job(con, job), lease, host):
        return False
    con.execute(
        "UPDATE jobs SET lease_ends_at = ?, step = ? WHERE id = ?", (_lease_end(), visible(step), job)
    )
    return True


def need_lease(con: Connection, job: int, lease: str, host: Caller) -> Row:
    """The job, if this host still holds it. Every message about a job passes here first."""
    row = _job(con, job)
    if not _holds(row, lease, host):
        raise Refused(
            409,
            "lease_lost",
            "This job is no longer yours: its lease ended, or someone else has it. Drop it and claim a new"
            " one.",
        )
    return row


def already_delivered(con: Connection, job: int, lease: str, host: Caller) -> bool:
    """This host finished the job with this lease, and sends its result again because the reply was lost."""
    row = _job(con, job)
    return row is not None and row["state"] == JobState.DONE and _same_lease(row, lease, host)


def finish(con: Connection, job: int, lease: str, host: Caller) -> None:
    row = need_lease(con, job, lease, host)
    con.execute(
        "UPDATE jobs SET state = 'done', step = NULL, reason = NULL, lease_ends_at = NULL, finished_at = ?"
        " WHERE id = ?",
        (stamp(), job),
    )
    log.info("%s is done", _name(row))


def fail(con: Connection, job: int, lease: str, host: Caller, reason: str) -> bool:
    """End this attempt. Returns whether the job will be tried again."""
    return _end_attempt(con, need_lease(con, job, lease, host), reason)


def design_and_libraries(con: Connection, job: Row) -> list[tuple[str, int]]:
    """The versions whose files the job needs: the design first, then the libraries it was built with."""
    libraries = con.execute(
        "SELECT json_extract(manifest, '$.libraries') FROM versions WHERE project = ? AND number = ?",
        (job["project"], job["number"]),
    ).fetchone()[0]
    pinned = TypeAdapter(list[LibraryVersion]).validate_json(libraries)
    return [(job["project"], job["number"]), *((x.project, version_number(x.version)) for x in pinned)]


def need_file_of_job(con: Connection, job: Row, sha256: str) -> None:
    """The host may download the files of its job and nothing else."""
    places = con.execute("SELECT project, number FROM version_files WHERE sha256 = ?", (sha256,))
    if {tuple(row) for row in places}.isdisjoint(design_and_libraries(con, job)):
        raise Refused(404, "no_file", "This job has no such file. Only its own files can be downloaded.")


# --- For people ---------------------------------------------------------------------------------------


def tidy_up(db: Database) -> None:
    """End the attempts whose lease is over. Reads first, because there is almost never one."""
    running = "SELECT * FROM jobs WHERE state = 'running'"
    with db.read() as con:
        if not any(_why_over(job) for job in con.execute(running)):
            return
    with db.write() as con:
        for job in con.execute(running).fetchall():
            if why := _why_over(job):
                _end_attempt(con, job, why)


def manifest_hashes(con: Connection, project: str) -> list[tuple[str, str]]:
    """Every released version, newest first, with the hash of its manifest."""
    rows = con.execute(
        "SELECT number, manifest_sha256 FROM versions WHERE project = ? ORDER BY number DESC", (project,)
    )
    return [(version_id(row["number"]), row["manifest_sha256"]) for row in rows]


def job_of(con: Connection, project: str, number: int) -> Row | None:
    """The reading of a version. Edit jobs that work on its files are not counted."""
    return con.execute(
        "SELECT * FROM jobs WHERE project = ? AND number = ? AND proposal IS NULL", (project, number)
    ).fetchone()


def queue_again(db: Database, project: str, version: str | None) -> str:
    """Queue a version that has no job, or whose job has ended. Returns which version it is."""
    tidy_up(db)
    with db.write() as con:
        number = _find_design_version(con, project, version)
        job = job_of(con, project, number)
        if job and job["state"] == JobState.RUNNING:
            raise Refused(
                409,
                "running",
                f"The Windows host is reading {project} {version_id(number)} right now. Wait until it is"
                f" done. If the host was switched off, this works again {LEASE_SECONDS} seconds later.",
            )
        con.execute("INSERT INTO jobs (project, number, state, queued_at) VALUES (?, ?, 'queued', ?)"
                    " ON CONFLICT (project, number) WHERE proposal IS NULL"
                    " DO UPDATE SET state = 'queued', attempt = 0, host = NULL,"
                    " lease_hash = NULL, lease_ends_at = NULL, step = NULL, reason = NULL,"
                    " queued_at = excluded.queued_at, started_at = NULL, finished_at = NULL",
                    (project, number, stamp()))  # fmt: skip
    log.info("the server command queued %s %s", project, version_id(number))
    return version_id(number)


def _find_design_version(con: Connection, project: str, version: str | None) -> int:
    found = next((p for p in versions.list_projects(con) if p.id == project), None)
    if found is None:
        raise Refused(404, "no_project", f"There is no project named {project}. Check the name.")
    if found.kind == ProjectKind.LIBRARY:
        raise Refused(
            400, "library", f"{project} is a parts library. It is read together with the designs that use it."
        )
    if found.latest is None:
        raise Refused(404, "no_version", f"{project} has no versions yet. Push it first.")
    if version is None:
        return version_number(found.latest)
    try:
        TypeAdapter(VersionId).validate_python(version)
    except ValidationError:
        raise Refused(400, "bad_version", f"'{version}' is not a version. Write it like v0003.") from None
    versions.manifest_text(con, project, version)  # refuses a version that does not exist
    return version_number(version)


# --- Steps --------------------------------------------------------------------------------------------


def _job(con: Connection, job: int) -> Row | None:
    return con.execute("SELECT * FROM jobs WHERE id = ?", (job,)).fetchone()


def _name(job: Row) -> str:
    if job["proposal"] is not None:
        return f"proposal {job['proposal']} of {job['project']}"
    return f"reading {job['project']} {version_id(job['number'])}"


def _lease_end() -> str:
    return stamp(hours=LEASE_SECONDS / 3600)


def _same_lease(job: Row, lease: str, host: Caller) -> bool:
    if job["host"] != host.id or job["lease_hash"] is None:
        return False
    return secret_matches(lease, job["lease_hash"])


def _holds(job: Row | None, lease: str, host: Caller) -> bool:
    if job is None or job["state"] != JobState.RUNNING or _why_over(job):
        return False
    return _same_lease(job, lease, host)


def _why_over(job: Row) -> str | None:
    """Why the attempt of a running job has ended, or None while its lease holds."""
    if clock.now() - datetime.fromisoformat(job["started_at"]) >= LONGEST_ATTEMPT:
        return TOOK_TOO_LONG
    left = datetime.fromisoformat(job["lease_ends_at"]) - clock.now()
    # Far more than a whole lease left: the server's clock was set back, and would keep a dead host's job
    if left <= timedelta(0) or left > timedelta(seconds=2 * LEASE_SECONDS):
        return HOST_WENT_AWAY
    return None


def _end_attempt(con: Connection, job: Row, reason: str) -> bool:
    """Back to the queue, or failed for good after MAX_ATTEMPTS. Earlier versions keep their cache."""
    again = job["attempt"] < MAX_ATTEMPTS
    state, finished = (JobState.QUEUED, None) if again else (JobState.FAILED, stamp())
    con.execute(
        "UPDATE jobs SET state = ?, reason = ?, step = NULL, lease_hash = NULL, lease_ends_at = NULL,"
        " finished_at = ? WHERE id = ?",
        (state, visible(reason), finished, job["id"]),
    )
    if not again and job["proposal"] is not None:
        con.execute("UPDATE proposals SET state = 'failed' WHERE id = ?", (job["proposal"],))
    what = "it will be tried again" if again else "given up. Read the reason in the portal"
    log.warning("attempt %s of %s failed; %s", job["attempt"], _name(job), what)
    return again
