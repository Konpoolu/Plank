"""Tells whoever is watching what is happening. The command line and the window each show it their own way."""

import threading

from plank.client.errors import Stopped


class Progress:
    """Counts bytes from several threads. Subclasses override `show`, which may be called from any thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.text, self.done, self.total = "", 0, 0

    def show(self, text: str, done: int, total: int) -> None: ...

    def step(self, text: str, total: int = 0) -> None:
        """Begin a new step. `total` is its size in bytes, or 0 when unknown."""
        self._check()
        with self._lock:
            self.text, self.done, self.total = text, 0, total
        self.show(text, 0, total)

    def moved(self, size: int) -> None:
        self._check()
        with self._lock:
            self.done += size
            now = (self.text, self.done, self.total)
        self.show(*now)

    def hashed(self, done: int, total: int) -> None:
        self._check()
        self.show(self.text, done, total)

    def stop(self) -> None:
        """Ask the work to stop at the next safe moment."""
        self._stop.set()

    def _check(self) -> None:
        if self._stop.is_set():
            raise Stopped()


def size_text(size: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"
