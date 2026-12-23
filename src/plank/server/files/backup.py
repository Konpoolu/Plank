"""Copies everything the server must not lose to another disk, and brings it back.

BACKUP FOLDER/
  plank-backup.txt      written once by prepare-backup, so that an unplugged drive is noticed
  files/ab/ab12...      the CAD contents, named by their hash as on the server
  databases/*.sqlite3   one copy of the database per backup

Versions never change and contents are never deleted, so one set of files serves every copy of the database.
A copy of the database gets its name last, after the files it refers to, so half a backup never looks
finished.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from plank.server.clock import now
from plank.server.errors import Refused
from plank.server.settings import ServerSettings

log = logging.getLogger("plank.server.backup")

MARKER = "plank-backup.txt"
KEEP = 30  # copies of the database
NAME = re.compile(r"plank-\d{8}-\d{6}\.sqlite3")


@dataclass(frozen=True)
class Report:
    """What one backup or restore did."""

    database: str
    files: int  # that belong to released versions, or to proposals that wait to be accepted
    copied: int
    bytes_copied: int
    damaged: list[str]  # contents that could not be copied whole


def prepare(settings: ServerSettings, same_disk: bool = False) -> Path:
    """Mark a folder as the place for backups. Done once, with the drive connected."""
    folder = _folder(settings)
    if not folder.is_dir():
        raise Refused(409, "no_drive", f"There is no folder {folder}. Connect the backup drive first.")
    if not same_disk and folder.stat().st_dev == settings.data_folder.stat().st_dev:
        raise Refused(
            409,
            "same_disk",
            f"{folder} is on the same disk as the CAD files, so one broken disk would take both. Check that"
            " the backup drive is connected and mounted there.",
        )
    for name in ("files", "databases"):
        (folder / name).mkdir(exist_ok=True)
    (folder / MARKER).write_text(
        "Plank writes its backups here. Do not delete this file.\n", encoding="utf-8"
    )
    return folder


def back_up(settings: ServerSettings) -> Report:
    """Copy the database as it is now, then every file that it refers to and that the backup lacks."""
    folder = _folder(settings)
    if not (folder / MARKER).is_file():
        raise Refused(
            409,
            "no_drive",
            f"The backup drive is not connected: {folder / MARKER} is missing. Nothing was backed up. Connect"
            " it and run the backup again. A new drive needs the command prepare-backup first.",
        )
    name = f"plank-{now():%Y%m%d-%H%M%S}.sqlite3"
    unfinished = folder / "databases" / "unfinished"
    unfinished.unlink(missing_ok=True)
    _copy_database(settings.database_file, unfinished)
    files = [*_files_of(unfinished), *_proposed_files_of(unfinished, settings.file_folder)]
    report = _copy_files(files, settings.file_folder, folder / "files", name, repair=True)
    _wait_for_disk()
    unfinished.replace(folder / "databases" / name)
    _wait_for_disk()
    for old in snapshots(folder)[KEEP:]:
        (folder / "databases" / old).unlink()
    if report.damaged:
        raise Refused(
            500,
            "damaged",
            f"The backup {name} is there, but {len(report.damaged)} CAD files are damaged or missing on the"
            " server and no backup has them. Someone who still has them should push them again. The log"
            " names them.",
            report.damaged[:20],
        )
    done = {"finished": f"{now():%Y-%m-%dT%H:%M:%SZ}", "database": name, "files": report.files}
    (settings.data_folder / "last-backup.json").write_text(json.dumps(done), encoding="utf-8")
    return report


def bring_back(settings: ServerSettings, snapshot: str | None = None) -> Report:
    """Fill an empty data folder from the backup. The database comes last, so half a restore is no server."""
    folder = _folder(settings)
    if settings.database_file.exists():
        raise Refused(
            409,
            "not_empty",
            f"{settings.data_folder} already holds a Plank server, and a restore never overwrites one. Stop"
            f" the server and move that folder away, or name an empty data_folder in the settings.",
        )
    found = snapshots(folder)
    if not found or (snapshot and snapshot not in found):
        raise Refused(404, "no_backup", f"That backup is not in {folder}. These are:", found)
    source = folder / "databases" / (snapshot or found[0])
    settings.data_folder.mkdir(parents=True, exist_ok=True)
    unfinished = settings.database_file.with_suffix(".unfinished")
    unfinished.unlink(missing_ok=True)
    shutil.copyfile(source, unfinished)
    files = [*_files_of(unfinished), *_proposed_files_of(unfinished, folder / "files")]
    report = _copy_files(files, folder / "files", settings.file_folder, source.name)
    _wait_for_disk()
    unfinished.rename(settings.database_file)
    _wait_for_disk()
    return report


def last_backup(settings: ServerSettings) -> datetime | None:
    try:
        done = json.loads((settings.data_folder / "last-backup.json").read_text(encoding="utf-8"))
        return datetime.fromisoformat(done["finished"])
    except (OSError, ValueError, KeyError):
        return None


def snapshots(folder: Path) -> list[str]:
    """The finished copies of the database, newest first."""
    if not (folder / "databases").is_dir():
        return []
    return sorted((f.name for f in (folder / "databases").iterdir() if NAME.fullmatch(f.name)), reverse=True)


# --- Steps --------------------------------------------------------------------------------------------


def _folder(settings: ServerSettings) -> Path:
    if settings.backup_folder is None:
        raise Refused(409, "no_backup_folder", "Set backup_folder in the server's settings first.")
    return settings.backup_folder


def _copy_database(source: Path, target: Path) -> None:
    """SQLite's own way of copying, which is safe while the server is running."""
    if not source.exists():
        raise Refused(404, "no_database", f"There is no Plank database at {source}. Check --settings.")
    with closing(sqlite3.connect(source)) as here, closing(sqlite3.connect(target)) as there:
        here.backup(there)
        there.execute("PRAGMA journal_mode = DELETE")  # one file, without helpers beside it
        if there.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Refused(500, "damaged_database", "The copy of the database is damaged. Tell an admin.")


def _files_of(database: Path) -> list[tuple[str, int]]:
    with closing(sqlite3.connect(database)) as con:
        return con.execute("SELECT DISTINCT sha256, size FROM version_files ORDER BY sha256").fetchall()


def _proposed_files_of(database: Path, store: Path) -> list[tuple[str, int]]:
    """The files of proposals that wait to be accepted. Without one that is gone from `store`: a proposal that
    was rejected since the database was copied takes its files with it, and that is no damage."""
    with closing(sqlite3.connect(database)) as con:
        released = {sha256 for (sha256,) in con.execute("SELECT DISTINCT sha256 FROM version_files")}
        try:
            rows = con.execute("SELECT files FROM proposals WHERE state = 'ready'").fetchall()
        except sqlite3.OperationalError:  # a backup from before there were proposals
            return []
    files = {file["after"]: file["size"] for (written,) in rows for file in json.loads(written)}
    return sorted(
        (sha256, size)
        for sha256, size in files.items()
        if sha256 not in released and (store / sha256[:2] / sha256).exists()
    )


def _copy_files(
    files: list[tuple[str, int]], source: Path, target: Path, database: str, repair: bool = False
) -> Report:
    """Bring `target` up to date. Files already there are read again, because a disk can damage them.

    With `repair`, a file that is damaged in `source` is put right from the good copy in `target`.
    """
    copied = size_copied = 0
    damaged = []
    for sha256, size in files:
        here, there = source / sha256[:2] / sha256, target / sha256[:2] / sha256
        if there.exists():
            if _hash(there) == sha256:
                if repair and not (here.exists() and _hash(here) == sha256):
                    log.warning("%s was damaged and is repaired from the backup", here)
                    _copy_checked(there, here, sha256)
                continue
            log.warning("%s is damaged and is copied again", there)
        if not here.exists() or not _copy_checked(here, there, sha256):
            log.error("%s is missing or damaged", here)
            damaged.append(sha256)
            continue
        copied += 1
        size_copied += size
    return Report(database, len(files), copied, size_copied, damaged)


def _copy_checked(source: Path, target: Path, sha256: str) -> bool:
    """Copy to another name, check the hash of what was read, then rename."""
    target.parent.mkdir(parents=True, exist_ok=True)
    unfinished = target.with_suffix(".unfinished")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as read, unfinished.open("wb") as write:
            while piece := read.read(1_000_000):
                digest.update(piece)
                write.write(piece)
        if digest.hexdigest() != sha256:
            return False
        os.replace(unfinished, target)
        return True
    finally:
        unfinished.unlink(missing_ok=True)


def _hash(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _wait_for_disk() -> None:
    if hasattr(os, "sync"):
        os.sync()
