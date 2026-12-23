"""The Ask page, and the computers that run the model for it."""

import json
import logging
import threading
import time

import pytest
from people import Person, browser
from test_context_tools import Design

from plank.server.api import model_routes
from plank.server.api.accounts import Role, TokenKind
from plank.server.llm import ModelAway, ModelDesk


@pytest.fixture
def lab(settings, monkeypatch, convention):
    monkeypatch.setattr(model_routes, "WAIT", 0.4)
    monkeypatch.setattr(model_routes, "LOOK", 0.05)
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")
    lab.pc = lab.host()
    lab.pat = Person(lab.app, "Pat", Role.PROGRAMMER)
    return lab


def work(lab, text):
    """The Windows PC answers the next request."""
    until(lambda: (asked := lab.pc.ask("POST", "/model/next")).status_code == 200 and give(lab, asked, text))


def give(lab, asked, text):
    number = asked.json()["id"]
    return lab.pc.ask("POST", f"/model/{number}/reply", json={"text": text}).status_code == 204


def until(true):
    end = time.monotonic() + 10
    while not true():
        assert time.monotonic() < end
        time.sleep(0.02)


def question(person, text="What is the gear ratio of the arm?", project="demo"):
    return person.page.post("/ask", data={"project": project, "question": text})


RIGHT = json.dumps({"do": "answer", "facts": [1], "text": "The arm's ratio is 6:1.", "unit": ""})


def test_from_question_to_answer(lab, caplog):
    caplog.set_level(logging.DEBUG)
    lab.pc.ask("POST", "/model/next")  # it is there
    assert question(lab.pat).status_code == 303
    page = lab.pat.page.get("/ask").text
    assert 'http-equiv="refresh"' in page and "Looking in demo" in page
    work(lab, RIGHT)
    until(lambda: "refresh" not in lab.pat.page.get("/ask").text)
    page = lab.pat.page.get("/ask").text
    assert "The arm&#39;s ratio is 6:1." in page and "From demo v0001" in page
    assert "CAD.md &gt; Motors &gt; Named motors" in page
    assert "gear ratio of the arm" not in caplog.text and "6:1" not in caplog.text
    other = Person(lab.app, "Olga", Role.PROGRAMMER)
    assert "6:1" not in other.page.get("/ask").text  # everybody sees only their own


def test_an_older_answer_says_that_it_is_older(lab):
    lab.pc.ask("POST", "/model/next")
    question(lab.pat)
    work(lab, RIGHT)
    until(lambda: "refresh" not in lab.pat.page.get("/ask").text)
    lab.push(note="new")
    lab.publish("v0002")
    assert "v0002 can be read now, and this answer is about v0001" in lab.pat.page.get("/ask").text


def test_without_a_model_the_page_says_so(lab):
    reply = question(lab.pat)
    assert reply.status_code == 503 and "model is not available" in reply.text
    assert "gear ratio of the arm" in reply.text  # what was typed stays
    assert "It is not available" in lab.pat.page.get("/").text


def test_one_question_at_a_time_and_not_too_long(lab):
    lab.pc.ask("POST", "/model/next")
    assert question(lab.pat, "x" * 301).status_code == 400 and question(lab.pat, "  ").status_code == 400
    assert question(lab.pat).status_code == 303
    assert question(lab.pat).status_code == 429
    work(lab, RIGHT)


def test_the_model_gives_up(lab):
    lab.pc.ask("POST", "/model/next")
    question(lab.pat)
    work(lab, None)
    until(lambda: "model is not available" in lab.pat.page.get("/ask").text)


def test_a_design_that_does_not_exist(lab):
    lab.pc.ask("POST", "/model/next")
    question(lab.pat, project="secret")
    until(lambda: "refresh" not in lab.pat.page.get("/ask").text)
    assert "<article>" in lab.pat.page.get("/ask").text


def test_text_from_the_model_is_never_html(lab):
    lab.pc.ask("POST", "/model/next")
    # A tag of one letter: the checks refuse an answer when a word of the question, such as "script",
    # is in no fact
    question(lab.pat, "What is the <b>gear ratio</b> of the arm?")
    work(lab, json.dumps({"do": "answer", "facts": [1, 2], "text": "<img src=x> ARM is 6:1", "unit": ""}))
    until(lambda: "refresh" not in lab.pat.page.get("/ask").text)
    page = lab.pat.page.get("/ask").text
    assert "ARM is 6:1" in page and "&lt;b&gt;gear ratio" in page
    assert "<b>gear" not in page and "<img" not in page


# --- Who may do what ----------------------------------------------------------------------------------


def test_programs_do_not_get_the_page(lab):
    """An AI tool's token may read only the projects that an admin opened, and this page has no such limit."""
    for kind in TokenKind:
        header = lab.pat.token(kind)
        visitor = browser(lab.app)
        for reply in (
            visitor.get("/ask", headers=header),
            visitor.post("/ask", data={"project": "demo", "question": "ratio?"}, headers=header),
        ):
            assert reply.status_code == 403 and "demo" not in reply.text


def test_only_a_host_gets_the_requests(lab):
    for header in (None, lab.pat.token(), lab.pat.token(TokenKind.AI)):
        visitor = browser(lab.app)
        for address in ("/api/host/model/next", "/api/host/model/1/reply"):
            reply = visitor.post(address, json={"text": "1"}, headers=header)
            assert reply.status_code == (401 if header is None else 403)


def test_a_reply_that_nobody_waits_for(lab):
    reply = lab.pc.ask("POST", "/model/7/reply", json={"text": "x"})
    assert reply.status_code == 410
    assert lab.pc.ask("POST", "/model/7/reply", json={"text": "x" * 5001}).status_code == 422


def test_a_computer_cannot_answer_for_another():
    desk, got = ModelDesk(), []
    assert not desk.is_ready and desk.take(1) is None and desk.is_ready
    asking = threading.Thread(target=lambda: got.append(desk.ask([], {}, wait=5)))
    asking.start()
    until(lambda: (taken := desk.take(1)) and got.append(taken["id"]) is None)
    assert not desk.give(got[0], 2, "wrong") and desk.give(got[0], 1, "right")
    asking.join()
    assert got[1:] == ["right"]


def test_the_model_is_away_after_a_while():
    now = [0.0]
    desk = ModelDesk(clock=lambda: now[0])
    desk.take(1)
    now[0] = 30
    with pytest.raises(ModelAway):
        desk.ask([], {})
    desk.take(1)
    with pytest.raises(ModelAway):
        desk.ask([], {}, wait=0.01)
    assert desk.take(1) is None  # nobody waits for it any more


def test_a_parts_list_is_shown_as_a_table_without_the_model(lab):
    lab.pc.ask("POST", "/model/next")  # a computer has been here, but answers nothing
    question(lab.pat, "What is the BOM of the arm?")
    until(lambda: "is made of" in lab.pat.page.get("/ask").text)
    page = lab.pat.page.get("/ask").text
    assert "<th>In all levels</th>" in page and "<td>27ABC-300-001 Arm Plate.ipt</td>" in page
