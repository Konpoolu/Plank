"""The file manager and the server with a proxy between them, as with Tailscale Funnel.

The proxy here is plain HTTP and adds the headers that Tailscale adds; to the server that looks the same. The
HTTPS part was tried by hand (docs/file-manager-results.md).
"""

import http.client
import http.server
import re
import runpy
import threading

import httpx
import pytest
from plank_lab import REPOSITORY, ROBOT, Pc

from plank.client import server as client_server
from plank.server.api.accounts import Role

PUBLIC = "https://plank.example.ts.net"


class Proxy(http.server.BaseHTTPRequestHandler):
    """Passes bodies on piece by piece, and always replaces the visitor's own X-Forwarded headers."""

    protocol_version = "HTTP/1.1"
    server_port = 0  # Plank's

    def _pass_on(self):
        there = http.client.HTTPConnection("127.0.0.1", self.server_port, timeout=60)
        there.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
        for name, value in self.headers.items():
            if not name.lower().startswith("x-forwarded-"):
                there.putheader(name, value)
        there.putheader("X-Forwarded-For", "203.0.113.5")
        there.putheader("X-Forwarded-Proto", "https")
        there.endheaders()
        left = int(self.headers.get("Content-Length", 0))
        while left:
            piece = self.rfile.read(min(left, 64_000))
            there.send(piece)
            left -= len(piece)
        reply = there.getresponse()
        self.send_response_only(reply.status)
        for name, value in reply.getheaders():
            if name.lower() not in ("connection", "transfer-encoding"):
                self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        while piece := reply.read(64_000):
            self.wfile.write(piece)
        there.close()

    do_GET = do_POST = do_PUT = _pass_on

    def log_message(self, *_):
        pass


@pytest.fixture
def outside(lab):
    """The address of a proxy in front of a server that is set up for access from outside."""
    state = lab.inside.config.app.state
    state.settings = state.settings.model_copy(update={"public_url": PUBLIC, "secure_cookies": True})
    handler = type("ThisProxy", (Proxy,), {"server_port": lab.port})
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{proxy.server_port}"
    proxy.shutdown()
    proxy.server_close()


def test_push_outside_and_pull_at_home(lab, outside):
    ana, ben = Pc(lab, "Ana"), Pc(lab, "Ben")
    lab.address = outside
    cleo = Pc(lab, "Cleo")
    cleo.write(ROBOT | {"Large.ipt": bytes(range(256)) * 100_000})
    cleo.ok("create", "robot", "27ABC Robot")
    cleo.ok("push", "-m", "from outside")
    ana.ok("pull", "robot")  # at the home address, in the same moment
    assert ana.files() == cleo.files()
    ana.write({"27ABC-000 Robot.iam": b"changed at home"})
    ana.ok("push", "-m", "at home")
    cleo.ok("pull")
    assert ana.files() == cleo.files() and ben.server.me().name == "Ben"


def test_signing_in_through_the_real_server(lab, outside):
    """uvicorn itself decides here whom it believes, not a test's stand-in."""
    headers = {"host": "plank.example.ts.net", "origin": PUBLIC}
    page = httpx.Client(base_url=outside, headers=headers, trust_env=False)
    assert "<form" in page.get("/sign-in").text
    reply = page.post("/sign-in", data={"name": "nobody", "password": "wrong"})
    assert reply.status_code == 401
    direct = httpx.get(f"{lab.address}/sign-in", trust_env=False).text
    assert "<form" not in direct and re.search(f'href="{PUBLIC}/sign-in"', direct)


def test_the_script_that_tries_the_connection(lab, outside, monkeypatch, capsys):
    script = runpy.run_path(str(REPOSITORY / "deploy" / "try_outside.py"))
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    token = lab.token("Ana", Role.DESIGNER)
    monkeypatch.setattr("getpass.getpass", lambda _: token)
    for _ in range(2):  # the second run replaces the files of the first
        assert script["main"]([outside, "--small", "5", "--large-mb", "3"]) == 0
        shown = capsys.readouterr().out
        assert "WORKS. All 6 files" in shown and "0 times" in shown and token not in shown
    assert lab.versions("connection-test") == 2
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert script["main"]([outside]) == 1 and lab.versions("connection-test") == 2


def test_a_server_that_starts_again_behind_tailscale(lab, outside, monkeypatch):
    """Tailscale then answers by itself with 502. That is a short fault, and no wrong address."""
    left = [2]
    real = Proxy._pass_on

    def busy(self):
        if left[0]:
            left[0] -= 1
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            real(self)

    monkeypatch.setattr(Proxy, "do_GET", busy)
    monkeypatch.setattr(client_server, "WAITS", (0, 0, 0))
    lab.address = outside
    cleo = Pc(lab, "Cleo")
    cleo.ok("projects")
    assert left == [0]
    left[0] = 99
    assert "cannot be reached" in cleo.fails("projects")


def test_an_upload_that_the_server_refuses_unread_is_not_called_a_lost_server(lab, outside, monkeypatch):
    """Funnel drops the reply that a server gives before it has read a large body (K77)."""

    def cut(self):
        self.close_connection = True
        self.connection.close()

    monkeypatch.setattr(Proxy, "do_PUT", cut)
    monkeypatch.setattr(client_server, "WAITS", (0, 0, 0))
    lab.address = outside
    cleo = Pc(lab, "Cleo")
    cleo.write({"27ABC-000 Robot.iam": b"top"})
    cleo.ok("create", "robot", "27ABC Robot")
    said = cleo.fails("push", "-m", "x")
    assert "server answers, but sending this file was cut off 4 times" in said and "Robot.iam" in said
    assert lab.versions() == 0
