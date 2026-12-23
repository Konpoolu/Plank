"""Commands for the Windows host: python -m plank.host --help"""

import argparse
import getpass
import logging
import os
import signal
import sys
import tempfile
from pathlib import Path

import yaml
from pydantic import ValidationError

from plank.host.extract import EXTRACTOR_VERSION
from plank.host.extract.errors import Refused, Unreachable
from plank.host.extract.server import Server
from plank.host.extract.watchdog import READER
from plank.host.extract.worker import Worker
from plank.host.settings import HostSettings, load_settings
from plank.host.sign_in import NotPrivate, SignIn, load_sign_in, safe_address, save_sign_in
from plank.shared.jobs import HostStatus
from plank.shared.log import start_logging

log = logging.getLogger("plank.host")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m plank.host", description="Plank on the Windows PC.")
    parser.add_argument("--settings", type=Path, help="a file with settings that differ from the defaults")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="read designs for the server until it is stopped")
    run_command.add_argument("--until-empty", action="store_true", help="stop when no design is waiting")
    # For tests and demonstrations without Inventor: every design gives this extraction.json
    run_command.add_argument("--fake-reader", type=Path, help=argparse.SUPPRESS)
    commands.add_parser("sign-in", help="connect this PC to the server with a host token")
    options = parser.parse_args(arguments)
    try:
        settings = load_settings(options.settings)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
        print(f"The settings cannot be used: {error}", file=sys.stderr)
        return 1
    if options.command == "sign-in":
        return sign_in(settings)
    reader = READER
    if options.fake_reader:
        reader = (*READER, "--fake-reader", str(options.fake_reader.resolve()))
    return run(settings, reader, options.until_empty)


def sign_in(settings: HostSettings) -> int:
    suggested = f" [{settings.server}]" if settings.server else ""
    try:
        typed = input(f"Address of the Plank server{suggested}: ").strip()
        address = safe_address(typed or settings.server or "")
        token = getpass.getpass("Host token (it stays hidden while you paste it): ").strip()
        found = SignIn(server=address, token=token)
        server = Server(found)
        try:
            server.status(HostStatus(
                worker_version=EXTRACTOR_VERSION, inventor_running=False, signed_in=None, inventor_build=None
            ))  # fmt: skip
        finally:
            server.close()
    except ValidationError as error:  # the whole message would show the token
        print(error.errors()[0]["msg"], file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    except Unreachable:
        print(f"No Plank server answers at {address}. Check the address and the network.", file=sys.stderr)
        return 1
    except Refused as error:
        print(f"The server did not accept this: {error} Use a host token, not a person's.", file=sys.stderr)
        return 1
    try:
        save_sign_in(settings.data_folder, found)
    except (NotPrivate, OSError) as error:
        print(f"Not signed in. {error}", file=sys.stderr)
        return 1
    print(f"Signed in to {found.server}. Start the worker with: python -m plank.host run")
    return 0


def run(settings: HostSettings, reader: tuple[str, ...] = READER, until_empty: bool = False) -> int:
    log_file = start_logging("host", settings.log_folder, console=sys.stderr is not None)  # pythonw has none
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it writes a line for every request
    only_one = _only_one_worker()
    if only_one is None:
        log.error("Another Plank worker already runs on this PC, so this one stops.")
        return 1
    found = load_sign_in(settings.data_folder)
    if found is None:
        log.error("This PC is not signed in. Run: python -m plank.host sign-in")
        return 1
    for name in ("SIGTERM", "SIGBREAK"):  # treat them as Ctrl+C, so that Inventor is closed too
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)
    try:
        worker = Worker(settings, found, reader)
        worker.run(until_empty)
        if until_empty:
            print("", *(worker.history or ["No design was waiting."]), "Finished.", sep="\n")
    except KeyboardInterrupt:
        log.info("stopped by the user")
    except Exception:
        log.exception("the worker stopped. Log: %s", log_file)
        return 1
    finally:
        only_one.close()
    return 0


def _only_one_worker():
    """Two would change each other's active Inventor project. Returns the lock, or None if it is taken.

    One file for this Windows user, wherever the data folder is. The lock ends with the program, also when it
    is killed.
    """
    file = (Path(tempfile.gettempdir()) / "plank-host.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file


if __name__ == "__main__":
    sys.exit(main())
