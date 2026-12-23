"""A real server and real designers' PCs, all in temporary folders."""

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from plank.client import cli
from plank.client.home import SignIn, save_sign_in
from plank.client.server import Server
from plank.host.sign_in import SignIn as HostSignIn
from plank.host.sign_in import save_sign_in as save_host_sign_in
from plank.server.api import accounts
from plank.server.api.accounts import Role, TokenKind
from plank.server.api.app import create_app
from plank.server.database import Database
from plank.server.settings import ServerSettings

REPOSITORY = Path(__file__).parents[2]
FOLDER = "27ABC Robot"
ROBOT = {
    "27ABC-000 Robot.iam": b"top assembly",
    "27ABC-300/27ABC-300 Arm.iam": b"arm",
    "27ABC-300/27ABC-300-001 Plâte été.ipt": b"plate" * 50_000,
    "27ABC-300/Copy of plate.ipt": b"plate" * 50_000,
    "27ABC-400/Empty.ipt": b"",
}


class Lab:
    """The server, listening on a real port.

    It runs inside the test program, which is quick, or in its own process, which can be killed like a power
    cut.
    """

    def __init__(self, folder: Path, own_process: bool = False):
        self.folder, self.own_process = folder, own_process
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.address = f"http://127.0.0.1:{self.port}"
        self.settings = ServerSettings(
            data_folder=folder / "server",
            port=self.port,
            public_url=self.address,
            convention_file=REPOSITORY / "config" / "convention.yaml",
            ai_projects=["demo"],
        )
        self.settings_file = folder / "settings.yaml"
        self.settings_file.write_text(json.dumps(self.settings.model_dump(mode="json")), encoding="utf-8")
        self.db = Database(self.settings.database_file)
        self.db.prepare()
        self.process = self.inside = None

    def start(self) -> None:
        if not self.own_process:
            app = create_app(self.settings)
            self.inside = uvicorn.Server(
                uvicorn.Config(app, port=self.port, log_config=None, access_log=False)
            )
            threading.Thread(target=self.inside.run, daemon=True).start()
            while not self.inside.started:
                time.sleep(0.01)
            return
        command = [sys.executable, "-m", "plank.server", "--settings", str(self.settings_file), "run"]
        self.process = subprocess.Popen(command, cwd=REPOSITORY, stderr=subprocess.DEVNULL)
        for _ in range(300):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(f"{self.address}/sign-in", timeout=5).close()
                return
            time.sleep(0.1)
        raise RuntimeError("the server did not start")

    def kill(self) -> None:
        """In its own process: no goodbye, like pulling the plug."""
        if self.inside:
            self.inside.should_exit = True
            return
        self.process.kill()
        self.process.wait()

    def token(self, name: str, *roles: Role, kind=TokenKind.FILES) -> str:
        with self.db.write() as con:
            person = accounts.find_person(con, name) or accounts.create_person(con, name, set(roles), "test")
            return accounts.create_token(con, accounts.Caller(person, name, frozenset()), "test", kind)

    def versions(self, project="robot") -> int:
        with self.db.read() as con:
            return con.execute("SELECT count(*) FROM versions WHERE project = ?", (project,)).fetchone()[0]

    def log(self) -> str:
        return "".join(f.read_text(encoding="utf-8") for f in self.settings.log_folder.glob("*.log"))


class WindowsHost:
    """The PC with Inventor: the real worker in its own process, with a pretend reading instead of Inventor.

    `reading` is the extraction.json that every design gives. While the file `hold` exists, a worker that was
    started with `held=True` waits inside its reading.
    """

    def __init__(self, lab: Lab, reading: str):
        self.lab, self.folder = lab, lab.folder / "host"
        self.folder.mkdir()
        self.reading, self.hold = self.folder / "reading.json", self.folder / "hold"
        self.reading.write_text(reading, encoding="utf-8")
        with lab.db.write() as con:
            self.token = accounts.create_host(con, "Shop PC", "test")
        save_host_sign_in(self.folder, HostSignIn(server=lab.address, token=self.token))
        self.settings_file = self.folder / "settings.yaml"
        quick = {
            "data_folder": str(self.folder), "claim_seconds": 0.1, "report_seconds": 0.5, "keep_free_mb": 0,
            "longest_wait_seconds": 0.5, "check_inventor_minutes": 0.01,
        }  # fmt: skip
        self.settings_file.write_text(json.dumps(quick), encoding="utf-8")
        self.process = None

    def start(self, held: bool = False) -> None:
        program = [str(Path(__file__).with_name("held_worker.py")), str(self.hold)]
        if held:
            self.hold.touch()
        command = [sys.executable, *(program if held else ["-m", "plank.host"])]
        command += ["--settings", str(self.settings_file), "run", "--fake-reader", str(self.reading)]
        # Only one worker may run for each temporary folder: do not meet a real one, or another test's
        own = {name: str(self.folder) for name in ("TMP", "TEMP", "TMPDIR")}
        with (self.folder / "output.txt").open("ab") as output:
            self.process = subprocess.Popen(
                command, cwd=REPOSITORY, env=os.environ | own, stdin=subprocess.DEVNULL, stdout=output,
                stderr=output,
            )  # fmt: skip

    def go_on(self) -> None:
        self.hold.unlink()

    def kill(self) -> None:
        """No goodbye, like pulling the plug."""
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def log(self) -> str:
        return (self.folder / "output.txt").read_text(encoding="utf-8", errors="replace")

    def wait(self, happened, seconds: float = 120) -> None:
        """Generous, because GitHub's computers can be slow. A worker that stopped is noticed at once."""
        end = time.monotonic() + seconds
        while not happened():
            running = self.process is None or self.process.poll() is None
            assert running and time.monotonic() < end, f"it did not happen. The worker said:\n{self.log()}"
            time.sleep(0.05)


class Pc:
    """A designer's PC: a workspace and the command line. Answers to questions are given in order."""

    def __init__(self, lab: Lab, name: str, role: Role = Role.DESIGNER):
        self.lab, self.name = lab, name
        self.home = lab.folder / f"{name} home"
        self.workspace = lab.folder / f"{name} CAD"
        self.workspace.mkdir()
        self.sign_in = SignIn(server=lab.address, token=lab.token(name, role))
        self.output, self.code, self.has_inventor = "", 0, False
        with self._at_home():
            save_sign_in(self.sign_in)

    @property
    def server(self) -> Server:
        return Server(self.sign_in)

    def run(self, *arguments: str, answers: tuple[str, ...] = (), asks: bool = False) -> str:
        """Run one command and return what it showed. `code` is 0 when it worked.

        A push includes files that were not checked out, unless the test wants to be asked, and is not checked
        by Inventor unless the test gives this PC one (`has_inventor`).
        """
        if arguments[0] == "push":
            if "--unchecked" not in arguments and not asks:
                arguments += ("--unchecked", "include")
            if not self.has_inventor:
                arguments += ("--no-check",)
        shown = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        typed = iter(answers)

        def answer(question=""):
            print(question)
            try:
                return next(typed)
            except StopIteration:
                raise EOFError from None

        with self._at_home(), contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            before, cli.input = getattr(cli, "input", None), answer
            try:
                self.code = cli.main(["--workspace", str(self.workspace), *arguments])
            finally:
                del cli.input
                assert before is None
        shown.seek(0)
        self.output = shown.read()
        return self.output

    def ok(self, *arguments: str, **options) -> str:
        output = self.run(*arguments, **options)
        assert self.code == 0, output
        return output

    def fails(self, *arguments: str, **options) -> str:
        output = self.run(*arguments, **options)
        assert self.code == 1, output
        assert "Log: " in output, "every failure says where the log is"
        return output

    def write(self, files: dict[str, bytes | None], folder: str = FOLDER) -> None:
        """Create, change or (with None) delete files, as Inventor would."""
        for path, data in files.items():
            full = self.workspace / folder / path
            if data is None:
                full.unlink()
            else:
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(data)
                # A new time even when the clock has not moved on since the last write
                moment = time.time_ns()
                os.utime(full, ns=(moment, moment))

    def files(self, folder: str = FOLDER) -> dict[str, bytes]:
        root = self.workspace / folder
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def saved(self) -> dict[str, bytes]:
        """The copies Plank kept of replaced work, by file name."""
        return {p.name: p.read_bytes() for p in (self.home / "Plank saved copies").rglob("*") if p.is_file()}

    def log(self) -> str:
        return "".join(f.read_text(encoding="utf-8") for f in (self.home / "logs").glob("*.log"))

    @contextlib.contextmanager
    def _at_home(self):
        before = os.environ.get("PLANK_HOME")
        os.environ["PLANK_HOME"] = str(self.home)
        try:
            yield
        finally:
            if before is None:
                del os.environ["PLANK_HOME"]
            else:
                os.environ["PLANK_HOME"] = before
