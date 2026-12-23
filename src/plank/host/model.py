"""Runs the local language model on this PC, through Ollama or llama.cpp's llama-server, for the questions
that the server has.

The model and Inventor never run at the same time, because this PC has too little memory and speed for both.
Inventor comes first: it waits only until the reply in progress is finished.
"""

import contextlib
import logging
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from plank.host.extract.errors import Refused, Unreachable
from plank.host.together import Together

log = logging.getLogger("plank.host.model")

CONTEXT = (
    8192  # tokens: the rules, the facts and a few tries. Ollama would cut a longer talk without an error
)
LONGEST_REPLY = 300  # tokens


class ModelFailed(Exception):
    """The message is for a log: it never holds a question or a CAD value."""


class LocalModel:
    def __init__(self, address: str, name: str, seconds: float = 90):
        self.name = name
        self._http = httpx.Client(base_url=address, timeout=seconds, trust_env=False)

    def reply(self, messages: list[dict], form: dict) -> str:
        """`form` is a JSON schema. The model can only write text that fits it."""
        asked = {
            "model": self.name,
            "messages": messages,
            "format": form,
            "stream": False,
            "think": False,
            "keep_alive": "5m",
            # The same question gets the same answer. A penalty for repeating would punish copying values
            "options": {
                "num_ctx": CONTEXT,
                "num_predict": LONGEST_REPLY,
                "temperature": 0,
                "presence_penalty": 0,
            },
        }
        try:
            said = self._http.post("/api/chat", json=asked)
            said.raise_for_status()
            return said.json()["message"]["content"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise ModelFailed(type(error).__name__) from None

    def unload(self) -> None:
        """Give its memory back, because Inventor needs it."""
        try:
            self._http.post("/api/generate", json={"model": self.name, "keep_alive": 0}, timeout=10)
        except httpx.HTTPError:
            pass

    def tidy(self) -> None:
        """Ollama unloads an idle model by itself, after `keep_alive`."""


class LlamaCppModel:
    """Runs llama.cpp's llama-server as a child process, only while questions come (decision 81).

    Ollama cannot use the chat template of some newer models, such as Inkling 2 Mini; llama-server can. It has
    no request that unloads a model, so the worker stops the process to give the memory back, and starts it
    again for the next question.
    """

    def __init__(
        self,
        address: str,
        file: str,
        *,
        program: str = "llama-server",
        arguments: Sequence[str] = (),
        answer_start: str = "",
        seconds: float = 90,
        start_seconds: float = 180,
        idle_seconds: float = 300,
        folder: Path = Path("data/host"),
    ):
        self.name, self._address = file, address
        self._program, self._arguments = program, list(arguments)
        self._answer_start = answer_start
        self._start_seconds, self._idle_seconds = start_seconds, idle_seconds
        self._pid_file, self._log_file = folder / "llama-server.pid", folder / "logs" / "llama-server.log"
        self._http = httpx.Client(base_url=address, timeout=seconds, trust_env=False)
        self._process: subprocess.Popen | None = None
        self._together = Together()
        self._used = 0.0

    def reply(self, messages: list[dict], form: dict) -> str:
        """`form` is a JSON schema. The model can only write text that fits it."""
        self._start()
        try:
            return self._answer_only(messages, form) if self._answer_start else self._chat(messages, form)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as error:
            raise ModelFailed(type(error).__name__) from None
        finally:
            self._used = time.monotonic()

    def _chat(self, messages: list[dict], form: dict) -> str:
        asked = {
            "messages": messages,
            "max_tokens": LONGEST_REPLY,
            "temperature": 0,  # the same question gets the same answer
            "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "schema": form}},
        }
        return self._post("/v1/chat/completions", asked)["choices"][0]["message"]["content"]

    def _answer_only(self, messages: list[dict], form: dict) -> str:
        """For a model that always reasons first: its reasoning used up the whole reply, and left no answer.
        The prompt comes from the model's own template. Then we open its answer, where the form allows only
        JSON."""
        prompt = self._post("/apply-template", {"messages": messages})["prompt"] + self._answer_start
        asked = {"prompt": prompt, "n_predict": LONGEST_REPLY, "temperature": 0, "json_schema": form}
        return self._post("/completion", asked)["content"]

    def _post(self, path: str, asked: dict) -> dict:
        said = self._http.post(path, json=asked)
        said.raise_for_status()
        return said.json()

    def unload(self) -> None:
        """Stop the process: its memory is free at once."""
        process, self._process = self._process, None
        if process is None:
            self._stop_left_over()  # it would keep 11 GB of memory while Inventor reads
        else:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
        self._pid_file.unlink(missing_ok=True)

    def tidy(self) -> None:
        if self._process is not None and time.monotonic() - self._used > self._idle_seconds:
            log.info("llama-server was idle for %.0f s, so it stops", self._idle_seconds)
            self.unload()

    def _start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        if self._process is not None:  # it stopped by itself
            self.unload()
        self._stop_left_over()
        port = str(urlsplit(self._address).port)
        command = [self._program, "-m", self.name, "--host", "127.0.0.1", "--port", port]
        command += ["--ctx-size", str(CONTEXT), "--jinja", *self._arguments]
        self._log_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._log_file.open("ab") as output:
                self._process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    # The worker has no window, so Windows would open one for this at every first question
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except OSError as error:
            raise ModelFailed(f"llama-server did not start ({type(error).__name__})") from None
        self._together.add(self._process.pid)
        self._pid_file.write_text(str(self._process.pid), encoding="utf-8")
        end = time.monotonic() + self._start_seconds
        while time.monotonic() < end:
            if self._process.poll() is not None:
                self.unload()
                raise ModelFailed(f"llama-server stopped while loading; see {self._log_file}")
            if self._ready():
                return
            time.sleep(0.5)
        self.unload()
        raise ModelFailed("llama-server took too long to load")

    def _ready(self) -> bool:
        try:
            said = self._http.get("/health", timeout=2)
            return said.status_code == 200 and said.json().get("status") == "ok"
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    def _stop_left_over(self) -> None:
        """A worker that was killed leaves its llama-server running, with the memory and the port. The next
        one stops it, but only if something answers on the port, so that a number that Windows gave to another
        program since then is not stopped."""
        try:
            pid = int(self._pid_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if self._ready():
            log.info("stopping llama-server %d, left over from a worker before", pid)
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)
            time.sleep(1)
        self._pid_file.unlink(missing_ok=True)


def from_settings(settings) -> LocalModel | LlamaCppModel:
    """The model that config/host.yaml and config/host.local.yaml name. `settings` is a HostSettings."""
    if settings.model_server == "llama.cpp":
        return LlamaCppModel(
            settings.model_address,
            settings.model,
            program=settings.model_program,
            arguments=settings.model_arguments,
            answer_start=settings.model_answer_start,
            seconds=settings.model_reply_seconds,
            folder=settings.data_folder,
        )
    return LocalModel(settings.model_address, settings.model, settings.model_reply_seconds)


class ModelHelper:
    """Fetches one request after another from the server. Runs in a thread beside the worker."""

    def __init__(
        self, model: LocalModel | LlamaCppModel, server: Callable[[], object], stopping: threading.Event
    ):
        self._model, self._server, self._stopping = model, server, stopping
        self._running = threading.Lock()  # held by the model or by Inventor
        self._inventor = threading.Event()  # it runs, or waits for the reply in progress
        self._thread = threading.Thread(target=self._run, daemon=True, name="model")

    def start(self) -> None:
        self._thread.start()

    @contextlib.contextmanager
    def paused(self):
        """Inventor runs inside this."""
        self._inventor.set()
        try:
            with self._running:
                self._model.unload()
                yield
        finally:
            self._inventor.clear()

    def stop(self) -> None:
        """When the worker ends, which would leave the model in memory. Does not wait for a long reply."""
        if self._running.acquire(timeout=5):
            try:
                self._model.unload()
            finally:
                self._running.release()

    def _run(self) -> None:
        while not self._stopping.is_set():
            pause = 0.5
            if not self._inventor.is_set():
                try:
                    with self._running:
                        if self._one():
                            pause = 0
                        else:
                            self._model.tidy()
                except Unreachable:
                    with self._running:
                        self._model.tidy()
                    pause = 5
                except Refused as error:  # an older server, or the token. The worker explains the token
                    log.warning("the server has no questions for a model: %s", error)
                    pause = 60
                except Exception:
                    log.exception("unexpected problem with the model")
                    pause = 60
            self._stopping.wait(pause)

    def _one(self) -> bool:
        """True when there was a question."""
        server = self._server()
        asked = server.next_for_model()
        if asked is None:
            return False
        try:
            text = self._model.reply(asked["messages"], asked["form"])
        except ModelFailed as error:
            log.error("The model gave no reply (%s). Is it running, and does it have this model?", error)
            text = None
        server.give_reply(asked["id"], text)
        return True
