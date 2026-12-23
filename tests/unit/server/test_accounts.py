import contextlib
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from people import PASSWORD, browser

from plank.server import clock
from plank.server.__main__ import main
from plank.server.api import accounts
from plank.server.api.accounts import Role, SlowDown
from plank.server.credentials import hash_password, password_matches
from plank.server.database import Database


def later(monkeypatch, hours):
    moment = datetime.now(UTC) + timedelta(hours=hours)
    monkeypatch.setattr(clock, "now", lambda: moment)


def link_in(page: str) -> str:
    return re.search(r"http://testserver(/set-password/[^<\s]+)", page)[1]


def test_from_new_account_to_signed_in(app, admin):
    page = admin.page.post("/accounts", data={"name": "  Zoë  Q ", "role": ["designer", "programmer"]}).text
    link, zoe = link_in(page), browser(app)
    assert "Choose a password, Zoë Q" in zoe.get(link).text
    assert zoe.get(link).status_code == 200  # looking at it does not use it up
    wrong = zoe.post(link, data={"password": PASSWORD, "again": "something else"})
    assert wrong.status_code == 400 and "different" in wrong.text
    assert zoe.post(link, data={"password": "short", "again": "short"}).status_code == 400
    assert zoe.post(link, data={"password": PASSWORD, "again": PASSWORD}).status_code == 200
    reply = zoe.post("/sign-in", data={"name": "zoë q", "password": PASSWORD})
    assert reply.status_code == 303
    cookie = reply.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=43200" in cookie
    assert "Hello, Zoë Q" in zoe.get("/").text


def test_a_link_works_once(app, designer):
    data = {"password": "another password", "again": "another password"}
    assert browser(app).post(f"/set-password/{designer.link}", data=data).status_code == 410
    assert browser(app).get(f"/set-password/{designer.link}").status_code == 410


def test_a_link_expires(app, admin, designer, monkeypatch):
    link = link_in(admin.page.post(f"/accounts/{designer.id}/link").text)
    later(monkeypatch, 23.9)
    assert browser(app).get(link).status_code == 200
    later(monkeypatch, 24.1)
    assert browser(app).get(link).status_code == 410
    data = {"password": "another password", "again": "another password"}
    assert browser(app).post(link, data=data).status_code == 410


def test_a_new_link_replaces_the_old_one_and_ends_sessions_when_used(app, admin, designer):
    old = link_in(admin.page.post(f"/accounts/{designer.id}/link").text)
    new = link_in(admin.page.post(f"/accounts/{designer.id}/link").text)
    assert browser(app).get(old).status_code == 410
    assert designer.page.get("/api/me").status_code == 200  # nothing changes until it is used
    data = {"password": "another password", "again": "another password"}
    assert browser(app).post(new, data=data).status_code == 200
    assert designer.page.get("/api/me").status_code == 401


def test_a_session_expires(designer, monkeypatch):
    later(monkeypatch, 11.9)
    assert designer.page.get("/api/me").status_code == 200
    later(monkeypatch, 12.1)
    assert designer.page.get("/api/me").status_code == 401


def test_signing_out(designer):
    cookie = designer.page.cookies["plank_session"]
    assert designer.page.post("/sign-out").status_code == 303
    designer.page.cookies.set("plank_session", cookie)  # a kept copy of the cookie is useless
    assert designer.page.get("/api/me").status_code == 401


def test_the_last_admin_cannot_lock_everyone_out(admin, designer):
    assert admin.page.post(f"/accounts/{admin.id}/disable").status_code == 409
    assert admin.page.post(f"/accounts/{admin.id}/roles", data={"role": ["designer"]}).status_code == 409
    assert admin.page.get("/accounts").status_code == 200  # and nothing was half done
    admin.page.post("/accounts", data={"name": "New", "role": "admin"})  # has not chosen a password yet
    assert admin.page.post(f"/accounts/{admin.id}/disable").status_code == 409
    assert admin.page.post(f"/accounts/{designer.id}/roles", data={"role": ["admin"]}).status_code == 303
    assert admin.page.post(f"/accounts/{admin.id}/disable").status_code == 303


@pytest.mark.parametrize("name, roles", [
    ("Dev", ["admin"]), ("DEV", ["admin"]), (" ", ["admin"]), ("x" * 41, ["admin"]), ("New", []),
    ("New", ["king"]),
])  # fmt: skip
def test_bad_accounts_are_refused(app, admin, designer, name, roles):
    assert admin.page.post("/accounts", data={"name": name, "role": roles}).status_code in (400, 409, 422)
    with app.state.db.read() as con:
        assert [p["name"] for p in accounts.list_people(con)] == ["Ada", "Dev"]


def test_names_are_shown_as_text(admin):
    admin.page.post("/accounts", data={"name": "<b>Bob</b>", "role": "designer"})
    page = admin.page.get("/accounts").text
    assert "&lt;b&gt;Bob" in page and "<b>Bob" not in page


def test_wrong_passwords_slow_down(app, designer):
    page, wrong = browser(app), {"name": "Dev", "password": "wrong"}
    codes = [page.post("/sign-in", data=wrong).status_code for _ in range(SlowDown.FREE)]
    assert codes == [401] * SlowDown.FREE
    blocked = page.post("/sign-in", data={"name": "dev", "password": PASSWORD})
    assert blocked.status_code == 429 and "Wait" in blocked.text
    assert browser(app).post("/sign-in", data={"name": "Ada", "password": PASSWORD}).status_code == 303


def test_the_wait_grows_to_a_limit_and_success_clears_it(monkeypatch):
    seconds, slow, waits = [0.0], SlowDown(), []
    monkeypatch.setattr(accounts.time, "monotonic", lambda: seconds[0])
    for _ in range(12):
        slow.attempt("dev", "home")
        waits.append(slow._names["dev", "home"][1] - seconds[0])
        seconds[0] += waits[-1]
    assert waits == [0, 0, 0, 0, 2, 4, 8, 16, 32, 60, 60, 60]
    slow.worked("dev", "home")
    slow.attempt("dev", "home")
    slow.attempt("dev", "home")


def test_unknown_and_disabled_people_get_the_same_answer(app, admin, designer):
    admin.page.post(f"/accounts/{designer.id}/disable")
    tries = [("Nobody", PASSWORD), ("Dev", PASSWORD), ("Ada", "wrong")]
    replies = [browser(app).post("/sign-in", data={"name": n, "password": p}) for n, p in tries]
    assert {r.status_code for r in replies} == {401}
    assert len({r.text for r in replies}) == 1


def test_passwords_are_hashed_with_their_own_salt():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert password_matches(PASSWORD, first) and not password_matches("wrong", first)
    assert not password_matches(PASSWORD, None)


def test_secrets_are_never_logged_or_stored(app, admin, settings, caplog):
    caplog.set_level(logging.DEBUG)
    link = link_in(admin.page.post("/accounts", data={"name": "Kim", "role": "designer"}).text)
    kim = browser(app)
    kim.get(link)
    kim.post(link, data={"password": PASSWORD})  # an incomplete form
    kim.post(link, data={"password": PASSWORD, "again": PASSWORD})
    kim.post("/sign-in", data={"name": "Kim", "password": PASSWORD})
    cookie = kim.cookies["plank_session"]
    browser(app).post("/sign-in", data={"name": PASSWORD, "password": "x"})  # typed in the wrong box
    token = re.search(r"plank_[^<]+", kim.post("/tokens", data={"name": "pc", "kind": "files"}).text)[0]
    kim.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    kim.get(f"/no-such-page/{token}")
    stored = b"".join(f.read_bytes() for f in settings.data_folder.glob("plank.sqlite3*"))
    # httpx is the test's own browser, not Plank
    logged = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("http"))
    for secret in (PASSWORD, link.split(".")[1], cookie.split(".")[1], token.split(".")[1]):
        assert secret not in logged
        assert secret.encode() not in stored
    assert "Kim signed in" in logged and "failed sign-in for an unknown name" in logged


def test_a_bad_form_does_not_repeat_what_was_typed(anyone):
    reply = anyone.post("/sign-in", data={"password": PASSWORD})
    assert reply.status_code == 422 and PASSWORD not in reply.text


def test_a_crash_is_explained_without_details(admin, monkeypatch):
    def broken(*_):
        raise RuntimeError("the inside story")

    monkeypatch.setattr(accounts, "list_people", broken)
    reply = admin.page.get("/accounts")
    assert reply.status_code == 500
    assert "server log" in reply.text and "inside story" not in reply.text
    assert "default-src 'none'" in reply.headers["content-security-policy"]


def test_a_crash_is_in_the_log_with_its_status(admin, monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(accounts, "list_people", lambda _: 1 / 0)
    admin.page.get("/accounts")
    assert "GET /accounts -> 500" in caplog.text and "ZeroDivisionError" in caplog.text


def test_an_impossible_account_number_is_a_bad_request(admin):
    for address in (f"/accounts/{10**30}/disable", f"/tokens/{10**30}/cancel"):
        assert admin.page.post(address).status_code == 422


def test_a_busy_database_does_not_stop_a_token(app, designer, monkeypatch):
    """Noting when a token was last used is only for the Tokens page."""
    token = designer.token()

    @contextlib.contextmanager
    def busy(self):
        raise sqlite3.OperationalError("database is locked")
        yield

    monkeypatch.setattr(Database, "write", busy)
    assert browser(app).get("/api/me", headers=token).status_code == 200


def test_large_or_endless_bodies_are_refused(designer):
    assert designer.page.post("/tokens", content=b"x" * 20_000_001).status_code == 413
    assert designer.page.post("/tokens", content=iter([b"x"])).status_code == 413


def test_the_first_admin_command(tmp_path, capsys):
    file = tmp_path / "settings.yaml"
    file.write_text(f"data_folder: '{(tmp_path / 'data').as_posix()}'\npublic_url: http://testserver\n")
    assert main(["--settings", str(file), "create-admin", "Ada", "--designer"]) == 0
    link = link_in(capsys.readouterr().out).split("/")[-1]
    assert link not in "".join(f.read_text() for f in (tmp_path / "data" / "logs").glob("*.log"))
    with Database(tmp_path / "data" / "plank.sqlite3").read() as con:
        assert accounts.list_people(con)[0]["roles"] == ["admin", "designer"]
        assert accounts.check_link(con, link)[1] == "Ada"


def test_the_command_does_not_turn_others_into_admins(designer, settings, tmp_path, capsys):
    file = tmp_path / "settings.yaml"
    file.write_text(f"data_folder: '{settings.data_folder.as_posix()}'\n")
    assert main(["--settings", str(file), "create-admin", "Dev"]) == 1
    assert "not an admin" in capsys.readouterr().err
    assert Role.ADMIN not in designer.page.get("/api/me").json()["rights"]


@pytest.mark.parametrize("text", ["port: 99999999", "port: [1", "just words", "5"])
def test_bad_settings_are_explained(tmp_path, capsys, text):
    file = tmp_path / "settings.yaml"
    file.write_text(text)
    assert main(["--settings", str(file), "run"]) == 1
    assert "The settings cannot be used" in capsys.readouterr().err
