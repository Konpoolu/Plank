"""The local model on the Windows PC, with a pretend Ollama. It must never run while Inventor does."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError

from plank.host.extract.errors import Unreachable
from plank.host.model import LocalModel, ModelFailed, ModelHelper
from plank.host.settings import HostSettings


@pytest.fixture
def ollama():
    class Ollama(BaseHTTPRequestHandler):
        asked, status, answering = [], 200, False

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            Ollama.asked.append((self.path, body))
            Ollama.answering = self.path == "/api/chat"
            time.sleep(0.2 if Ollama.answering else 0)
            Ollama.answering = False
            self.send_response(Ollama.status)
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "hello"}}).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Ollama.address = f"http://127.0.0.1:{server.server_address[1]}"
    yield Ollama
    server.shutdown()


class PlankServer:
    def __init__(self):
        self.replies, self.away = [], False

    def next_for_model(self):
        if self.away:
            raise Unreachable("gone")
        return {"id": len(self.replies) + 1, "messages": [{"role": "user", "content": "hi"}], "form": {}}

    def give_reply(self, number, text):
        self.replies.append(text)


def until(true):
    end = time.monotonic() + 10
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


@pytest.fixture
def helper(ollama):
    stopping, server = threading.Event(), PlankServer()
    helper = ModelHelper(LocalModel(ollama.address, "small"), lambda: server, stopping)
    helper.server = server
    helper.start()
    yield helper
    stopping.set()
    helper._thread.join(5)


def test_it_answers_one_after_another(helper, ollama):
    until(lambda: len(helper.server.replies) >= 2)
    assert helper.server.replies[0] == "hello"
    path, body = ollama.asked[0]
    assert path == "/api/chat" and body["model"] == "small" and body["options"]["num_ctx"] == 8192


def test_never_while_inventor_runs(helper, ollama):
    for _ in range(3):
        until(lambda: ollama.answering)  # Inventor is wanted in the middle of a reply
        with helper.paused():
            assert not ollama.answering
            assert ollama.asked[-1] == (
                "/api/generate",
                {"model": "small", "keep_alive": 0},
            )  # memory is free
            asked = len(ollama.asked)
            time.sleep(0.3)
            assert len(ollama.asked) == asked
    until(lambda: ollama.answering)


def test_it_goes_on_after_inventor_failed(helper, ollama):
    with pytest.raises(OSError), helper.paused():
        raise OSError
    done = len(helper.server.replies)
    until(lambda: len(helper.server.replies) > done)


def test_ollama_is_missing_or_refuses(helper, ollama):
    ollama.status = 404
    until(lambda: None in helper.server.replies)
    with pytest.raises(ModelFailed):
        LocalModel("http://127.0.0.1:9", "small").reply([], {})
    LocalModel("http://127.0.0.1:9", "small").unload()


def test_only_this_computer_may_run_the_model():
    assert HostSettings().model == ""
    for address in (
        "http://192.168.1.5:11434",
        "https://example.com:443",
        "http://127.0.0.1:1@example.com:80",
    ):
        with pytest.raises(ValidationError):
            HostSettings(model_address=address)
