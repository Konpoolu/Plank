"""How the CAD cache of a design compares with its newest push, in words for people and AI tools, and how the
Windows hosts are doing."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import ValidationError

from plank.server import clock
from plank.server.cache import MANIFEST, CacheFolder
from plank.server.cache.text import visible
from plank.server.database import Connection, Database
from plank.server.errors import Refused
from plank.server.files import versions
from plank.server.files.versions import version_number
from plank.server.jobs import queue
from plank.shared.api import CacheStatus, ProjectKind
from plank.shared.jobs import HostStatus, JobState

SILENT_AFTER = timedelta(minutes=3)  # a host reports every 30 seconds

# The reason of a failure is not repeated here, because it can hold text from the CAD
_WHY = {
    JobState.QUEUED: "is queued: it waits for the Windows host to read it",
    JobState.RUNNING: "is running: the Windows host reads it right now",
    JobState.FAILED: "failed: the Windows host could not read it. The status of the CAD cache says why",
    JobState.DONE: "was read, but its files are missing. An admin can run the extract command for it",
    None: "was never read. An admin can run the extract command for it",
}


def cache_status(db: Database, folder: CacheFolder, project: str) -> CacheStatus:
    queue.tidy_up(db)
    with db.read() as con:
        found = next((p for p in versions.list_projects(con) if p.id == project), None)
        if found is None:
            raise Refused(404, "no_project", f"There is no project named {project}. Check the name.")
        if found.kind == ProjectKind.LIBRARY:
            notice = f"{project} is a parts library. Its parts are described in the designs that use it."
            return CacheStatus(project=project, latest=found.latest, current=None, state=None, notice=notice)
        if found.latest is None:
            return CacheStatus(project=project, latest=None, current=None, state=None)
        job = queue.job_of(con, project, version_number(found.latest))
        released = queue.manifest_hashes(con, project)
    current = next((v for v, sha256 in released if _is_of(folder, project, v, sha256)), None)
    state = JobState(job["state"]) if job else None
    return CacheStatus(
        project=project,
        latest=found.latest,
        current=current,
        state=state,
        step=job["step"] if state == JobState.RUNNING else None,
        reason=job["reason"] if state == JobState.FAILED else None,
        notice=_notice(current, found.latest, state),
    )


def notice_for(status: CacheStatus, version: str) -> str | None:
    """What must stand above the CAD.md of `version`, or None if nothing newer is missing."""
    if status.notice is None or version == status.latest:
        return None
    return _notice(version, status.latest, status.state)


def has_cache(db: Database, folder: CacheFolder, project: str, version: str) -> bool:
    """Whether this released version can be shown."""
    with db.read() as con:
        released = dict(queue.manifest_hashes(con, project))
    return version in released and _is_of(folder, project, version, released[version])


def readable_versions(db: Database, folder: CacheFolder, project: str) -> list[str]:
    """Every released version that can be shown, newest first."""
    with db.read() as con:
        released = queue.manifest_hashes(con, project)
    return [version for version, sha256 in released if _is_of(folder, project, version, sha256)]


def _is_of(folder: CacheFolder, project: str, version: str, manifest_sha256: str) -> bool:
    """False for a cache of a lost version whose number was given out again after a restored backup."""
    return folder.read(project, version, MANIFEST) == manifest_sha256


def _notice(shown: str | None, latest: str, state: JobState | None) -> str | None:
    if shown is None:
        return f"There is no CAD.md yet. Version {latest} {_WHY[state]}."
    if shown == latest:
        return None
    return f"This describes {shown}, not the newest version {latest}, which {_WHY[state]}."


# --- For the portal's first page ----------------------------------------------------------------------


def all_designs(db: Database, folder: CacheFolder) -> list[CacheStatus]:
    """Every design that has a version. Libraries are read together with the designs that use them."""
    with db.read() as con:
        projects = versions.list_projects(con)
    designs = [p.id for p in projects if p.kind == ProjectKind.DESIGN and p.latest]
    return [cache_status(db, folder, design) for design in designs]


@dataclass(frozen=True)
class HostHealth:
    name: str
    text: str
    is_fine: bool


def all_hosts(con: Connection) -> list[HostHealth]:
    rows = con.execute("SELECT * FROM hosts WHERE cancelled_at IS NULL ORDER BY name_key").fetchall()
    return [_health(row["name"], row["last_seen_at"], row["status"]) for row in rows]


def _health(name: str, seen: str | None, status: str | None) -> HostHealth:
    if seen is None or status is None:
        return HostHealth(name, "has never connected. Start the worker on it.", False)
    last = datetime.fromisoformat(seen)
    if clock.now() - last > SILENT_AFTER:
        when = f"{last:%Y-%m-%d %H:%M} UTC"
        text = f"has been silent since {when}. Check that it is on, signed in to Windows and connected."
        return HostHealth(name, text, False)
    try:
        told = HostStatus.model_validate_json(status)
    except ValidationError:  # kept by an older Plank
        return HostHealth(name, "is connected.", True)
    if told.problem:
        return HostHealth(name, f"takes no work: {visible(told.problem)}", False)
    return HostHealth(name, "is reading a design." if told.job_id else "is ready.", True)
