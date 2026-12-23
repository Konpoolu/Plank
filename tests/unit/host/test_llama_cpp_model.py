"""The local model through llama.cpp's llama-server, with a pretend one that the model starts itself."""

import json
import subprocess
import sys
import threading
import time

import pytest
from pydantic import ValidationError

from plank.host.model import LlamaCppModel, ModelFailed, ModelHelper
from plank.host.settings import HostSettings

# A venv's python.exe on Windows only starts the real one as a child, which stopping it would leave running
PYTHON = getattr(sys, "_base_executable", sys.executable)

# Started as `python -m pretend_llama --port ...`, as the real one is as `llama-server -m FILE --port ...`
PRETEND = """
import argparse, json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Llama(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer({"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/apply-template":
            return self.answer({"prompt": "".join(m["content"] for m in body["messages"])})
        if self.path == "/completion":
            return self.answer({"content": json.dumps(body)})
        schema = body["response_format"]["json_schema"]["schema"]
        content = json.dumps({"schema": schema, "most": body["max_tokens"]})
        self.answer({"choices": [{"message": {"content": content}}]})

    def answer(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def log_message(self, *_):
        pass

options = argparse.ArgumentParser()
options.add_argument("--port")
given, _ = options.parse_known_args()
HTTPServer(("127.0.0.1", int(given.port)), Llama).serve_forever()
"""


def free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def make(tmp_path, monkeypatch):
    (tmp_path / "pretend_llama.py").write_text(PRETEND, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    made = []

    def make(module="pretend_llama", **options):
        model = LlamaCppModel(
            f"http://127.0.0.1:{free_port()}", module, program=PYTHON, folder=tmp_path / "host", **options
        )
        made.append(model)
        return model

    yield make
    for model in made:
        model.unload()


def test_it_starts_llama_server_and_answers_in_the_form(make):
    model = make()
    said = json.loads(model.reply([{"role": "user", "content": "hi"}], {"type": "object"}))
    assert said == {"schema": {"type": "object"}, "most": 300}
    first = model._process.pid
    model.reply([], {})
    assert model._process.pid == first  # one process for many questions
    assert model._pid_file.read_text() == str(first)


def test_it_opens_the_answer_of_a_model_that_always_reasons(make):
    said = json.loads(
        make(answer_start="<answer>").reply([{"role": "user", "content": "hi"}], {"type": "object"})
    )
    assert said == {
        "prompt": "hi<answer>",
        "n_predict": 300,
        "temperature": 0,
        "json_schema": {"type": "object"},
    }


def test_stopping_gives_the_memory_back_at_once(make):
    model = make()
    model.reply([], {})
    process = model._process
    model.unload()
    assert process.poll() is not None and not model._pid_file.exists()
    model.reply([], {})  # the next question starts it again
    assert model._process.poll() is None


def test_it_stops_when_idle(make):
    model = make(idle_seconds=0.2)
    model.reply([], {})
    model.tidy()
    assert model._process is not None  # used a moment ago
    time.sleep(0.3)
    model.tidy()
    assert model._process is None


def test_a_missing_or_failing_program_is_a_failed_reply(make):
    with pytest.raises(ModelFailed, match="stopped while loading"):
        make("no_such_module").reply([], {})
    model = make()
    model._program = "no-such-llama-server"
    with pytest.raises(ModelFailed, match="did not start"):
        model.reply([], {})


def test_one_left_over_from_a_killed_worker_is_stopped(make):
    model = make()
    port = model._address.rsplit(":", 1)[1]
    command = [PYTHON, "-m", "pretend_llama", "--port", port]
    left = subprocess.Popen(command)
    end = time.monotonic() + 10
    while not model._ready():
        assert time.monotonic() < end
        time.sleep(0.1)
    model._pid_file.parent.mkdir(parents=True, exist_ok=True)
    model._pid_file.write_text(str(left.pid))
    model.reply([], {})
    assert left.wait(10) is not None
    assert model._process.pid != left.pid


def test_the_settings_for_llama_cpp():
    settings = HostSettings(
        model="C:/models/m.gguf", model_server="llama.cpp", model_address="http://127.0.0.1:8080"
    )
    assert settings.model_program == "llama-server" and settings.model_arguments == []
    with pytest.raises(ValidationError):
        HostSettings(model_server="vllm")
    with pytest.raises(ValidationError):
        HostSettings(model_server="llama.cpp", model_address="http://10.0.0.2:8080")


@pytest.mark.skipif(not hasattr(subprocess, "CREATE_NO_WINDOW"), reason="only Windows opens windows")
def test_the_model_opens_no_window(make, monkeypatch):
    flags, start = [], subprocess.Popen

    def popen(*command, **how):
        flags.append(how.get("creationflags"))
        return start(*command, **how)

    monkeypatch.setattr(subprocess, "Popen", popen)
    model = make()
    model.reply([], {})
    model.unload()
    assert flags == [subprocess.CREATE_NO_WINDOW]


def test_one_left_over_is_stopped_before_inventor_reads(make):
    """Not only at the next question: it holds most of this PC's memory. Its number was forgotten here."""
    left, model = make(), make()
    left.reply([], {})
    process, left._process = left._process, None  # its worker was killed
    model._address, model._http = left._address, left._http
    model.unload()
    assert process.wait(10) is not None and not model._pid_file.exists()


def test_the_model_ends_with_the_worker(make):
    model = make()
    helper = ModelHelper(model, lambda: None, threading.Event())
    model.reply([], {})
    process = model._process
    helper.stop()
    assert process.poll() is not None


def test_a_model_that_cannot_be_stopped_is_used_again_later(make, monkeypatch):
    model = make()
    helper = ModelHelper(model, lambda: None, threading.Event())

    def refuse():
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(model, "unload", refuse)
        with pytest.raises(PermissionError), helper.paused():
            pass
    assert not helper._inventor.is_set() and not helper._running.locked()
