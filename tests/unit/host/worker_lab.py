"""A small Plank server for the worker's tests, with an invented robot to read and faults on demand."""

import contextlib
import hashlib
import json
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from plank.host.extract.worker import Worker
from plank.host.settings import HostSettings
from plank.host.sign_in import SignIn, save_sign_in
from plank.shared.extraction import Extraction
from plank.shared.jobs import HostStatus, Job, JobFiles, ReleasedManifest
from plank.shared.manifest import LibraryVersion, Manifest, ManifestFile

PRETEND = Path(__file__).with_name("pretend_inventor.py")
TOKEN = "host-token-for-tests"
ROBOT, LIBRARY = "27ABC Robot", "FRC Parts Library"


def sha(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


class Lab:
    def __init__(self, folder: Path, fixtures: Path, convention, gear_words):
        self.folder, self.convention, self.gear_words = folder, convention, gear_words
        self.contents: dict[str, bytes] = {}  # what the server has, by hash
        self.reading = json.loads((fixtures / "robot.json").read_text(encoding="utf-8"))
        self.robot, self.library = {}, {"Spare/Not used.ipt": b"not used", "Spare/Copy.ipt": b"not used"}
        for document in self.reading["documents"]:
            root, path = document["path"].split("/", 1)
            contents = f"invented {path}".encode() * 1000
            (self.robot if root == ROBOT else self.library)[path] = contents
            document["sha256"] = sha(contents)
        self.robot["OldVersions/27ABC-000 Robot.0001.iam"] = b"an older one"
        self.save_reading()
        self.plan()

        self.jobs: list[Job] = []
        self.files: dict[str, JobFiles] = {}
        self.statuses: list[HostStatus] = []
        self.steps: list[str] = []
        self.downloads = Counter()
        self.results: list[bytes] = []
        self.uploads: dict[str, bytes] = {}  # files that an edit job sent, by hash
        self.edit_results: list[dict] = []
        self.failures: list[str] = []
        self.away = False  # every connection is cut
        self.cut_uploads = 0  # this many of the next files and results are cut, as a proxy does (K77)
        self.lease_valid = True
        self.token = TOKEN
        self.damaged = 0  # this many of the next downloads
        self.newer = False  # jobs have a setting that this worker does not know
        self.claims = 0
        self.result_replies: list[tuple[int, str]] = []  # refusals for the next results: status and code
        self.result_seconds = 0.0  # the real server makes CAD.md before it answers
        self.after_download = lambda: None
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.http.server_address[1]}"

    # --- The CAD ---

    def save_reading(self) -> None:
        (self.folder / "robot.json").write_text(json.dumps(self.reading), encoding="utf-8")

    def manifest(self, project: str, folder: str, files: dict[str, bytes], **more) -> Manifest:
        self.contents |= {sha(contents): contents for contents in files.values()}
        listed = [ManifestFile(path=p, size=len(c), sha256=sha(c)) for p, c in files.items()]
        more = {"top_assembly": None} | more
        return Manifest(project=project, folder=folder, base_version=None, files=listed, **more)

    def push(self, number: int = 1, attempt: int = 1, library: dict | None = None) -> Job:
        """A new version of the robot, and with it a job."""
        pinned = LibraryVersion(project="parts", version=f"v{number:04}")
        top = "27ABC-000 Robot.iam"
        design = self.manifest("robot", ROBOT, self.robot, top_assembly=top, libraries=[pinned])
        parts = self.manifest("parts", LIBRARY, library or self.library)
        job = Job(
            id=str(number), type="extract", project="robot", version=f"v{number:04}", attempt=attempt,
            lease_id=f"lease-{number}-{attempt}", convention=self.convention, gear_words=self.gear_words,
        )  # fmt: skip
        self.files[job.id] = JobFiles(
            design=ReleasedManifest(version=job.version, manifest=design),
            libraries=[ReleasedManifest(version=pinned.version, manifest=parts)],
        )
        self.jobs.append(job)
        return job

    def push_edit(self, operations: list[dict], number: int = 1, attempt: int = 1) -> Job:
        """An edit job on version `number`, which must have been pushed."""
        job = self.push(number, attempt)
        self.jobs.pop()
        edit = Job.model_validate(
            job.model_dump(mode="json") | {"type": "edit", "edit": {"proposal": 7, "operations": operations}}
        )
        self.jobs.append(edit)
        return edit

    def run_edits(self, **changes) -> None:
        wanted = len(self.edit_results) + len(self.failures) + len(self.jobs)
        with self.worker(**changes):
            self.wait(lambda: len(self.edit_results) + len(self.failures) == wanted)

    # --- Inventor ---

    def plan(self, *readers: str) -> None:
        (self.folder / "plan.txt").write_text(" ".join(readers))

    @property
    def started(self) -> list[str]:
        file = self.folder / "started.txt"
        return file.read_text().splitlines() if file.exists() else []

    def inventor_runs(self) -> bool:
        alive = self.folder / "alive.txt"
        before = alive.stat().st_mtime_ns if alive.exists() else 0
        time.sleep(0.5)
        return alive.exists() and alive.stat().st_mtime_ns != before

    def inventor_stopped(self, seconds: float = 10) -> bool:
        """Inventor is gone, or goes within a few seconds: with the tests on every core, ending a process
        can be slow. One that was left behind keeps running, so this still finds it."""
        end = time.monotonic() + seconds
        while self.inventor_runs():
            if time.monotonic() > end:
                return False
        return True

    # --- The worker ---

    @property
    def data(self) -> Path:
        return self.folder / "host"

    @property
    def workspace(self) -> Path:
        return self.data / "workspace"

    @property
    def reader(self) -> tuple[str, ...]:
        return sys.executable, str(PRETEND), str(self.folder)

    def settings(self, **changes) -> HostSettings:
        quick = {
            "data_folder": self.data, "claim_seconds": 0.05, "report_seconds": 0.1, "keep_free_mb": 0,
            "longest_wait_seconds": 0.2, "check_inventor_minutes": 0.005, "time_limit_minutes": 0.5,
        }  # fmt: skip
        return HostSettings(**quick | changes)

    @contextlib.contextmanager
    def worker(self, **changes):
        sign_in = SignIn(server=self.address, token=TOKEN)
        save_sign_in(self.data, sign_in)
        worker = Worker(self.settings(**changes), sign_in, self.reader)
        thread = threading.Thread(target=worker.run, daemon=True)
        thread.start()
        try:
            yield worker
        finally:
            worker.stopping.set()
            thread.join(30)
            assert not thread.is_alive()

    def run_jobs(self, **changes) -> None:
        """Until every job has a result or a failure."""
        wanted = len(self.results) + len(self.failures) + len(self.jobs)
        with self.worker(**changes):
            self.wait(lambda: len(self.results) + len(self.failures) == wanted)

    def wait(self, happened, seconds: float = 40) -> None:
        end = time.monotonic() + seconds
        while not happened():
            assert time.monotonic() < end, f"too long. {self.failures} {self.started} {self.steps[-3:]}"
            time.sleep(0.01)

    def extraction(self) -> Extraction:
        return Extraction.model_validate_json(self.results[-1])

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


def _handler(lab: Lab):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if lab.away:
                self.close_connection = True
                return self.connection.close()
            if self.headers.get("Authorization") != f"Bearer {lab.token}":
                return self.refuse(401, "not_signed_in", "This token is not known.")
            parts = self.path.removeprefix("/api/host/").split("/")
            if parts == ["status"]:
                lab.statuses.append(HostStatus.model_validate_json(body))
                return self.reply(204)
            if parts == ["jobs", "claim"]:
                lab.claims += 1
                if not lab.jobs:
                    return self.reply(204)
                job = lab.jobs.pop(0).model_dump(mode="json") | ({"new_setting": 1} if lab.newer else {})
                return self.reply(200, json.dumps(job))
            if parts[2] == "heartbeat":
                lab.steps.append(json.loads(body)["step"])
                return self.reply(200, json.dumps({"lease_valid": lab.lease_valid}))
            if not lab.lease_valid:
                return self.refuse(409, "lease_lost", "This job is no longer yours.")
            if parts[2] == "fail":
                lab.failures.append(json.loads(body)["reason"])
                return self.reply(200, json.dumps({"will_retry": False}))
            if parts[2] == "edit-result":
                if lab.result_replies:
                    return self.refuse(*lab.result_replies.pop(0), "invented reason")
                lab.edit_results.append(json.loads(body))
                return self.reply(204)
            assert self.headers["Plank-Lease"].startswith(f"lease-{parts[1]}-")
            if lab.cut_uploads and self.command == "PUT" and parts[2] in ("files", "result"):
                lab.cut_uploads -= 1
                self.close_connection = True
                return self.connection.close()
            if self.command == "PUT" and parts[2] == "files":
                assert sha(body) == parts[3]
                lab.uploads[parts[3]] = body
                return self.reply(204)
            if parts[2] == "result":
                time.sleep(lab.result_seconds)
                if lab.result_replies:
                    return self.refuse(*lab.result_replies.pop(0), "invented reason")
                lab.results.append(body)
                return self.reply(204)
            if len(parts) == 3:
                return self.reply(200, lab.files[parts[1]].model_dump_json())
            contents = lab.contents[parts[3]]
            lab.downloads[parts[3]] += 1
            if lab.damaged:
                lab.damaged -= 1
                contents = b"x" + contents[1:]
            self.reply(200, contents)
            lab.after_download()

        do_GET = do_POST = do_PUT = do

        def refuse(self, status, code, message):
            self.reply(status, json.dumps({"code": code, "message": message}))

        def reply(self, status, body=b""):
            body = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            if status != 204:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler
