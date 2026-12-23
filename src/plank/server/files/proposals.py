"""Proposed edits: typed operations that a designer approves, the Windows host applies to a copy, and a
designer accepts as the next version (docs/edits.md, decisions 69 to 73).

A proposal is not a version. Its files are stored like any others, but no released version holds them, so
nobody can download them (rule 7). Accepting releases its manifest as a new version. Rejecting deletes the
files that only it had, so it leaves nothing behind but its row in the history.

Never log operation values, reasons or values read back: they hold CAD values.
"""

import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from sqlite3 import Row

from pydantic import TypeAdapter

from plank.server.api.accounts import Caller
from plank.server.cache import EXTRACTION, CacheFolder
from plank.server.clock import stamp
from plank.server.database import Connection, Database
from plank.server.errors import Refused
from plank.server.files import versions
from plank.server.files.store import FileStore
from plank.server.files.versions import version_id, version_number
from plank.server.jobs import queue, status
from plank.shared.api import LONGEST_MESSAGE, ProjectKind, Version
from plank.shared.convention import Convention, split_parameter, value_problem
from plank.shared.edits import (
    EditedFile,
    EditOrder,
    EditResult,
    NewProposal,
    Operation,
    ReadBack,
    SetParameter,
    SetProperty,
)
from plank.shared.extraction import Document, Extraction, NotExtracted
from plank.shared.manifest import Manifest, ManifestFile
from plank.shared.paths import same_file_key
from plank.shared.schema import canonical_json
from plank.shared.units import UnitKind, kind_of, to_plank

log = logging.getLogger("plank.server.proposals")

MOST_OPEN_PER_PERSON = 20
MOST_OPEN_PER_DESIGN = 50
# The largest value a proposal may set, in Plank's units. Far beyond a robot: it only catches slips
LARGEST = {UnitKind.LENGTH: 10_000.0, UnitKind.ANGLE: 3_600.0, UnitKind.MASS: 1_000.0, UnitKind.NONE: 1e6}
# A plain number: no exponent, no "inf", no expression
NUMBER = re.compile(r"^-?[0-9]{1,9}(\.[0-9]{1,9})?$")

_operations = TypeAdapter(list[Operation])
_files = TypeAdapter(list[EditedFile])
_read_back = TypeAdapter(list[ReadBack])


class State(StrEnum):
    PROPOSED = "proposed"  # checked, waiting for a designer to approve it
    APPROVED = "approved"  # its edit job waits for, or is on, the Windows host
    READY = "ready"  # the host applied it; the proposed version waits to be accepted
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    FAILED = "failed"  # the host could not apply it


OPEN = (State.PROPOSED, State.APPROVED, State.READY)


@dataclass(frozen=True)
class Proposal:
    """One proposal as people and AI tools see it."""

    number: int
    project: str
    base: str
    reason: str
    operations: list[Operation]
    proposed_by: str
    by_ai: bool
    proposed_at: str
    state: State
    approved_by: str | None
    job_step: str | None  # while the host works on it
    job_reason: str | None  # why the host's last attempt failed
    files: list[EditedFile]
    read_back: list[ReadBack]
    decided_by: str | None
    decided_at: str | None
    version: str | None  # what an accepted proposal became
    stale: list[str]  # its files that a newer version changed, while it is not decided (decision 73)


# --- Proposing ----------------------------------------------------------------------------------------


def propose(
    db: Database, cache: CacheFolder, convention: Convention, project: str, new: NewProposal, caller: Caller
) -> int:
    """Check the operations against the version they were made on, and keep them for a designer to approve."""
    with db.read() as con:
        row = versions.find_project(con, project)
        if row["kind"] != ProjectKind.DESIGN:
            raise Refused(400, "library", f"{project} is a parts library. Library parts are never edited.")
        manifest = versions.read_manifest(con, project, new.base_version)  # refuses one that does not exist
    if not status.has_cache(db, cache, project, new.base_version):
        raise Refused(
            409,
            "not_read",
            f"Plank has not read {project} {new.base_version} yet, so it cannot check the edit. Wait until it"
            " is read, or propose it on a version that was.",
        )
    extraction = Extraction.model_validate_json(cache.read(project, new.base_version, EXTRACTION))
    operations = [_whole_path(operation, manifest, convention) for operation in new.operations]
    check_operations(operations, manifest, extraction, convention)
    with db.write() as con:
        _need_room(con, project, caller)
        number = con.execute(
            "INSERT INTO proposals (project, base, operations, reason, person, by_ai, proposed_at, state)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'proposed')",
            (
                project,
                version_number(new.base_version),
                _operations.dump_json(operations).decode(),
                new.reason,
                caller.id,
                caller.is_ai,
                stamp(),
            ),
        ).lastrowid
    how = " with an AI tool" if caller.is_ai else ""
    log.info(
        "%s proposed edit %s of %s%s, %s operation(s)", caller.name, number, project, how, len(new.operations)
    )
    return number


EDITABLE_SUFFIXES = (".ipt", ".iam")


def editable_files(db: Database, project: str, convention: Convention) -> list[str]:
    """The newest version's parts and assemblies that a person may name in an edit, for the form to offer.
    The edit is still checked in full when it is proposed."""
    with db.read() as con:
        manifest = versions.latest_manifest(con, project)
    if manifest is None:
        return []
    return sorted(
        file.path
        for file in manifest.files
        if file.path.lower().endswith(EDITABLE_SUFFIXES)
        and convention.files.needs_check_out(same_file_key(file.path))
    )


def _whole_path(operation: Operation, manifest: Manifest, convention: Convention) -> Operation:
    """The path inside the design's folder. The cache and get_part name a file with the folder in front, as
    Inventor does, so an AI tool often sends it that way (found in the first live try, 2026-12-20). A name
    alone, as in the tables of CAD.md, will do when only one file has it."""
    folder = same_file_key(f"{manifest.folder}/")
    file = same_file_key(operation.file)
    if file in {same_file_key(f.path) for f in manifest.files}:
        return operation
    if file.startswith(folder):
        return operation.model_copy(update={"file": operation.file[len(manifest.folder) + 1 :]})
    ways = {file, *(file + suffix for suffix in EDITABLE_SUFFIXES)}  # get_part's title has no ending
    named = [f.path for f in manifest.files if same_file_key(f.path).rsplit("/", 1)[-1] in ways]
    named = [path for path in named if convention.files.needs_check_out(path)]  # no old copies
    return operation.model_copy(update={"file": named[0]}) if len(named) == 1 else operation


def check_operations(
    operations: list[Operation], manifest: Manifest, extraction: Extraction, convention: Convention
) -> None:
    """Refuse, naming the operation, anything the host could not apply or a person should not have to judge.

    The messages name files and parameters but never repeat a value, because an AI tool may read them.
    """
    files = {same_file_key(file.path) for file in manifest.files}
    documents: dict[str, list[Document]] = defaultdict(list)
    for document in extraction.documents:
        documents[same_file_key(document.path)].append(document)
    seen: dict[tuple[str, str, str], int] = {}
    for place, operation in enumerate(operations, start=1):
        where = f"Operation {place}"
        first = seen.setdefault((operation.op, same_file_key(operation.file), operation.name), place)
        if first != place:
            raise Refused(
                422,
                "twice",
                f"{where}: operation {first} already changes {operation.name} of {operation.file}. Give each"
                " parameter or property one new value.",
            )
        if same_file_key(operation.file) not in files:
            raise Refused(
                422,
                "no_file",
                f"{where}: {manifest.project} has no file {operation.file}. Give its path in the design with"
                " the extension, as the portal's list of files or get_part shows it.",
            )
        if not convention.files.needs_check_out(same_file_key(operation.file)):
            raise Refused(
                422, "not_editable", f"{where}: {operation.file} is in a folder that Inventor fills itself."
            )
        found = documents.get(same_file_key(f"{manifest.folder}/{operation.file}"), [])
        if not found:
            raise Refused(
                422,
                "not_used",
                f"{where}: the top assembly does not use {operation.file}, so Plank has not read it and"
                " cannot check the edit.",
            )
        if len(found) > 1 or found[0].model_state is not None:
            raise Refused(
                422,
                "model_states",
                f"{where}: {operation.file} has several model states. Plank cannot yet edit such a file.",
            )
        if isinstance(operation, SetParameter):
            _check_parameter(where, found[0], operation, convention)
        else:
            _check_property(where, found[0], operation)


def _check_parameter(where: str, document: Document, operation: SetParameter, convention: Convention) -> None:
    parameter = next((p for p in document.parameters if p.name == operation.name), None)
    if parameter is None:
        raise Refused(
            422, "no_parameter", f"{where}: {operation.file} has no user parameter named {operation.name}."
        )
    kind, given = parameter.kind, kind_of(operation.unit)
    if isinstance(parameter.value, NotExtracted):
        raise Refused(
            422, "not_read", f"{where}: Plank could not read {operation.name}, so it cannot check the edit."
        )
    if kind is UnitKind.TEXT:
        if given is not UnitKind.TEXT:
            raise Refused(
                422, "wrong_unit", f'{where}: {operation.name} holds text, so give the unit "text".'
            )
        value: str | float = operation.value
        same = operation.value == parameter.value
    elif kind in LARGEST:
        if given is not kind:
            raise Refused(
                422, "wrong_unit", f"{where}: {operation.name} is a {kind}, so give a unit of {kind}."
            )
        if not NUMBER.match(operation.value):
            raise Refused(
                422, "not_a_number", f"{where}: give {operation.name} a plain number, such as 12.5."
            )
        value = to_plank(float(operation.value), operation.unit)
        if abs(value) > LARGEST[kind]:
            raise Refused(
                422, "too_large", f"{where}: the value for {operation.name} is far too large for a robot."
            )
        same = math.isclose(value, parameter.value, rel_tol=1e-9, abs_tol=1e-9)
    else:
        raise Refused(422, "kind", f"{where}: Plank cannot change a parameter of the kind {kind}.")
    if same:
        raise Refused(422, "same_value", f"{where}: {operation.name} already has this value.")
    parts = split_parameter(operation.name, convention)
    if parts is not None:
        group, _, member = parts
        problem = value_problem(
            parameter.model_copy(update={"value": value}), convention.groups[group][member]
        )
        if problem:
            raise Refused(422, "breaks_convention", f"{where}: the new {operation.name} {problem}.")


def _check_property(where: str, document: Document, operation: SetProperty) -> None:
    if isinstance(document.properties, NotExtracted):
        raise Refused(422, "not_read", f"{where}: Plank could not read the properties of {operation.file}.")
    if document.properties.get(operation.name, "") == operation.value:
        raise Refused(422, "same_value", f"{where}: {operation.name} already has this value.")


def _need_room(con: Connection, project: str, caller: Caller) -> None:
    marks = ",".join("?" * len(OPEN))
    mine = con.execute(
        f"SELECT count(*) FROM proposals WHERE person = ? AND state IN ({marks})", (caller.id, *OPEN)
    ).fetchone()[0]
    if mine >= MOST_OPEN_PER_PERSON:
        raise Refused(429, "too_many", f"You have {mine} open proposals. Wait until some are decided.")
    theirs = con.execute(
        f"SELECT count(*) FROM proposals WHERE project = ? AND state IN ({marks})", (project, *OPEN)
    ).fetchone()[0]
    if theirs >= MOST_OPEN_PER_DESIGN:
        raise Refused(429, "too_many", f"{project} has {theirs} open proposals. Wait until some are decided.")


# --- Reading ------------------------------------------------------------------------------------------

_SELECT = """
    SELECT proposals.*, who.name AS proposer, approver.name AS approver, decider.name AS decider,
        jobs.step AS job_step, jobs.reason AS job_reason
    FROM proposals
    JOIN people AS who ON who.id = proposals.person
    LEFT JOIN people AS approver ON approver.id = proposals.approved_by
    LEFT JOIN people AS decider ON decider.id = proposals.decided_by
    LEFT JOIN jobs ON jobs.proposal = proposals.id
    WHERE proposals.project = ?
"""


def list_for(db: Database, project: str) -> list[Proposal]:
    """Newest first."""
    with db.read() as con:
        versions.find_project(con, project)
        latest = versions.latest_manifest(con, project)
        rows = con.execute(f"{_SELECT} ORDER BY proposals.id DESC", (project,)).fetchall()
        return [_shown(con, row, latest) for row in rows]


def find(db: Database, project: str, number: int) -> Proposal:
    with db.read() as con:
        return _shown(con, _row(con, project, number), versions.latest_manifest(con, project))


def _row(con: Connection, project: str, number: int) -> Row:
    versions.find_project(con, project)
    row = con.execute(f"{_SELECT} AND proposals.id = ?", (project, number)).fetchone()
    if row is None:
        raise Refused(404, "no_proposal", f"{project} has no proposal {number}.")
    return row


def _shown(con: Connection, row: Row, latest: Manifest | None) -> Proposal:
    files = _files.validate_json(row["files"]) if row["files"] else []
    return Proposal(
        number=row["id"],
        project=row["project"],
        base=version_id(row["base"]),
        reason=row["reason"],
        operations=_operations.validate_json(row["operations"]),
        proposed_by=row["proposer"],
        by_ai=bool(row["by_ai"]),
        proposed_at=row["proposed_at"],
        state=State(row["state"]),
        approved_by=row["approver"],
        job_step=row["job_step"],
        job_reason=row["job_reason"],
        files=files,
        read_back=_read_back.validate_json(row["read_back"]) if row["read_back"] else [],
        decided_by=row["decider"],
        decided_at=row["decided_at"],
        version=version_id(row["version"]),
        stale=_stale(con, row, latest) if row["state"] in (State.PROPOSED, State.READY) else [],
    )


def _stale(con: Connection, row: Row, latest: Manifest | None) -> list[str]:
    """The files of a proposal that a newer version changed since it was made."""
    if row["files"]:
        before = {file.path: file.before for file in _files.validate_json(row["files"])}
    else:  # no host has worked on it yet
        base = versions.read_manifest(con, row["project"], version_id(row["base"]))
        then = {same_file_key(file.path): file.sha256 for file in base.files}
        named = {operation.file for operation in _operations.validate_json(row["operations"])}
        before = {path: then.get(same_file_key(path)) for path in sorted(named)}
    now = {same_file_key(file.path): file.sha256 for file in latest.files} if latest else {}
    return [path for path, sha256 in before.items() if now.get(same_file_key(path)) != sha256]


def _refuse_stale(con: Connection, row: Row, latest: Manifest | None, what: str) -> None:
    if stale := _stale(con, row, latest):
        raise Refused(
            409,
            "stale",
            f"A newer version of {row['project']} changed files of this proposal after it was made, so it"
            f" cannot be {what}. Propose the same edit again on the newest version.",
            stale,
        )


# --- Deciding -----------------------------------------------------------------------------------------


def approve(db: Database, project: str, number: int, caller: Caller) -> None:
    """Queue the edit job. From here on the Windows host spends time on it."""
    with db.write() as con:
        row = _need_state(_row(con, project, number), State.PROPOSED, "approved")
        _refuse_stale(con, row, versions.latest_manifest(con, project), "approved")
        con.execute(
            "UPDATE proposals SET state = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
            (caller.id, stamp(), number),
        )
        con.execute(
            "INSERT INTO jobs (project, number, state, queued_at, proposal) VALUES (?, ?, 'queued', ?, ?)",
            (project, row["base"], stamp(), number),
        )
    log.info("%s approved edit %s of %s", caller.name, number, project)


def reject(db: Database, store: FileStore, project: str, number: int, caller: Caller) -> None:
    """Possible before approval, and after the host has finished or given up, never while it works."""
    with db.write() as con:
        row = _row(con, project, number)
        if row["state"] not in (State.PROPOSED, State.READY, State.FAILED):
            raise Refused(409, "cannot_reject", _why_not(row, "rejected"))
        files = _files.validate_json(row["files"]) if row["files"] else []
        con.execute(
            "UPDATE proposals SET state = 'rejected', decided_by = ?, decided_at = ?, manifest = NULL,"
            " files = NULL, read_back = NULL WHERE id = ?",
            (caller.id, stamp(), number),
        )
    # After the commit: a file must never be gone while a record still names it. In a new transaction, because
    # a push that was released in between may have the same contents
    with db.write() as con:
        unused = [file.after for file in files if not _still_used(con, file.after, number)]
        for sha256 in unused:
            store.path(sha256).unlink(missing_ok=True)
    log.info("%s rejected edit %s of %s; %s file(s) deleted", caller.name, number, project, len(unused))


def _still_used(con: Connection, sha256: str, number: int) -> bool:
    released = con.execute("SELECT 1 FROM version_files WHERE sha256 = ? LIMIT 1", (sha256,)).fetchone()
    other = con.execute(
        "SELECT 1 FROM proposals WHERE id != ? AND files LIKE ? LIMIT 1", (number, f"%{sha256}%")
    ).fetchone()
    return released is not None or other is not None


def accept(db: Database, store: FileStore, project: str, number: int, caller: Caller) -> Version:
    """Release the proposed files on top of the newest version, if no newer version changed them."""
    store.save_to_disk()
    with db.write() as con:
        row = _need_state(_row(con, project, number), State.READY, "accepted")
        latest = versions.latest_manifest(con, project)
        files = _files.validate_json(row["files"])
        _refuse_stale(con, row, latest, "accepted")
        newest = version_id(versions.latest_number(con, project))
        manifest = _replaced(latest, files).model_copy(update={"base_version": newest})
        message = f"Proposal {number} by {row['proposer']}: {row['reason']}"[:LONGEST_MESSAGE]
        released = versions.release_accepted_edit(con, store, project, manifest, message, caller)
        con.execute(
            "UPDATE proposals SET state = 'accepted', decided_by = ?, decided_at = ?, version = ?"
            " WHERE id = ?",
            (caller.id, stamp(), version_number(released.version), number),
        )
    log.info("%s accepted edit %s of %s as %s", caller.name, number, project, released.version)
    return released


def _need_state(row: Row, wanted: State, doing: str) -> Row:
    if row["state"] != wanted:
        raise Refused(409, "wrong_state", _why_not(row, doing))
    return row


def _why_not(row: Row, doing: str) -> str:
    return f"Proposal {row['id']} is {row['state']}, so it cannot be {doing} now. Reload the page to see why."


def _replaced(manifest: Manifest, files: list[EditedFile]) -> Manifest:
    new = {same_file_key(file.path): file for file in files}
    kept = [
        ManifestFile(path=f.path, size=new[k].size, sha256=new[k].after)
        if (k := same_file_key(f.path)) in new
        else f
        for f in manifest.files
    ]
    return manifest.model_copy(update={"files": kept})


# --- The edit job on the Windows host -----------------------------------------------------------------


def order_of(con: Connection, job: Row) -> EditOrder:
    operations = con.execute("SELECT operations FROM proposals WHERE id = ?", (job["proposal"],)).fetchone()[
        0
    ]
    return EditOrder(proposal=job["proposal"], operations=_operations.validate_json(operations))


def need_edit_job(con: Connection, job: int, lease: str, host: Caller) -> Row:
    row = queue.need_lease(con, job, lease, host)
    if row["proposal"] is None:
        raise Refused(409, "not_an_edit", "This job reads a version. Only an edit job may send files.")
    return row


def receive_result(db: Database, store: FileStore, job: int, result: EditResult, host: Caller) -> None:
    """The host changed exactly the files that the operations name, each from the version's own contents."""
    with db.write() as con:
        if queue.already_delivered(con, job, result.lease_id, host):
            return  # the reply was lost, and the host sent it again
        row = need_edit_job(con, job, result.lease_id, host)
        order = order_of(con, row)
        base = versions.read_manifest(con, row["project"], version_id(row["number"]))
        _check_result(order, base, version_id(row["number"]), result, store)
        con.execute(
            "UPDATE proposals SET state = 'ready', manifest = ?, files = ?, read_back = ? WHERE id = ?",
            (
                canonical_json(_replaced(base, result.files)),
                _files.dump_json(result.files).decode(),
                _read_back.dump_json(result.read_back).decode(),
                order.proposal,
            ),
        )
        queue.finish(con, job, result.lease_id, host)


def _check_result(
    order: EditOrder, base: Manifest, version: str, result: EditResult, store: FileStore
) -> None:
    targets = {same_file_key(operation.file) for operation in order.operations}
    sent = [same_file_key(file.path) for file in result.files]
    if len(set(sent)) != len(sent) or set(sent) != targets:
        raise Refused(
            422,
            "wrong_files",
            "An edit must change exactly the files that its operations name. Nothing was kept.",
        )
    before = {same_file_key(file.path): file.sha256 for file in base.files}
    for file in result.files:
        if before.get(same_file_key(file.path)) != file.before:
            raise Refused(422, "wrong_base", f"{file.path} was not edited from the files of {version}.")
        if file.after == file.before:
            raise Refused(422, "unchanged", f"Inventor saved {file.path} without changing it.")
        if not store.has(file.after, file.size):
            raise Refused(
                409, "files_missing", f"The server has not received the new {file.path}. Send it first."
            )
    places = [item.operation for item in result.read_back]
    if len(set(places)) != len(places) or any(place >= len(order.operations) for place in places):
        raise Refused(422, "read_back", "The values read back do not match the operations.")
