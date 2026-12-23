"""Keeps the window alive while Plank works.

Work runs in a second thread as one plain function, written in the same order as the commands in cli.py.
Tkinter may only be used from the first thread, so the work asks for a dialog with `ask`, and waits.
"""

import logging
import queue
import threading
from collections.abc import Callable

from plank.client.errors import Problem, Stopped
from plank.client.progress import Progress

log = logging.getLogger("plank.client.window")


class Cancelled(Stopped):
    """The designer closed one of our dialogs without an answer. They know that, so nothing is said."""


class Work(Progress):
    """One operation, its progress, and its questions to the designer."""

    def __init__(self, name: str, job: Callable[["Work"], None], show: Callable[[Callable], None]):
        super().__init__()
        self.name, self._job, self._show = name, job, show
        self.problem: Problem | None = None
        self.crashed = self.cancelled = False
        self._thread = threading.Thread(target=self._run, daemon=True, name=name)

    def start(self) -> None:
        self._thread.start()

    @property
    def busy(self) -> bool:
        return self._thread.is_alive()

    def hashed(self, done: int, total: int) -> None:
        super().hashed(done, total)
        self.done, self.total = done, total

    def ask[T](self, dialog: Callable[[], T]) -> T:
        """Run `dialog` in the window's thread and wait for what it returns. None means: cancelled."""
        reply: queue.Queue = queue.Queue(1)

        def show():
            try:
                reply.put((dialog(), None))
            except BaseException as error:
                reply.put((None, error))

        self._show(show)
        answer, error = reply.get()
        if error:
            raise error
        if answer is None:
            raise Cancelled()
        return answer

    def tell(self, change: Callable[[], None]) -> None:
        """Let the window's thread show something, without waiting."""
        self._show(change)

    def go_on(self) -> None:
        """Forget that the designer pressed Stop, to show how things are now."""
        self._stop.clear()

    def _run(self) -> None:
        log.info("started: %s", self.name)
        try:
            self._job(self)
            log.info("finished: %s", self.name)
        except Cancelled:
            log.info("cancelled in a dialog: %s", self.name)
            self.cancelled = True
        except Stopped:
            log.info("stopped by the designer: %s", self.name)
            self.problem = Problem("Stopped. No half-finished version was released. Start again to continue.")
        except Problem as problem:
            log.error("%s: %s %s", self.name, problem.message, problem.files)
            self.problem = problem
        except Exception:
            log.exception("unexpected problem in: %s", self.name)
            self.crashed = True
            self.problem = Problem(
                "Plank had an unexpected problem and stopped. Try it once more. If it keeps happening, send"
                " the log file to the people who run Plank."
            )
