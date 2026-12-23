"""Runs the reader in a process of its own, and ends it and its Inventor when they take too long.

Every reading gets a fresh Inventor. That costs some seconds, and no reading can be slowed down or changed by
what the one before it left in memory.
"""

import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from plank.host.extract.child import Answer, Request

log = logging.getLogger("plank.host.watchdog")

READER = (sys.executable, "-m", "plank.host.extract.child")
LOOK_EVERY = 0.2  # seconds
TIME_TO_QUIT = 60  # seconds that Inventor gets to close after it answered
TIME_TO_CLEAN_UP = 180  # seconds: this may have to start Inventor once more to change its project


class NoAnswer(Exception):
    """The reader or its Inventor hung, stopped or never started. The text continues after "Inventor"."""


class Watchdog:
    def __init__(self, data_folder: Path, time_limit: float, reader: tuple[str, ...] = READER):
        self.folder = data_folder.resolve() / "reading"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.time_limit = time_limit
        self.reader = reader
        self.running = False  # Inventor, as far as we know
        self._request = self.folder / "request.json"
        self._answer = self.folder / "answer.json"
        self._notes = self.folder / "notes.json"

    def read(self, request: Request, check: Callable[[], None]) -> Answer:
        """`check` is called all the time and raises when the reading is no longer wanted."""
        self._request.write_text(request.model_dump_json(), encoding="utf-8")
        return self._run("read", check)

    def edit(self, request: Request, check: Callable[[], None]) -> Answer:
        """Like `read`, for an edit job: the same time limit, and the same fresh Inventor."""
        self._request.write_text(request.model_dump_json(), encoding="utf-8")
        return self._run("edit", check)

    def can_check(self) -> bool:
        """The reader needs the team's settings, which only come with a job."""
        try:
            Request.model_validate_json(self._request.read_bytes())
            return True
        except (OSError, ValueError):  # no job yet, or written by an older Plank
            return False

    def check_inventor(self) -> Answer:
        return self._run("check", lambda: None)

    def clean_up(self) -> None:
        """If notes are left, the Inventor they name was not closed properly: end it. Also after a restart.

        The notes stay when that fails. They are the only record of which Inventor is ours.
        """
        if not self._notes.exists():
            return
        log.warning("cleaning up after a reading that did not end properly")
        process = self._start("clean-up")
        try:
            code = process.wait(TIME_TO_CLEAN_UP)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            _end(process)
        if code == 0:
            self._notes.unlink(missing_ok=True)
        else:
            log.error("cleaning up did not work: %s", self._errors() or "it took too long")

    def _run(self, action: str, check: Callable[[], None]) -> Answer:
        self.clean_up()
        if self._notes.exists():  # a new reader would write its own notes over them
            raise NoAnswer("from an earlier reading could not be closed")
        self._answer.unlink(missing_ok=True)
        process = self._start(action)
        self.running = True
        try:
            problem = self._wait(process, check)
        finally:
            _end(process)
            if process.returncode == 0:
                self._notes.unlink(missing_ok=True)
            else:
                log.warning("the reader ended with code %s: %s", process.returncode, self._errors())
                self.clean_up()
            self.running = False
        if not self._answer.exists():
            raise NoAnswer(problem)
        answer = Answer.model_validate_json(self._answer.read_bytes())
        nothing = answer.reading is None and answer.read_back is None
        if nothing and answer.running is False:  # the reader noticed it and lived on
            reason = f" ({answer.problem})" if answer.problem else ""
            raise NoAnswer(f"did not start or stopped{reason}")
        return answer

    def _wait(self, process: subprocess.Popen, check: Callable[[], None]) -> str:
        """Returns when the reader ended or took too long. The text says why there may be no answer."""
        end, answered = time.monotonic() + self.time_limit, False
        while time.monotonic() < end:
            check()
            try:
                process.wait(LOOK_EVERY)
                return "stopped before it was finished"
            except subprocess.TimeoutExpired:
                pass
            if not answered and self._answer.exists():
                answered, end = True, time.monotonic() + TIME_TO_QUIT
        return f"did not finish within {self.time_limit / 60:g} minutes"

    def _start(self, action: str) -> subprocess.Popen:
        with (self.folder / "errors.txt").open("wb") as errors:
            return subprocess.Popen(
                [*self.reader, action, str(self.folder)],
                stdin=subprocess.PIPE,  # never written to: see _end_with_the_worker in child.py
                stdout=subprocess.DEVNULL,
                stderr=errors,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=True,  # on Linux; Ctrl+C then reaches only the worker, which ends this one
            )

    def _errors(self) -> str:
        return (self.folder / "errors.txt").read_text(encoding="utf-8", errors="replace").strip()[-2000:]


def _end(process: subprocess.Popen) -> None:
    process.kill()  # does nothing if it has already ended
    process.wait()
    process.stdin.close()
