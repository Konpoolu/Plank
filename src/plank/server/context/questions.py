"""The questions that people typed on the Ask page, and their answers. A restart forgets them."""

import itertools
import logging
import threading
import time
import traceback
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from plank.server.context import agent
from plank.server.context.tools import ContextTools
from plank.server.errors import Refused
from plank.server.llm import ModelAway, ModelDesk

log = logging.getLogger("plank.server.agent")

KEPT = 20  # for each person
AT_ONCE = 4  # they mostly wait for the model
AWAY = (
    "Plank's model is not available. Its computer is off, or Inventor is reading a design there. Try again"
    " in a few minutes, or read CAD.md yourself."
)


@dataclass
class Question:
    number: int
    project: str
    text: str
    answer: agent.Answer | None = None
    problem: str = ""  # why there is no answer

    @property
    def is_open(self) -> bool:
        return self.answer is None and not self.problem


class Questions:
    def __init__(self, tools: ContextTools, models: ModelDesk):
        self._tools, self._models = tools, models
        self._numbers, self._lock = itertools.count(1), threading.Lock()
        self._of: dict[int, deque[Question]] = defaultdict(lambda: deque(maxlen=KEPT))
        self._threads = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="agent")

    def of(self, person: int) -> list[Question]:
        """The newest first."""
        with self._lock:
            return list(reversed(self._of[person])) if person in self._of else []

    def ask(self, person: int, project: str, text: str) -> None:
        text = " ".join(text.split())
        if not text or len(text) > agent.LONGEST_QUESTION:
            longest = agent.LONGEST_QUESTION
            raise Refused(400, "bad_question", f"Type a question of at most {longest} characters.")
        if not self._models.is_ready:
            raise Refused(503, "model_away", AWAY)
        with self._lock:
            if any(question.is_open for question in self._of[person]):
                raise Refused(429, "one_at_a_time", "Wait for the answer to your last question first.")
            question = Question(next(self._numbers), project, text)
            self._of[person].append(question)
        self._threads.submit(self._answer, question)

    def _answer(self, question: Question) -> None:
        """Never logs the question, the answer or an error's own message: each can hold CAD values."""
        started, result = time.monotonic(), "stopped"
        try:
            answer = agent.ask(self._tools, self._models.ask, question.project, question.text)
            result = "answered" if answer.found else "found nothing"
            question.answer = answer
        except ModelAway:
            question.problem = AWAY
        except Refused as no:
            question.problem = no.message
        except Exception as error:
            where = "".join(traceback.format_tb(error.__traceback__))
            log.error("the agent stopped with %s\n%s", type(error).__name__, where)
            question.problem = "Plank had an unexpected problem, so there is no answer. Tell an admin."
        log.info("a question %s in %.1f s", result, time.monotonic() - started)
