"""The portal's pages about one design (versions, what changed, violations), and the first page's status."""

import pytest
from people import Person, browser
from test_context_tools import Design, faster_arm

from plank.server.api.accounts import Role, TokenKind


@pytest.fixture
def lab(settings, monkeypatch, convention):
    """demo v0001 and v0002 can be read; the arm's gear changed between them."""
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")
    lab.push(New="new")
    lab.publish("v0002", faster_arm)
    lab.pat = Person(lab.app, "Pat", Role.PROGRAMMER)
    return lab


PAGES = ["/designs/demo", "/designs/demo/v0002/changes", "/designs/demo/v0001/violations"]


def test_the_versions_of_a_design(lab):
    page = lab.pat.page.get("/designs/demo").text
    assert "v0002" in page and "v0001" in page and "by Dev" in page
    assert '<a href="/designs/demo/v0002/changes">What changed</a>' in page
    assert "/api/projects/demo/cache/v0002/CAD.md" in page
    assert 'href="/designs/demo"' in lab.pat.page.get("/").text


def test_a_version_that_was_not_read(lab):
    lab.push(New="new", Newer="newer")
    page = lab.pat.page.get("/designs/demo").text
    assert "v0003" in page and "not read" in page
    assert "This describes v0002, not the newest version v0003" in page
    reply = lab.pat.page.get("/designs/demo/v0003/changes")
    assert reply.status_code == 404 and "not in cache" in reply.text


def test_what_a_push_changed(lab):
    page = lab.pat.page.get("/designs/demo/v0002/changes").text
    assert "Compared with v0001" in page
    assert "ARM, Gear ratio: was 6:1" in page and "now 10T -&gt; 48T = 4.8:1" in page
    assert "LIFT" not in page
    first = lab.pat.page.get("/designs/demo/v0001/changes").text
    assert "There is no earlier version" in first and "This is an old version" in first


def test_the_violations_of_a_version(lab):
    page = lab.pat.page.get("/designs/demo/v0002/violations").text
    assert "<h2>missing-parameter: 1</h2>" in page and "MOTOR_LIFT_PORT" in page
    assert "&#39;Example Bracket.ipt&#39; is used 1 time(s) but was not found" in page


def test_text_from_a_push_is_never_html(lab):
    files = lab.files | {"New.ipt": b"new"}
    body = lab.design.body(files, lab.design.latest(), libraries=[{"project": "parts", "version": "v0001"}])
    body["message"] = "<script>alert(1)</script> lighter arm"
    assert lab.design.ask("POST", "/api/projects/demo/versions", json=body).status_code == 200
    page = lab.pat.page.get("/designs/demo").text
    assert "&lt;script&gt;alert(1)&lt;/script&gt; lighter arm" in page and "<script>" not in page


def test_what_does_not_exist(lab):
    for address in ["/designs/nothing", "/designs/demo/v0099/violations", "/designs/demo/v0099/changes"]:
        reply = lab.pat.page.get(address)
        assert reply.status_code == 404, address
    for address in ["/designs/a%2Fb", "/designs/demo/1/changes", "/designs/demo/v0001/x"]:
        assert lab.pat.page.get(address).status_code in (404, 422), address


def test_a_parts_library_has_versions_but_no_cache(lab):
    page = lab.pat.page.get("/designs/parts").text
    assert "parts library" in page and "v0001" in page and "not read" in page


# --- Who may do what ----------------------------------------------------------------------------------


def test_strangers_are_sent_to_sign_in(lab):
    for address in PAGES:
        reply = browser(lab.app).get(address)
        assert reply.status_code == 303 and reply.headers["location"] == "/sign-in"
        assert "demo" not in reply.text


def test_ai_tokens_do_not_get_the_pages(lab):
    """An admin may open demo to AI tools, but these pages are for people only."""
    for kind in TokenKind:
        header = lab.pat.token(kind)
        for address in PAGES:
            reply = browser(lab.app).get(address, headers=header)
            assert reply.status_code == 403 and "6:1" not in reply.text, (kind, address)


def test_everyone_who_may_read_gets_them(lab):
    for person in (lab.admin, lab.dev, lab.pat):
        for address in PAGES:
            assert person.page.get(address).status_code == 200, (person, address)


def test_the_first_page_says_what_ai_tools_may_read(lab, settings):
    assert "Redaction is on. AI tools such as Claude Code may read every design" in lab.pat.page.get("/").text
    lab.app.state.settings = settings.model_copy(update={"redaction": False})  # this test's own app
    assert "They may read no design" in lab.pat.page.get("/").text
    off = {"ai_projects": ["demo"], "redaction": False}
    lab.app.state.settings = settings.model_copy(update=off)
    page = lab.pat.page.get("/").text
    assert "They may read only these designs, which an admin chose: demo." in page
