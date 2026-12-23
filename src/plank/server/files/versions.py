"""Projects and their released versions.

A version exists from the moment its row in `versions` is committed, and everything that has to be true is
checked in that same transaction. SQLite allows one such transaction at a time, so of two pushes made from
the same base the second finds that it is out of date.
"""

import logging

from plank.server.api.accounts import Caller
from plank.server.clock import stamp
from plank.server.database import Connection, Database
from plank.server.errors import Refused
from plank.server.files import locks
from plank.server.files.store import FileStore
from plank.shared.api import CheckReply, NewProject, NewVersion, Project, ProjectKind, Restore, Version
from plank.shared.convention import FileRules
from plank.shared.manifest import Manifest
from plank.shared.paths import same_file_key
from plank.shared.schema import canonical_json

log = logging.getLogger("plank.server.files")


def version_id(number: int | None) -> str | None:
    return None if number is None else f"v{number:04d}"


def version_number(version: str | None) -> int | None:
    return None if version is None else int(version[1:])


# --- Projects -----------------------------------------------------------------------------------------


def create_project(con: Connection, new: NewProject, caller: Caller) -> Project:
    if new.folder.startswith("."):
        raise Refused(400, "bad_folder", "A project folder cannot start with a dot. Choose another name.")
    keys = (new.id.casefold(), same_file_key(new.folder))
    taken = con.execute("SELECT id, folder FROM projects WHERE id_key = ? OR folder_key = ?", keys).fetchone()
    if taken:
        raise Refused(
            409,
            "project_exists",
            f"Project {taken['id']} already exists, with the folder '{taken['folder']}'. Pull it instead,"
            " or choose another project name and another folder name.",
        )
    con.execute(
        "INSERT INTO projects (id, id_key, folder, folder_key, kind, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (new.id, keys[0], new.folder, keys[1], new.kind, caller.id, stamp()),
    )
    log.info("%s created the project %s", caller.name, new.id)
    return Project(**new.model_dump(), latest=None)


def delete_empty_project(con: Connection, project: str) -> None:
    """Only one without any version, so no CAD can be lost. Its name and folder name are free again."""
    _project(con, project)
    if (latest := _latest(con, project)) is not None:
        raise Refused(
            409,
            "has_versions",
            f"{project} has versions, up to {version_id(latest)}. Only an empty project can be deleted.",
        )
    con.execute("DELETE FROM locks WHERE project = ?", (project,))
    con.execute("DELETE FROM projects WHERE id = ?", (project,))
    log.info("the empty project %s was deleted", project)


def list_projects(con: Connection) -> list[Project]:
    rows = con.execute(
        "SELECT id, folder, kind, (SELECT max(number) FROM versions WHERE project = projects.id) AS latest"
        " FROM projects ORDER BY id_key"
    )
    return [
        Project(id=r["id"], folder=r["folder"], kind=r["kind"], latest=version_id(r["latest"])) for r in rows
    ]


def _project(con: Connection, project: str):
    row = con.execute("SELECT * FROM projects WHERE id = ?", (project,)).fetchone()
    if row is None:
        raise Refused(404, "no_project", f"There is no project named {project}. Check the name.")
    return row


# --- Reading versions ---------------------------------------------------------------------------------


_VERSION = (
    "SELECT number, base, message, name, released_at, files, bytes, references_checked FROM versions"
    " JOIN people ON people.id = versions.person WHERE project = ?"
)


def _version(row) -> Version:
    return Version(
        version=version_id(row["number"]),
        base_version=version_id(row["base"]),
        message=row["message"],
        pushed_by=row["name"],
        released_at=row["released_at"],
        files=row["files"],
        bytes=row["bytes"],
        references_checked=row["references_checked"],
    )


def list_versions(con: Connection, project: str) -> list[Version]:
    _project(con, project)
    return [_version(row) for row in con.execute(f"{_VERSION} ORDER BY number DESC", (project,))]


def manifest_text(con: Connection, project: str, version: str) -> str:
    """The manifest exactly as it was released."""
    _project(con, project)
    row = con.execute(
        "SELECT manifest FROM versions WHERE project = ? AND number = ?", (project, version_number(version))
    ).fetchone()
    if row is None:
        raise Refused(404, "no_version", f"{project} has no version {version}. Look in its history.")
    return row["manifest"]


def latest_manifest(con: Connection, project: str) -> Manifest | None:
    _project(con, project)
    number = _latest(con, project)
    return read_manifest(con, project, version_id(number)) if number else None


def read_manifest(con: Connection, project: str, version: str) -> Manifest:
    return Manifest.model_validate_json(manifest_text(con, project, version))


def need_released(con: Connection, sha256: str) -> None:
    """Refuse a download unless a released version holds these contents."""
    if con.execute("SELECT 1 FROM version_files WHERE sha256 = ? LIMIT 1", (sha256,)).fetchone() is None:
        raise Refused(404, "no_file", "No released version holds this file. Pull again for the newest list.")


# --- Pushing ------------------------------------------------------------------------------------------


def check_push(
    con: Connection, store: FileStore, rules: FileRules, project: str, new: NewVersion, caller: Caller
) -> CheckReply:
    """Before uploading: refuse what could not be released anyway, and name the contents we lack."""
    if _already_released(con, project, new.manifest, caller) is None:
        _check(con, project, new.manifest, caller)
        changed = locks.changed_keys(latest_manifest(con, project), new.manifest)
        locks.need_own_locks(con, project, set(filter(rules.needs_check_out, changed)), caller)
    sizes = {file.sha256: file.size for file in new.manifest.files}
    missing = [sha256 for sha256, size in sizes.items() if not store.has(sha256, size)]
    return CheckReply(missing=sorted(missing))


def release(
    db: Database, store: FileStore, rules: FileRules, project: str, new: NewVersion, caller: Caller
) -> Version:
    """Check everything again and release the version, all in one transaction."""
    store.save_to_disk()  # before the record, so that a power cut cannot leave a version without its files
    manifest = new.manifest
    with db.write() as con:
        again = _already_released(con, project, manifest, caller)
        if again is not None:
            return again
        _check(con, project, manifest, caller)
        changed = locks.changed_keys(latest_manifest(con, project), manifest)
        locks.need_own_locks(con, project, set(filter(rules.needs_check_out, changed)), caller)
        version = _record(con, store, project, new, caller)
        locks.after_release(con, project, changed)
    log.info("%s released %s %s with %s files", caller.name, project, version.version, version.files)
    return version


def restore(
    db: Database, store: FileStore, project: str, version: str, wanted: Restore, caller: Caller
) -> Version:
    """Release the files of an old version again, as the newest one. The old version itself stays as it was.

    It needs no check-out, because replacing files is its purpose, but it never overrules someone else's.
    """
    with db.write() as con:
        old = read_manifest(con, project, version)
        manifest = old.model_copy(update={"base_version": wanted.base_version})
        again = _already_released(con, project, manifest, caller)
        if again is not None:
            return again
        _check(con, project, manifest, caller)
        latest = latest_manifest(con, project)
        if _contents(latest) == _contents(manifest):
            raise Refused(409, "same_files", f"The newest version already is the same as {version}.")
        changed = locks.changed_keys(latest, manifest)
        locks.refuse_held(con, project, changed, caller)
        was = con.execute(f"{_VERSION} AND number = ?", (project, version_number(version))).fetchone()
        new = NewVersion(
            manifest=manifest, message=wanted.message, references_checked=was["references_checked"]
        )
        released = _record(con, store, project, new, caller)
        locks.after_release(con, project, changed)
    log.info("%s restored %s %s as %s", caller.name, project, version, released.version)
    return released


def release_accepted_edit(
    con: Connection, store: FileStore, project: str, manifest: Manifest, message: str, caller: Caller
) -> Version:
    """Release a proposal's manifest as the next version, inside the caller's transaction (docs/edits.md).

    Like a restore, it needs no check-out but never changes a file that anyone has checked out, the caller too
    (decision 72), because their copy would then be out of date.
    """
    _check(con, project, manifest, caller)
    latest = latest_manifest(con, project)
    changed = locks.changed_keys(latest, manifest)
    locks.refuse_held(con, project, changed, None)
    checked = con.execute(
        "SELECT references_checked FROM versions WHERE project = ? AND number = ?",
        (project, version_number(manifest.base_version)),
    ).fetchone()[0]
    released = _record(
        con,
        store,
        project,
        NewVersion(manifest=manifest, message=message, references_checked=checked),
        caller,
    )
    locks.after_release(con, project, changed)
    return released


def latest_number(con: Connection, project: str) -> int | None:
    return _latest(con, project)


def find_project(con: Connection, project: str):
    """The project's row. Refuses one that does not exist."""
    return _project(con, project)


def _contents(manifest: Manifest) -> tuple:
    """What a version gives to whoever pulls it."""
    return manifest.files, manifest.top_assembly, manifest.libraries


def _record(con: Connection, store: FileStore, project: str, new: NewVersion, caller: Caller) -> Version:
    """Write the release record. Everything else has been checked."""
    manifest = new.manifest
    sizes = {file.sha256: file.size for file in manifest.files}
    missing = [file.path for file in manifest.files if not store.has(file.sha256, file.size)]
    if missing:
        raise Refused(
            409,
            "files_missing",
            "The server does not have every file of this version yet. Push again to send the rest.",
            missing[:20],
        )
    number = (_latest(con, project) or 0) + 1
    con.execute(
        "INSERT INTO versions (project, number, base, manifest, manifest_sha256, message, person,"
        " released_at, files, bytes, references_checked) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            project,
            number,
            version_number(manifest.base_version),
            canonical_json(manifest),
            manifest.sha256(),
            new.message,
            caller.id,
            stamp(),
            len(manifest.files),
            sum(file.size for file in manifest.files),
            new.references_checked,
        ),
    )
    con.executemany(
        "INSERT INTO version_files (sha256, project, number, size) VALUES (?, ?, ?, ?)",
        [(sha256, project, number, size) for sha256, size in sizes.items()],
    )
    _start_job(con, project, number)
    row = con.execute(f"{_VERSION} AND number = ?", (project, number)).fetchone()
    return _version(row)


def _start_job(con: Connection, project: str, number: int) -> None:
    """Queue the version for the Windows host, inside the release, so neither exists without the other.

    A parts library has no top assembly to read, so it gets no job. The rest of the queue is in jobs/queue.py.
    """
    con.execute(
        "INSERT INTO jobs (project, number, state, queued_at)"
        " SELECT id, ?, 'queued', ? FROM projects WHERE id = ? AND kind = 'design'",
        (number, stamp(), project),
    )


def _latest(con: Connection, project: str) -> int | None:
    return con.execute("SELECT max(number) FROM versions WHERE project = ?", (project,)).fetchone()[0]


def _already_released(con: Connection, project: str, manifest: Manifest, caller: Caller) -> Version | None:
    """The same push again: its reply was lost on the way, so the client tried once more."""
    row = con.execute(
        f"{_VERSION} AND manifest_sha256 = ? AND person = ?"
        " AND number = (SELECT max(number) FROM versions AS v WHERE v.project = versions.project)",
        (project, manifest.sha256(), caller.id),
    ).fetchone()
    return _version(row) if row else None


def _check(con: Connection, project: str, manifest: Manifest, caller: Caller) -> None:
    """Everything a push must satisfy, apart from its files having arrived."""
    row = _project(con, project)
    if (manifest.project, manifest.folder) != (row["id"], row["folder"]):
        raise Refused(
            400, "wrong_project", f"This push does not match the project {row['id']} in '{row['folder']}'."
        )
    _check_files(manifest)
    if (row["kind"] == ProjectKind.LIBRARY) != (manifest.top_assembly is None):
        raise Refused(400, "top_assembly", "A design needs a top assembly, and a library must not have one.")
    _check_libraries(con, manifest)
    _check_base(con, project, manifest, caller)


def _check_files(manifest: Manifest) -> None:
    if not manifest.files:
        raise Refused(400, "no_files", "This push has no files. Check that you chose the right folder.")
    files = {same_file_key(file.path) for file in manifest.files}
    for file in manifest.files:
        parts = same_file_key(file.path).split("/")
        if any("/".join(parts[:i]) in files for i in range(1, len(parts))):
            raise Refused(400, "file_and_folder", f"'{file.path}' lies inside a path that is itself a file.")


def _check_libraries(con: Connection, manifest: Manifest) -> None:
    for library in manifest.libraries:
        if _project(con, library.project)["kind"] != ProjectKind.LIBRARY:
            raise Refused(400, "not_a_library", f"{library.project} is a design, not a parts library.")
        manifest_text(con, library.project, library.version)  # refuses a version that does not exist


def _check_base(con: Connection, project: str, manifest: Manifest, caller: Caller) -> None:
    latest = version_id(_latest(con, project))
    if manifest.base_version == latest:
        return
    if latest is None:
        raise Refused(409, "stale_base", f"{project} has no versions yet, so this push cannot follow one.")
    row = con.execute(f"{_VERSION} AND number = ?", (project, version_number(latest))).fetchone()
    if row["name"] == caller.name:
        raise Refused(
            409,
            "stale_base",
            f"You released {latest} of {project} yourself, and this PC does not know it yet: from another PC,"
            " or in a push that arrived although this PC lost the connection. Your files are untouched and"
            " nothing was pushed now. Pull first, then push again.",
        )
    raise Refused(
        409,
        "stale_base",
        f"{row['name']} released {latest} of {project} after you last pulled. Your files are untouched"
        " and nothing was pushed. Pull first, then push again.",
    )
