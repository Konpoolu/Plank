"""Where the server leaves requests for a local model, and where the computers with a model fetch them.

A computer asks for work only when it is free, so with several of them the first free one gets the next
request. Nobody has to keep a list of computers or guess which is least busy. Everything is in memory only,
because questions and CAD values must not end up in a file or a log.
"""

import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field

AWAY_AFTER = 20  # seconds without a computer asking for work
LONGEST_WAIT = 240  # seconds for one reply, with the time in the queue
MOST_WAITING = 20


class ModelAway(Exception):
    """No computer with a model can answer now."""


@dataclass
class _Request:
    number: int
    messages: list[dict]
    form: dict
    done: threading.Event = field(default_factory=threading.Event)
    host: int | None = None  # who took it
    text: str | None = None  # None with `done` means that the computer gave up


class ModelDesk:
    def __init__(self, clock=time.monotonic):
        self._clock, self._lock, self._numbers = clock, threading.Lock(), itertools.count(1)
        self._waiting: deque[_Request] = deque()
        self._taken: dict[int, _Request] = {}
        self._seen = float("-inf")

    @property
    def is_ready(self) -> bool:
        """Whether a computer with a model asked for work a moment ago, or is working."""
        with self._lock:
            return bool(self._taken) or self._clock() - self._seen < AWAY_AFTER

    def ask(self, messages: list[dict], form: dict, wait: float = LONGEST_WAIT) -> str:
        """Blocks until a computer has answered."""
        if not self.is_ready:
            raise ModelAway
        request = _Request(next(self._numbers), list(messages), form)
        with self._lock:
            if len(self._waiting) >= MOST_WAITING:
                raise ModelAway
            self._waiting.append(request)
        try:
            if not request.done.wait(wait) or request.text is None:
                raise ModelAway
            return request.text
        finally:
            with self._lock:
                self._taken.pop(request.number, None)
                if request in self._waiting:
                    self._waiting.remove(request)

    # --- For the computers with a model ---

    def take(self, host: int) -> dict | None:
        with self._lock:
            self._seen = self._clock()
            if not self._waiting:
                return None
            request = self._waiting.popleft()
            request.host = host
            self._taken[request.number] = request
        return {"id": request.number, "messages": request.messages, "form": request.form}

    def give(self, number: int, host: int, text: str | None) -> bool:
        """False when nobody waits for this reply any more, or it belongs to another computer."""
        with self._lock:
            self._seen = self._clock()
            request = self._taken.get(number)
            if request is None or request.host != host:
                return False
            del self._taken[number]
        request.text = text
        request.done.set()
        return True
