"""The loop that takes one job at a time, and the steps of a job.

How often a design is tried: the server gives a job out twice at most (MAX_ATTEMPTS). When Inventor hangs or
crashes, the worker tries once more by itself, but only the first time the server gives the job out. So one
push is read three times at most, which with the normal time limit is 45 minutes if Inventor hangs each time.
A clear answer, such as "this file cannot be opened", is not tried again here.
"""

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait

from plank.host.extract import EXTRACTOR_VERSION
from plank.host.extract.child import Answer, Request
from plank.host.extract.errors import (
    JobFailed,
    LeaseLost,
    Refused,
    ResultRefused,
    TokenRefused,
    UnknownReply,
    Unreachable,
    describe,
)
from plank.host.extract.result import build_extraction, check_files
from plank.host.extract.server import Damaged, Server
from plank.host.extract.watchdog import READER, NoAnswer, Watchdog
from plank.host.extract.workspace import Needed, Workspace
from plank.host.model import ModelHelper, from_settings
from plank.host.settings import HostSettings
from plank.host.sign_in import SignIn, load_sign_in
from plank.shared.edits import EditedFile, EditResult
from plank.shared.jobs import LARGEST_RESULT, HostStatus, Job, JobFiles, JobType
from plank.shared.paths import same_file_key
from plank.shared.schema import canonical_json

log = logging.getLogger("plank.host.worker")

TRANSFERS = 4  # files on their way at the same time; 8 was no faster (docs/file-manager-results.md)
DAMAGED_TRIES = 3
# An upload cut this often while the server answers heartbeats is refused, not delayed (K77)
DROPPED_UPLOADS = 3
# Every job that this worker cannot read costs its version one of its attempts, so look only rarely whether
# the server has changed. Normally somebody updates this PC and starts the worker again
UNKNOWN_REPLY_WAIT = 3600  # seconds


class Lease:
    """One job and whether it is still ours. Shared with the thread that sends the heartbeats."""

    def __init__(self, job: Job, news: threading.Event):
        self.job = job
        self.news = news  # set when the server should hear something before the next heartbeat is due
        self.step = "starting"
        self.started = self._step_started = time.monotonic()
        self.lost = threading.Event()

    def begin(self, step: str) -> None:
        self._log_step()
        self.step, self._step_started = step, time.monotonic()
        self.news.set()

    def finish(self, result: str) -> None:
        self._log_step()
        log.info("job %s %s after %.1f s", self.job.id, result, time.monotonic() - self.started)

    def check(self) -> None:
        if self.lost.is_set():
            raise LeaseLost

    def _log_step(self) -> None:
        log.info("job %s: %s took %.1f s", self.job.id, self.step, time.monotonic() - self._step_started)


class Worker:
    def __init__(self, settings: HostSettings, sign_in: SignIn, reader: tuple[str, ...] = READER):
        self.settings = settings
        self.server = Server(sign_in)
        self.workspace = Workspace(settings.data_folder)
        self.watchdog = Watchdog(settings.data_folder, settings.time_limit_minutes * 60, reader)
        self.lease: Lease | None = None  # the job in progress
        self.stopping = threading.Event()
        self.history: list[str] = []  # one line for each job, for the person who started the worker
        self._news = threading.Event()
        self._model: ModelHelper | None = None
        if settings.model:
            local = from_settings(settings)
            self._model = ModelHelper(local, lambda: self.server, self.stopping)
        self._about = Answer()  # what Inventor last said about itself
        self._problem: str | None = None  # why no jobs are taken
        self._check_first = self.watchdog.can_check()

    def run(self, until_empty: bool = False) -> None:
        """Until the program is stopped, or until no job is waiting."""
        self.watchdog.clean_up()  # what an earlier worker left when it was killed
        reporter = threading.Thread(target=self._report, daemon=True)
        reporter.start()
        if self._model and not until_empty:
            self._model.start()
        delay = _delays(self.settings.longest_wait_seconds)
        try:
            while not self.stopping.is_set():
                try:
                    pause = self._turn(until_empty)
                    delay = _delays(self.settings.longest_wait_seconds)
                except Unreachable as error:
                    pause = next(delay)
                    log.warning("no answer from the server (%s). Trying again in %.0f s", error, pause)
                except TokenRefused as error:
                    pause = self.settings.longest_wait_seconds
                    log.error(
                        "The server refused this PC's token: %s Make a new host token there, then run:"
                        " python -m plank.host sign-in. This worker then goes on by itself.", error,
                    )  # fmt: skip
                    self._sign_in_again()
                except UnknownReply as error:
                    pause = UNKNOWN_REPLY_WAIT
                    self._problem = str(error)
                    self._news.set()
                    log.error("taking no jobs for %.0f minutes: %s", pause / 60, error)
                    if until_empty:
                        self.history.append(f"Stopped early: {error}")
                        self.stopping.set()
                except Refused as error:
                    pause = next(delay)
                    log.error("the server refused: %s Trying again in %.0f s", error, pause)
                except Exception:
                    pause = self.settings.longest_wait_seconds
                    log.exception("unexpected problem; trying again in %.0f s", pause)
                _pause(pause, lambda: None, self.stopping)
        finally:
            self.stopping.set()
            self._news.set()
            reporter.join(2)
            if self._model:
                self._model.stop()
            self.server.close()

    def _turn(self, until_empty: bool) -> float:
        """Take one job if there is one. Returns how long to wait before the next turn."""
        if self._check_first and not self._inventor_works():
            return self.settings.check_inventor_minutes * 60
        job = self.server.claim()
        self._problem = None
        if job is None:
            if until_empty:
                self.stopping.set()
            return self.settings.claim_seconds
        self._do(job)
        return 0

    # --- Inventor's condition ---

    def _inventor_works(self) -> bool:
        """After trouble, try Inventor without a job, so that one fault does not fail every waiting design."""
        try:
            with self._model_paused():
                self._remember(self.watchdog.check_inventor())
        except NoAnswer as error:
            self._problem = f"Inventor {error}. Start it by hand on the Windows host to see why."
            self._check_first = True
        if self._problem:
            log.error("taking no jobs: %s", self._problem)
            return False
        return True

    def _model_paused(self):
        return self._model.paused() if self._model else contextlib.nullcontext()

    def _remember(self, answer: Answer) -> None:
        self._about = answer.model_copy(update={"reading": None})
        self._problem = None
        if answer.signed_in is False:
            self._problem = "Autodesk is signed out on the Windows host. Sign in to Inventor there."
        self._check_first = self._problem is not None

    # --- One job ---

    def _do(self, job: Job) -> None:
        log.info("job %s: %s %s, attempt %s", job.id, job.project, job.version, job.attempt)
        lease = self.lease = Lease(job, self._news)
        try:
            if job.type is JobType.EDIT:
                self._edit(lease)
                self._note(job, f"got proposal {job.edit.proposal} applied")
            else:
                self._extract(lease)
                self._note(job, "was read")
            lease.finish("is done")
        except LeaseLost:
            lease.finish("is no longer ours, so it is dropped")
            self._note(job, "was dropped, because the server took the job back")
        except JobFailed as error:
            lease.finish("failed")
            self._report_failure(lease, str(error))
        except ResultRefused as error:  # no report: the server ended this attempt by itself
            lease.finish("failed")
            log.error("job %s: the server cannot use the result: %s", job.id, error)
            self._note(job, f"was read, but the server cannot use the result: {error}")
        except Refused:
            lease.finish("was stopped")
            raise  # the token or another version of Plank: run() explains what to do
        except OSError as error:
            log.exception("job %s stopped", job.id)
            why = error.strerror or type(error).__name__
            self._report_failure(lease, f"The Windows host could not use its disk: {why}. Look there.")
        except Exception as error:
            log.error("job %s stopped: %s", job.id, describe(error))
            reason = "Plank itself failed on the Windows host. Tell whoever maintains it; its log says where."
            self._report_failure(lease, reason)
        finally:
            self.lease = None
            self._news.set()
            try:
                self.workspace.remove_robot()
            except OSError as error:
                log.warning("the design's folder could not be removed yet: %s", error.strerror)

    def _prepare(self, lease: Lease) -> JobFiles:
        """The version's files and its libraries' in the workspace, checked."""
        job = lease.job
        lease.begin("preparing the workspace")
        files = self._ask(lease, lambda: self.server.files(job))
        _check_job(job, files)
        needed = self.workspace.prepare(files, job.convention, self.settings.keep_free_mb * 1_000_000)
        size = sum(item.file.size for item in needed)
        log.info("job %s: downloading %s files, %.1f MB", job.id, len(needed), size / 1e6)
        lease.begin("downloading files")
        self._download_all(lease, needed)
        self.workspace.note_files(files, job.convention)
        return files

    def _extract(self, lease: Lease) -> None:
        job = lease.job
        files = self._prepare(lease)
        lease.begin("reading the design in Inventor")
        answer = self._read(lease, files)
        lease.begin("checking what was read")
        if changed := self.workspace.changed_in_robot():
            raise JobFailed(f"'{changed[0]}' changed on the host while it was read. Nothing is kept.")
        reading = check_files(answer.reading, files, job)
        result = canonical_json(build_extraction(reading, files, job, answer.build, answer.broken)).encode()
        if len(result) > LARGEST_RESULT:
            raise JobFailed(
                f"This design gives {len(result) / 1e6:.0f} MB of data, more than the server accepts"
                f" ({LARGEST_RESULT / 1e6:.0f} MB). Tell whoever maintains Plank."
            )
        lease.begin("sending the result")
        self._ask(lease, lambda: self.server.send_result(job, result), upload=f"the result ({_size(result)})")

    def _edit(self, lease: Lease) -> None:
        """Apply an approved proposal to this PC's copy, and send exactly the files it changed (edits.md).

        The server's files never change: the copy gets new contents with a new hash. A change to any other
        file, a library file above all, fails the job and nothing is sent.
        """
        job = lease.job
        files = self._prepare(lease)
        lease.begin("making the edit in Inventor")
        answer = self._read(lease, files, edit=True)
        lease.begin("checking the edit")
        if changed := self.workspace.changed_in_libraries():
            raise JobFailed(f"'{changed[0]}' of a parts library changed. Library parts are never edited.")
        changed = self.workspace.changed_in_robot()
        wanted = {same_file_key(operation.file) for operation in job.edit.operations}
        if {same_file_key(path) for path in changed} != wanted:
            raise JobFailed(
                "Inventor did not change exactly the files that the proposal names, so nothing was sent."
                " Open the files in Inventor to see whether a rule or an update changes others."
            )
        edited = [self.workspace.edited(path) for path in changed]
        lease.begin("sending the edited files")
        for local, file, after, size in edited:
            self._ask(
                lease,
                lambda local=local, after=after: self.server.send_edited_file(job, local, after),
                upload=f"'{file.path}' ({_size(size)})",
            )
        result = EditResult(
            lease_id=job.lease_id,
            files=[
                EditedFile(path=file.path, before=file.sha256, after=after, size=size)
                for _, file, after, size in edited
            ],
            read_back=answer.read_back,
        )
        lease.begin("sending the result")
        self._ask(lease, lambda: self.server.send_edit_result(job, result))

    def _read(self, lease: Lease, files: JobFiles, edit: bool = False) -> Answer:
        """Reads the design, or with `edit`, applies the job's operations to it."""
        job, design = lease.job, files.design.manifest
        request = Request(
            workspace=str(self.workspace.folder),
            top_assembly=f"{design.folder}/{design.top_assembly}",
            convention=job.convention,
            gear_words=job.gear_words,
            shape_cache=str(self.settings.data_folder.resolve() / "shapes"),
            edit=job.edit if edit else None,
        )
        run = self.watchdog.edit if edit else self.watchdog.read
        tries = 2 if job.attempt == 1 else 1
        for number in range(1, tries + 1):
            try:
                with self._model_paused():
                    answer = run(request, lease.check)
                break
            except NoAnswer as error:
                log.warning("job %s: Inventor %s, try %s of %s", job.id, error, number, tries)
                doing = "making the edit in" if edit else "reading"
                problem = f"Inventor {error} while {doing} '{design.top_assembly}'."
                self._check_first = True
        else:
            raise JobFailed(
                f"{problem} Open this version in Inventor yourself to see whether it shows a message or takes"
                " very long, and push again when it opens normally."
            )
        self._remember(answer)
        if edit and answer.read_back is None:
            raise JobFailed(f"Inventor could not make the edit: {answer.problem}")
        if not edit and answer.reading is None:
            raise JobFailed(f"Inventor could not read this version: {answer.problem}")
        return answer

    def _download_all(self, lease: Lease, needed: list[Needed]) -> None:
        given_up = threading.Event()

        def check():
            lease.check()
            if given_up.is_set():
                raise LeaseLost  # only ends this thread: the reason is in the thread that failed first

        with ThreadPoolExecutor(TRANSFERS) as threads:
            jobs = [threads.submit(self._download, lease, item, check) for item in needed]
            try:
                waiting = set(jobs)
                while waiting:  # in short waits, as Windows does not let Ctrl+C interrupt a long one
                    done, waiting = wait(waiting, timeout=0.5, return_when=FIRST_EXCEPTION)
                    for job in done:
                        job.result()
            except BaseException:
                given_up.set()
                threads.shutdown(wait=False, cancel_futures=True)
                raise

    def _download(self, lease: Lease, needed: Needed, check: Callable[[], None]) -> None:
        target = self.workspace.downloads / needed.file.sha256
        for _ in range(DAMAGED_TRIES):
            try:
                self._ask(lease, lambda: self.server.download(lease.job, needed.file, target, check), check)
                break
            except Damaged:
                log.warning("job %s: a file arrived damaged", lease.job.id)
        else:
            raise JobFailed(
                f"'{needed.file.path}' arrives damaged every time. Tell an admin: the server's copy may be"
                " damaged, and the backup can repair it."
            )
        self.workspace.place(needed)

    # --- Talking to the server during a job ---

    def _ask[T](
        self,
        lease: Lease,
        request: Callable[[], T],
        check: Callable[[], None] | None = None,
        upload: str = "",
    ) -> T:
        """Keep trying while the server is away, for as long as the job is ours.

        `upload` names what a request sends. Behind a proxy such as Tailscale Funnel, a server that refuses
        a large upload before reading it looks like a cut connection. So when one is cut, a heartbeat asks
        whether the server is there, and an upload cut while it is fails the job instead of waiting for ever.
        """
        check = check or lease.check
        cut = 0
        for delay in _delays(self.settings.longest_wait_seconds):
            check()
            try:
                try:
                    return request()
                except (ResultRefused, UnknownReply):
                    raise
                except Refused as error:
                    # The usual reason is that the lease ran out while the server was away
                    if not self.server.heartbeat(lease.job, lease.step):
                        raise LeaseLost from None
                    raise JobFailed(f"The server refused: {error}") from error
            except Unreachable as error:
                log.warning("job %s: the server cannot take this now (%s)", lease.job.id, error)
                if upload and self._answers(lease):
                    cut += 1
                    if cut >= DROPPED_UPLOADS:
                        raise JobFailed(
                            f"The server answers, but sending {upload} was cut off {cut} times. A proxy in"
                            " front of the server, such as Tailscale Funnel, does this when the server"
                            " refuses a large upload before reading it, for example as too large. The"
                            " server's log says why."
                        ) from error
                _pause(delay, check)

    def _answers(self, lease: Lease) -> bool:
        """Whether the server answers a heartbeat now. Raises LeaseLost when the job is someone else's."""
        try:
            if not self.server.heartbeat(lease.job, lease.step):
                raise LeaseLost
        except Unreachable:
            return False
        return True

    def _note(self, job: Job, what: str) -> None:
        self.history.append(f"{job.project} {job.version} {what}")

    def _report_failure(self, lease: Lease, reason: str) -> None:
        log.error("job %s failed: %s", lease.job.id, reason)
        self._note(lease.job, f"could not be read: {reason}")
        shortened = reason if len(reason) <= 500 else f"{reason[:497]}..."
        try:
            again = self._ask(lease, lambda: self.server.fail(lease.job, shortened))
            log.info("the server will %s", "try it again" if again else "not try it again")
        except (LeaseLost, JobFailed) as error:
            log.warning("the server did not take the failure: %s", error or "the job is someone else's now")

    def _report(self) -> None:
        """Runs beside the work: the server must hear from us also while Inventor is reading."""
        while not self.stopping.is_set():
            # Taken once, because the main thread replaces both
            lease, server = self.lease, self.server
            try:
                if lease and not server.heartbeat(lease.job, lease.step):
                    lease.lost.set()
                server.status(self._status(lease))
            except (Unreachable, Refused) as error:
                log.debug("status not delivered: %s", error)  # the main thread meets the same and explains it
            except Exception:
                log.exception("status not delivered")
            self._news.wait(self.settings.report_seconds)
            self._news.clear()

    def _status(self, lease: Lease | None) -> HostStatus:
        return HostStatus(
            worker_version=EXTRACTOR_VERSION,
            inventor_running=self.watchdog.running,
            signed_in=self._about.signed_in,
            inventor_build=self._about.build,
            job_id=lease.job.id if lease else None,
            problem=self._problem,
        )

    def _sign_in_again(self) -> None:
        """Pick up a new token without a restart. The other thread may still be using the old connection."""
        found = load_sign_in(self.settings.data_folder)
        if found:
            self.server = Server(found)


def _check_job(job: Job, files: JobFiles) -> None:
    """The server chose these files. If they do not fit together, a number could belong to another version."""
    design = files.design.manifest
    wanted = {(library.project, library.version) for library in design.libraries}
    given = {(library.manifest.project, library.version) for library in files.libraries}
    if (design.project, files.design.version) != (job.project, job.version) or wanted != given:
        raise JobFailed("The server sent the files of another version. Tell whoever maintains Plank.")
    if design.top_assembly is None:
        raise JobFailed("This version has no top assembly, so there is nothing to read.")


def _size(size: int | bytes) -> str:
    size = len(size) if isinstance(size, bytes) else size
    return f"{size / 1e6:.1f} MB"


def _delays(longest: float):
    """1, 2, 4 ... seconds, up to the longest."""
    delay = min(1.0, longest)
    while True:
        yield delay
        delay = min(delay * 2, longest)


def _pause(seconds: float, check: Callable[[], None], until: threading.Event | None = None) -> None:
    """In short waits, because Windows does not let Ctrl+C interrupt a long one. `check` may raise."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0 and not (until and until.is_set()):
        check()
        time.sleep(min(left, 0.2))
