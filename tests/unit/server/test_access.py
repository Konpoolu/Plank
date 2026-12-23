"""Who may do what. With test_accounts.py, this covers every case under "Tests" in docs/accounts.md."""

import pytest
from fastapi.routing import APIRoute
from people import browser

from plank.server.api import accounts
from plank.server.api.access import PUBLIC
from plank.server.api.accounts import ROLE_RIGHTS, TOKEN_RIGHTS, Right, Role, TokenKind
from plank.server.api.app import ROUTERS

PUBLIC_ROUTES = {
    ("GET", "/static/plank.css"),
    ("GET", "/sign-in"),
    ("POST", "/sign-in"),
    ("GET", "/set-password/{link}"),
    ("POST", "/set-password/{link}"),
}


def all_routes():
    """Every (method, path, needed right), so that a route added later is tested too."""
    for router in ROUTERS:
        for route in router.routes:
            assert isinstance(route, APIRoute), f"{route} would skip the role check"
            for method in route.methods:
                yield method, route.path, getattr(route.endpoint, "plank_needs", None)


ROUTES = sorted(all_routes(), key=str)
CLOSED = [(m, p, n) for m, p, n in ROUTES if (m, p) not in PUBLIC_ROUTES]


def fill(path: str) -> str:
    values = {"{person}": "1", "{token}": "1", "{project}": "robot", "{version}": "v0001"}
    values |= {"{sha256}": "0" * 64, "{job}": "1", "{path:path}": "CAD.md"}
    for name, value in values.items():
        path = path.replace(name, value)
    return path


def test_only_the_expected_routes_are_public():
    assert {(m, p) for m, p, needed in ROUTES if needed == PUBLIC} == PUBLIC_ROUTES


@pytest.mark.parametrize("method, path, needed", CLOSED)
def test_refused_without_a_sign_in(app, method, path, needed):
    reply = browser(app).request(method, fill(path))
    if path.startswith("/api/"):
        assert reply.status_code == 401 and reply.json()["code"] == "not_signed_in"
    else:
        assert reply.status_code == 303 and reply.headers["location"] == "/sign-in"


@pytest.mark.parametrize("method, path, needed", CLOSED)
def test_refused_with_the_wrong_role(app, admin, designer, programmer, method, path, needed):
    people = {Role.ADMIN: admin, Role.DESIGNER: designer, Role.PROGRAMMER: programmer}
    for role, person in people.items():
        if needed not in ROLE_RIGHTS[role] | {Right.OWN_TOKENS}:
            assert person.page.request(method, fill(path)).status_code == 403, role
        for kind in TokenKind:
            if needed not in ROLE_RIGHTS[role] & TOKEN_RIGHTS[kind]:
                reply = browser(app).request(method, fill(path), headers=person.token(kind))
                assert reply.status_code == 403, (role, kind)


@pytest.mark.parametrize("method, path, needed", CLOSED)
def test_a_host_token_opens_only_the_hosts_routes(app, method, path, needed):
    with app.state.db.write() as con:
        token = accounts.create_host(con, "Shop PC", "test")
    reply = browser(app).request(method, fill(path), headers={"Authorization": f"Bearer {token}"})
    if needed == Right.HOST:
        assert path.startswith("/api/host/") and reply.status_code not in (401, 403)
    else:
        assert not path.startswith("/api/host/") and reply.status_code == 403


def test_no_person_has_the_right_of_a_host():
    assert Right.HOST not in set().union(*ROLE_RIGHTS.values(), *TOKEN_RIGHTS.values())
    assert sum(needed == Right.HOST for _, _, needed in ROUTES) == 11


def test_a_new_route_is_refused_until_it_says_who_may_use_it(app, admin, anyone):
    @app.get("/api/new")
    def new():
        return "secret"

    assert admin.page.get("/api/new").status_code == 403
    assert anyone.get("/api/new").json()["code"] == "closed_route"


def test_the_table_in_accounts_md():
    assert ROLE_RIGHTS[Role.ADMIN] == {Right.READ, Right.DOWNLOAD, Right.ADMIN, Right.GATEWAY}
    assert Right.DOWNLOAD not in ROLE_RIGHTS[Role.PROGRAMMER]
    assert Right.PUSH not in ROLE_RIGHTS[Role.ADMIN] | ROLE_RIGHTS[Role.PROGRAMMER]
    # It may propose an edit (decision 70), but cannot push, approve, accept or download CAD
    assert TOKEN_RIGHTS[TokenKind.AI] == {Right.READ, Right.GATEWAY, Right.SUGGEST}


def test_a_person_can_have_two_roles(app, admin, designer):
    with app.state.db.write() as con:
        accounts.set_roles(con, designer.id, {Role.ADMIN, Role.DESIGNER}, "test")
    assert {"admin", "push"} <= set(designer.page.get("/api/me").json()["rights"])


def test_an_ai_token_only_reads_proposes_and_uses_the_gateway(app, designer):
    reply = browser(app).get("/api/me", headers=designer.token(TokenKind.AI))
    assert reply.json() == {"name": "Dev", "rights": ["gateway", "read", "suggest"]}


def test_a_disabled_account_stops_at_once(app, admin, designer):
    token = designer.token()
    assert designer.page.get("/api/me").status_code == 200
    assert browser(app).get("/api/me", headers=token).status_code == 200
    assert admin.page.post(f"/accounts/{designer.id}/disable").status_code == 303
    assert designer.page.get("/api/me").status_code == 401
    assert browser(app).get("/api/me", headers=token).status_code == 401
    # Enabling it again does not bring old sessions and tokens back
    assert admin.page.post(f"/accounts/{designer.id}/enable").status_code == 303
    assert designer.page.get("/api/me").status_code == 401
    assert browser(app).get("/api/me", headers=token).status_code == 401


def test_a_cancelled_token_stops_and_the_others_do_not(app, designer):
    first, second = designer.token(), designer.token()
    assert designer.page.post("/tokens/1/cancel").status_code == 303
    assert browser(app).get("/api/me", headers=first).status_code == 401
    assert browser(app).get("/api/me", headers=second).status_code == 200


def test_nobody_can_cancel_someone_elses_token(app, designer, programmer):
    token = designer.token()
    assert programmer.page.post("/tokens/1/cancel").status_code == 404
    assert browser(app).get("/api/me", headers=token).status_code == 200


@pytest.mark.parametrize(
    "header",
    [
        "",
        "Bearer",
        "Bearer x",
        "Bearer plank_1.wrong",
        "Bearer plank_é.x",
        "Bearer plank_host_1.x",
        "Basic YQ",
    ],
)
def test_a_bad_token_is_refused_even_with_a_good_cookie(designer, header):
    designer.token()
    assert designer.page.get("/api/me", headers={"Authorization": header.encode()}).status_code == 401


@pytest.mark.parametrize("origin", ["http://evil.example", "null", ""])
def test_a_form_from_another_site_is_refused(designer, origin):
    reply = designer.page.post("/tokens", data={"name": "x", "kind": "files"}, headers={"origin": origin})
    assert reply.status_code == 403
