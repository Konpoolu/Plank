"""Check-out: one person at a time may change a file that is already in a version.

CAD files cannot be merged, so the lock is taken before the work. A push is refused if it changes or removes a
file that the pusher has not checked out. New files need no lock.
"""

import logging

from plank.server.api.accounts import Caller
from plank.server.clock import stamp
from plank.server.database import Connection
from plank.server.errors import Refused
from plank.shared.api import Lock
from plank.shared.manifest import Manifest
from plank.shared.paths import same_file_key

log = logging.getLogger("plank.server.files")


def list_locks(con: Connection, project: str) -> list[Lock]:
    rows = con.execute(
        "SELECT path, name, since FROM locks JOIN people ON people.id = locks.person WHERE project = ?"
        " ORDER BY path_key",
        (project,),
    )
    return [Lock(path=row["path"], person=row["name"], since=row["since"]) for row in rows]


def check_out(
    con: Connection,
    project: str,
    paths: list[str],
    latest: Manifest | None,
    base: Manifest | None,
    caller: Caller,
) -> None:
    """Lock all of these files, or none. `base` is the version the designer has, `latest` the newest."""
    newest = _contents(latest)
    unknown = [path for path in paths if same_file_key(path) not in newest]
    if unknown:
        raise Refused(
            404,
            "not_in_version",
            "These files are not in the newest version, so they cannot be reserved. New files do not"
            " need it: just push them.",
            unknown,
        )
    refuse_held(con, project, {same_file_key(path) for path in paths}, caller)
    have = _contents(base)
    old = [path for path in paths if have.get(same_file_key(path)) != newest[same_file_key(path)]]
    if old:
        raise Refused(
            409,
            "stale_base",
            "Someone released newer versions of these files after you last pulled. Pull first, so that you do"
            " not work on old ones.",
            old,
        )
    con.executemany(
        "INSERT INTO locks (project, path_key, path, person, since) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT DO NOTHING",  # already mine
        [(project, same_file_key(path), path, caller.id, stamp()) for path in paths],
    )
    log.info("%s checked out %s files of %s", caller.name, len(paths), project)


def undo_check_out(con: Connection, project: str, paths: list[str], caller: Caller) -> None:
    con.executemany(
        "DELETE FROM locks WHERE project = ? AND path_key = ? AND person = ?",
        [(project, same_file_key(path), caller.id) for path in paths],
    )
    log.info("%s gave back %s files of %s", caller.name, len(paths), project)


def release_for(con: Connection, project: str, path: str, admin: Caller) -> None:
    """An admin ends someone else's check-out, for example after they left."""
    key = (project, same_file_key(path))
    row = con.execute(
        "SELECT name FROM locks JOIN people ON people.id = locks.person WHERE project = ? AND path_key = ?",
        key,
    ).fetchone()
    if row is None:
        raise Refused(404, "no_lock", "That file is no longer reserved. Reload the page.")
    con.execute("DELETE FROM locks WHERE project = ? AND path_key = ?", key)
    log.info("%s released a file of %s that %s had checked out", admin.name, project, row["name"])


def changed_keys(before: Manifest | None, after: Manifest) -> set[str]:
    """Files of the version `before` that `after` changes or leaves out."""
    new = _contents(after)
    return {key for key, sha256 in _contents(before).items() if new.get(key) != sha256}


def need_own_locks(con: Connection, project: str, changed: set[str], caller: Caller) -> None:
    refuse_held(con, project, changed, caller)
    mine = {
        row["path_key"]
        for row in con.execute(
            "SELECT path_key FROM locks WHERE project = ? AND person = ?", (project, caller.id)
        )
    }
    if changed - mine:
        raise Refused(
            409,
            "not_checked_out",
            "This push changes files that you have not reserved. Your files are untouched and nothing was"
            " pushed. Reserve them or leave them out, then push again.",
            sorted(changed - mine)[:50],
        )


def after_release(con: Connection, project: str, changed: set[str]) -> None:
    """What was released no longer needs its lock. Other check-outs stay."""
    con.executemany(
        "DELETE FROM locks WHERE project = ? AND path_key = ?", [(project, key) for key in changed]
    )


def refuse_held(con: Connection, project: str, keys: set[str], caller: Caller | None) -> None:
    """Refuse if someone else has one of these files checked out; with caller None, anyone at all."""
    held = [
        f"{row['path']} ({row['name']}, since {row['since'][:10]})"
        for row in con.execute(
            "SELECT path_key, path, name, since FROM locks JOIN people ON people.id = locks.person"
            " WHERE project = ? AND person != ? ORDER BY path_key",
            (project, caller.id if caller else 0),
        )
        if row["path_key"] in keys
    ]
    if held:
        raise Refused(
            409,
            "locked",
            "Someone has reserved these files, so they cannot be changed now. Nothing was changed."
            " Ask them to push or to give the files back. An admin can release them too.",
            held[:50],
        )


def _contents(manifest: Manifest | None) -> dict[str, str]:
    return {same_file_key(file.path): file.sha256 for file in manifest.files} if manifest else {}
