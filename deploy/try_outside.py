"""Try a Plank server from outside: push and pull made-up files, compare every one, and show real speeds.

    python deploy/try_outside.py https://server.example.ts.net

Run it on a PC with the file manager installed, connected through a phone's hotspot. How to prepare and clean
up: docs/server-setup.md. It needs a token of the kind "File manager", which it asks for and does not keep.
"""

import argparse
import getpass
import hashlib
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from plank.client.errors import Problem
from plank.client.home import SignIn
from plank.client.server import Server
from plank.shared.api import NewProject, NewVersion, ProjectKind
from plank.shared.manifest import Manifest, ManifestFile

PROJECT, FOLDER = "connection-test", "Connection test"
MB = 1_000_000


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Push and pull made-up files, and measure it.")
    parser.add_argument("server", help="such as https://server.example.ts.net")
    parser.add_argument("--small", type=int, default=300, help="how many small files of 50 KB")
    parser.add_argument("--large-mb", type=int, default=460, help="size of the large file; 0 for none")
    options = parser.parse_args(arguments)
    size = (options.small * 50_000 + options.large_mb * MB) / MB
    folder = Path(tempfile.mkdtemp(prefix="plank-connection-test-"))
    faults = _CountFaults()
    logging.getLogger("plank.client.server").addHandler(faults)
    try:
        if shutil.disk_usage(folder).free < 3 * size * MB:
            raise Problem(f"This needs {3 * size:.0f} MB of free disk space on this PC.")
        print(
            f"This sends {size:.0f} MB and gets it back: about {2 * size:.0f} MB of mobile data, and more if"
        )
        print("the connection breaks, because a file that did not arrive whole is sent again.")
        print(f"The server keeps the {size:.0f} MB in the project '{PROJECT}'. Versions cannot be deleted.")
        if input("Type yes to start: ").strip().lower() != "yes":
            print("Nothing was sent.")
            return 1
        token = getpass.getpass("Token (it stays hidden while you paste it): ").strip()
        _run(Server(SignIn(server=options.server, token=token)), folder, options, faults)
    except Problem as problem:
        print(f"\nFAILED. {problem.message}", *problem.files, sep="\n  ")
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        print("\nThe made-up files on this PC are deleted. Now cancel the token on the server's Tokens page.")
    return 0


def _run(server: Server, folder: Path, options, faults: "_CountFaults") -> None:
    print(f"Signed in to {server.address} as {server.me().name}. Making the files...")
    sent, back = folder / "sent", folder / "back"
    run = time.strftime("%Y%m%d-%H%M%S")  # other names every time, so that an earlier run is never in the way
    small = [_make(sent, f"{run}/small {n:04}.ipt", 50_000) for n in range(options.small)]
    large = [_make(sent, f"{run}/large.ipt", options.large_mb * MB)] if options.large_mb else []

    found = next((p for p in server.projects() if p.id == PROJECT), None)
    if found is None:
        found = server.create_project(NewProject(id=PROJECT, folder=FOLDER, kind=ProjectKind.LIBRARY))
    if found.latest:  # this version replaces the files of the last run
        old = server.manifest(PROJECT, found.latest)
        server.check_out(PROJECT, [file.path for file in old.files], found.latest)
    manifest = Manifest(
        project=PROJECT, folder=FOLDER, base_version=found.latest, top_assembly=None, files=small + large
    )
    new = NewVersion(manifest=manifest, message="Connection test with made-up files")
    missing = set(server.check(new).missing)
    if missing != {file.sha256 for file in small + large}:
        raise Problem("The server already has some of the files, so this would not measure anything.")

    parts = [(f"{len(small)} small files", small), (f"1 file of {options.large_mb} MB", large)]
    rows = []
    for name, files in parts:
        rows.append(_timed(f"push {name}", files, lambda f, moved: server.upload(sent / f.path, f, moved)))
    version = server.release(new)
    listed = server.manifest(PROJECT, version.version)
    if listed.files != manifest.files:
        raise Problem("The server's list of files is not the list that was sent.")
    (back / run).mkdir(parents=True)
    for name, files in parts:
        rows.append(_timed(f"pull {name}", files, lambda f, moved: server.download(f, back / f.path, moved)))

    print("Comparing every file...")
    wrong = [f.path for f in manifest.files if _sha256(back / f.path) != f.sha256]
    if wrong:
        raise Problem("These files came back different:", wrong)
    print(
        f"\nWORKS. All {len(manifest.files)} files came back exactly as they were sent ({version.version})."
    )
    for name, size, seconds in filter(None, rows):
        print(f"  {name:22} {size / MB:7.1f} MB in {seconds:7.1f} s = {size / MB / seconds:6.2f} MB/s")
    print(f"  The connection broke {faults.count} times; Plank tried again by itself.")


def _make(folder: Path, path: str, size: int) -> ManifestFile:
    """Random contents, so that nothing can be compressed or be on the server already."""
    target, found = folder / path, hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as opened:
        for start in range(0, size, MB):
            piece = os.urandom(min(MB, size - start))
            opened.write(piece)
            found.update(piece)
    return ManifestFile(path=path, size=size, sha256=found.hexdigest())


def _timed(name: str, files: list[ManifestFile], move) -> tuple[str, int, float] | None:
    """Move files four at a time, as the file manager does."""
    if not files:
        return None
    total, done, lock = sum(file.size for file in files), 0, threading.Lock()

    def moved(count: int) -> None:
        nonlocal done
        with lock:
            done += count
            print(f"\r{name}: {done * 100 // total}%   ", end="", flush=True)

    def one(file: ManifestFile) -> None:
        move(file, moved)

    started = time.monotonic()
    with ThreadPoolExecutor(4) as threads:
        list(threads.map(one, files))
    seconds = time.monotonic() - started
    print(f"\r{name}: done in {seconds:.1f} s")
    return name, total, seconds


def _sha256(path: Path) -> str:
    with path.open("rb") as opened:
        return hashlib.file_digest(opened, "sha256").hexdigest()


class _CountFaults(logging.Handler):
    """The file manager logs each network fault before it tries again."""

    count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += record.getMessage().startswith("network fault")


if __name__ == "__main__":
    sys.exit(main())
