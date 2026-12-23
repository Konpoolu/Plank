"""Commands for whoever runs the server: python -m plank.server --help"""

import argparse
import logging
import sys
from pathlib import Path

import uvicorn
import yaml

from plank.server.api import accounts
from plank.server.api.accounts import Role
from plank.server.api.app import create_app
from plank.server.database import Database
from plank.server.errors import Refused
from plank.server.files import backup, versions
from plank.server.jobs import queue
from plank.server.portal.pages import link_address
from plank.server.settings import ServerSettings, load_settings
from plank.shared.log import start_logging

log = logging.getLogger("plank.server")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m plank.server", description="The Plank server.")
    parser.add_argument("--settings", type=Path, help="a file with settings that differ from the defaults")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="start the server")
    admin = commands.add_parser("create-admin", help="make the first admin, or give an admin a new link")
    admin.add_argument("name")
    admin.add_argument("--designer", action="store_true", help="a new admin who also pushes CAD")
    host = commands.add_parser("create-host", help="make the token of a Windows PC that runs Inventor")
    host.add_argument("name")
    gone = commands.add_parser("cancel-host", help="stop a Windows PC's token at once")
    gone.add_argument("name")
    wanted = commands.add_parser("extract", help="have a design read by Inventor, also when it was before")
    wanted.add_argument("project")
    wanted.add_argument("version", nargs="?", help="such as v0003; otherwise the newest")
    empty = commands.add_parser("delete-project", help="delete a project that has no versions")
    empty.add_argument("project")
    ready = commands.add_parser("prepare-backup", help="mark backup_folder, once, with the drive connected")
    ready.add_argument(
        "--same-disk", action="store_true", help="allow it on the disk with the CAD; for tests"
    )
    commands.add_parser("backup", help="copy the database and the CAD files to backup_folder")
    again = commands.add_parser("restore-backup", help="fill an empty data_folder from backup_folder")
    again.add_argument("--snapshot", help="an older one, such as plank-20261215-030000.sqlite3")
    options = parser.parse_args(arguments)

    try:
        settings = load_settings(options.settings)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
        print(f"The settings cannot be used: {error}", file=sys.stderr)
        return 1
    # Commands log beside the server, which keeps only its own newest logs
    log_file = start_logging("server" if options.command == "run" else "command", settings.log_folder)
    try:
        if options.command == "run":
            run(settings, log_file)
        elif options.command == "create-admin":
            create_admin(settings, options.name, options.designer)
        elif options.command == "create-host":
            create_host(settings, options.name)
        elif options.command == "cancel-host":
            cancel_host(settings, options.name)
        elif options.command == "extract":
            extract(settings, options.project, options.version)
        elif options.command == "delete-project":
            delete_project(settings, options.project)
        elif options.command == "prepare-backup":
            print(f"Backups will go to {backup.prepare(settings, options.same_disk)}")
        elif options.command == "backup":
            print(_describe("Backed up", backup.back_up(settings)))
        else:
            report = backup.bring_back(settings, options.snapshot)
            print(_describe("Restored", report))
            if report.damaged:
                print("These could not be restored, because the backup of them is damaged:", *report.damaged)
                return 1
    except Refused as error:
        log.error("%s: %s %s", options.command, error.message, error.files)
        print(error.message, *error.files, sep="\n", file=sys.stderr)
        return 1
    except OSError as error:
        if options.command == "run":
            raise
        log.exception("%s stopped", options.command)
        print(
            f"The disk refused: {error}. Is it full, or was the drive unplugged? Log: {log_file}",
            file=sys.stderr,
        )
        return 1
    return 0


def _describe(what: str, report: backup.Report) -> str:
    text = (
        f"{what} {report.database} with {report.files} files. {report.copied} of them were copied,"
        f" {report.bytes_copied / 1e6:.1f} MB."
    )
    log.info("%s", text)
    return text


def run(settings: ServerSettings, log_file: Path) -> None:
    uvicorn.run(
        create_app(settings, log_file),
        host=settings.address,
        port=settings.port,
        access_log=False,  # it writes whole addresses, which can hold one-time links. See api/guard.py
        log_config=None,  # so that uvicorn's messages go to our log file
        server_header=False,
        # Otherwise a restart waits for every open reply of Claude Code and every download, until systemd ends
        # it after 90 seconds. The file manager goes on by itself where it was
        timeout_graceful_shutdown=15,
        # Tailscale runs on this computer and tells us the visitor's address and that they used HTTPS. From
        # any other computer these headers are ignored, because anyone could write them.
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )


def create_admin(settings: ServerSettings, name: str, designer: bool) -> None:
    """Whoever can run commands on the server can already read its files, so this asks for no password."""
    db = _database(settings)
    by = "the server command"
    with db.write() as con:
        person = accounts.find_person(con, name)
        if person is None:
            roles = {Role.ADMIN, Role.DESIGNER} if designer else {Role.ADMIN}
            person = accounts.create_person(con, name, roles, by)
        elif not any(p["id"] == person and Role.ADMIN in p["roles"] for p in accounts.list_people(con)):
            raise Refused(409, "not_admin", f"{name} exists and is not an admin. Use another name.")
        link = accounts.make_link(con, person, settings.link_hours, by)
    print(f"\nOpen this link within {settings.link_hours} hours to choose a password. It works once:")
    print(f"  {link_address(settings, link)}\n")


def create_host(settings: ServerSettings, name: str) -> None:
    with _database(settings).write() as con:
        token = accounts.create_host(con, name, "the server command")
    print("\nPut this token in the settings of the Windows host. It is shown only now:")
    print(f"  {token}\n")


def cancel_host(settings: ServerSettings, name: str) -> None:
    with _database(settings).write() as con:
        accounts.cancel_host(con, name, "the server command")
    print(f"The host {name} is cancelled. Its token no longer works.")


def extract(settings: ServerSettings, project: str, version: str | None) -> None:
    """For versions from before there were jobs, failed ones, and a cache lost with the old disk."""
    queued = queue.queue_again(_database(settings), project, version)
    print(f"{project} {queued} is queued. The Windows host reads it as soon as it is free.")


def delete_project(settings: ServerSettings, project: str) -> None:
    with _database(settings).write() as con:
        versions.delete_empty_project(con, project)
    print(f"The empty project {project} is deleted. Its name and its folder name can be used again.")


def _database(settings: ServerSettings) -> Database:
    db = Database(settings.database_file)
    db.prepare()
    return db


if __name__ == "__main__":
    sys.exit(main())
