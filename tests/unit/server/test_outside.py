"""Reached from the internet: through a proxy on the server itself that speaks HTTPS to the visitor.

`visitor` sends what Tailscale sends (ipn/ipnlocal/serve.go, addProxyForwardedHeaders): the Host that the
visitor typed, X-Forwarded-Proto, and X-Forwarded-For with exactly one address, theirs.
"""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from people import PASSWORD
from pydantic import ValidationError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from plank.server.api import accounts, guard
from plank.server.api.accounts import Role, SlowDown
from plank.server.api.app import create_app
from plank.server.settings import ServerSettings

NAME = "plank.example.ts.net"
PUBLIC = f"https://{NAME}"
HOME = "http://192.168.1.10:8420"
WRONG = {"name": "Dev", "password": "wrong"}


@pytest.fixture
def settings(tmp_path):
    return ServerSettings(data_folder=tmp_path / "server", public_url=PUBLIC, secure_cookies=True)


@pytest.fixture
def dev(app):
    """An account. Not a `Person`, who signs in over plain HTTP."""
    with app.state.db.write() as con:
        person = accounts.create_person(con, "Dev", {Role.ADMIN, Role.DESIGNER}, "test")
        link = accounts.make_link(con, person, 24, "test")
    accounts.choose_password(app.state.db, link, PASSWORD)


def visitor(app, address="203.0.113.5", **headers) -> TestClient:
    """Someone on the internet."""
    sent = {"host": NAME, "origin": PUBLIC, "x-forwarded-proto": "https", "x-forwarded-for": address}
    # The same wrapping that uvicorn does with the options in __main__.py
    wrapped = ProxyHeadersMiddleware(app, "127.0.0.1")
    return TestClient(
        wrapped, headers=sent | headers, client=("127.0.0.1", 50000), follow_redirects=False, base_url=PUBLIC
    )


def at_home(app, computer="192.168.1.7", **headers) -> TestClient:
    return TestClient(
        ProxyHeadersMiddleware(app, "127.0.0.1"),
        headers={"origin": HOME} | headers,
        client=(computer, 50000),
        follow_redirects=False,
        base_url=HOME,
    )


def sign_in(page, name="Dev", password=PASSWORD):
    return page.post("/sign-in", data={"name": name, "password": password})


# --- Signing in ---


def test_signing_in_from_outside(app, dev):
    page = visitor(app)
    reply = sign_in(page)
    assert reply.status_code == 303 and reply.headers["location"] == "/"
    assert "secure" in reply.headers["set-cookie"].lower()
    assert "Hello, Dev" in page.get("/").text
    assert page.post("/sign-out").status_code == 303


def test_a_one_time_link_starts_with_the_public_address_and_works(app, dev):
    page = visitor(app)
    sign_in(page)
    text = page.post("/accounts", data={"name": "Kim", "role": "designer"}).text
    link = re.search(rf"{PUBLIC}(/set-password/[^<\s]+)", text)[1]
    kim = visitor(app, "198.51.100.9")
    assert "Choose a password, Kim" in kim.get(link).text
    assert kim.post(link, data={"password": PASSWORD, "again": PASSWORD}).status_code == 200
    assert sign_in(kim, "Kim").status_code == 303


def test_at_home_passwords_go_to_the_https_address(app, dev):
    """The browser would not keep the cookie there, and the password would travel unencrypted."""
    home = at_home(app)
    for reply in (home.get("/sign-in"), sign_in(home), home.get("/set-password/1.x")):
        assert reply.status_code == 200 and "set-cookie" not in reply.headers
        assert f'href="{PUBLIC}/' in reply.text and "<input" not in reply.text


def test_the_file_manager_works_at_both_addresses(app, dev):
    page = visitor(app)
    sign_in(page)
    token = re.search(r"plank_[^<]+", page.post("/tokens", data={"name": "pc", "kind": "files"}).text)[0]
    for client in (at_home(app), visitor(app)):
        assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).json()["name"] == "Dev"


def test_secure_cookies_and_https_go_together():
    for wrong in ({"public_url": PUBLIC}, {"secure_cookies": True}):
        with pytest.raises(ValidationError, match="secure_cookies must be on"):
            ServerSettings(**wrong)


# --- Behind the proxy ---


def test_redirects_stay_on_https(app):
    assert visitor(app).get("/").headers["location"] == "/sign-in"  # without a name, so always the same one
    assert visitor(app).get("/sign-in/").headers["location"] == f"{PUBLIC}/sign-in"


@pytest.mark.parametrize("origin", ["https://evil.example", f"http://{NAME}", "null", HOME])
def test_a_form_from_another_site_is_refused(app, dev, origin):
    page = visitor(app, origin=origin)
    assert sign_in(page).status_code == 403


def test_https_is_remembered_by_browsers_but_only_there(app):
    assert "max-age" in visitor(app).get("/sign-in").headers["strict-transport-security"]
    assert "strict-transport-security" not in at_home(app).get("/sign-in").headers


def test_nothing_answers_from_outside_before_the_public_address_is_set(tmp_path):
    """Someone typed the command that starts Funnel too early."""
    app = create_app(ServerSettings(data_folder=tmp_path / "other", public_url=HOME))
    for path in ("/sign-in", "/", "/set-password/1.x", "/api/me", "/static/plank.css"):
        assert visitor(app).get(path).status_code == 403, path
    assert at_home(app).get("/sign-in").status_code == 200


# --- Wrong passwords, by network address ---


def test_a_stranger_does_not_lock_out_the_real_person(app, dev):
    for _ in range(SlowDown.FREE):
        assert sign_in(visitor(app), password="wrong").status_code == 401
    assert sign_in(visitor(app)).status_code == 429
    assert sign_in(visitor(app, "198.51.100.9")).status_code == 303


@pytest.mark.parametrize("through", ["192.168.1.66", "203.0.113.200", "::1"])
def test_only_the_local_proxy_is_believed(app, dev, through):
    """Others can write the headers, but Plank then counts their own address and sees plain HTTP."""
    logged = []
    app.state.slow_down.attempt = lambda name, network: logged.append(network)
    app.state.settings = app.state.settings.model_copy(update={"secure_cookies": False, "public_url": HOME})
    sign_in(at_home(app, through, **{"x-forwarded-for": "10.9.9.9", "x-forwarded-proto": "https"}))
    assert logged == ["::/64" if through == "::1" else through]


def test_one_home_is_one_network(app, dev):
    """A home or phone has billions of IPv6 addresses, all with the same first half."""
    for number in range(SlowDown.FREE):
        sign_in(visitor(app, f"2001:db8:1:2::{number:x}"), password="wrong")
    assert sign_in(visitor(app, "2001:db8:1:2:ffff::1")).status_code == 429
    assert sign_in(visitor(app, "2001:db8:1:3::1")).status_code == 303


def test_a_failed_sign_in_is_logged_with_its_network(app, dev, caplog):
    sign_in(visitor(app), password="wrong")
    assert "failed sign-in for Dev from 203.0.113.5" in caplog.text


# --- What strangers can send ---


def test_strangers_cannot_send_much(app, dev):
    page, body = visitor(app), b"x" * (guard.LARGEST_FROM_STRANGERS + 1)
    for path in ("/sign-in", "/tokens", "/api/projects", "/no-such-page"):
        assert page.post(path, content=body).status_code == 413
    for header in ("Bearer x", "Bearer plank_1.wrong", "Basic YQ"):
        reply = page.post("/api/projects", content=body, headers={"Authorization": header})
        assert reply.status_code == 413
    assert page.put(f"/api/files/{'0' * 64}", content=body).status_code == 401


def test_the_file_manager_can_send_a_long_list_of_files(app, dev):
    page = visitor(app)
    sign_in(page)
    token = re.search(r"plank_[^<]+", page.post("/tokens", data={"name": "pc", "kind": "files"}).text)[0]
    body = b" " * guard.LARGEST_FROM_STRANGERS + b"{}"
    reply = page.post("/api/projects", content=body, headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code == 422  # read, and then refused for what it says


def test_a_body_that_arrives_too_slowly_is_given_up(app, monkeypatch):
    monkeypatch.setattr(guard, "SECONDS_FOR_STRANGERS", 0.2)
    monkeypatch.setattr(guard, "SECONDS_FOR_REST", 0.2)
    headers = [(b"content-length", b"1000"), (b"content-type", b"application/x-www-form-urlencoded"),
               (b"host", b"testserver"), (b"origin", b"http://testserver")]  # fmt: skip
    scope = {"type": "http", "method": "POST", "path": "/sign-in", "raw_path": b"/sign-in", "scheme": "http",
             "query_string": b"", "root_path": "", "headers": headers, "client": ("1.2.3.4", 1),
             "server": ("testserver", 80), "http_version": "1.1"}  # fmt: skip
    sent = []

    async def drip():
        await asyncio.sleep(0.05)
        return {"type": "http.request", "body": b"n", "more_body": True}

    async def send(message):
        sent.append(message)

    asyncio.run(asyncio.wait_for(app(scope, drip, send), 5))
    assert sent[0]["status"] == 400


def test_a_long_method_does_not_fill_the_log(app, caplog):
    caplog.set_level("INFO")
    visitor(app).request("X" * 5000, "/sign-in")
    assert "X" * 10 in caplog.text and "X" * 11 not in "".join(
        r.getMessage() for r in caplog.records if r.name.startswith("plank")
    )
