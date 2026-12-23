"""Limits on wrong passwords that count per network address. The basics are in test_accounts.py."""

import threading

import pytest
from people import PASSWORD, browser

from plank.server import credentials
from plank.server.api import accounts
from plank.server.api.accounts import SlowDown
from plank.server.errors import Refused


@pytest.fixture
def seconds(monkeypatch):
    """A clock that the test moves: seconds[0] += 60."""
    seconds = [0.0]
    monkeypatch.setattr(accounts.time, "monotonic", lambda: seconds[0])
    return seconds


def test_a_stranger_cannot_lock_out_a_real_person(seconds):
    slow = SlowDown()
    for number in range(1000):  # from everywhere at once
        slow.attempt("dev", f"stranger {number}")
    slow.attempt("dev", "school")


def test_guessing_many_names_from_one_network_is_slowed_down(seconds):
    slow = SlowDown()
    for number in range(SlowDown.BUDGET):
        slow.attempt(f"name {number}", "stranger")
    for _ in range(3):  # being refused does not make it longer
        with pytest.raises(Refused, match="Wait 61 seconds"):
            slow.attempt("another name", "stranger")
    slow.attempt("another name", "school")
    seconds[0] += SlowDown.REFILL + 1
    slow.attempt("another name", "stranger")
    with pytest.raises(Refused):
        slow.attempt("yet another name", "stranger")


def test_right_passwords_never_use_up_a_shared_network(seconds):
    slow = SlowDown()
    for number in range(200):
        slow.attempt(f"student {number}", "school")
        slow.worked(f"student {number}", "school")


def test_invented_names_and_networks_do_not_fill_the_memory(seconds, monkeypatch):
    monkeypatch.setattr(SlowDown, "REMEMBERED", 50)
    slow = SlowDown()
    for number in range(500):
        slow.attempt("dev", f"network {number}")
    assert len(slow._names) == len(slow._networks) == 50


def test_a_crowd_of_sign_ins_does_not_hold_up_everyone_else(app, designer, monkeypatch):
    monkeypatch.setattr(credentials, "_in_line", threading.BoundedSemaphore(1))
    with credentials._in_line:
        reply = browser(app).post("/sign-in", data={"name": "Dev", "password": PASSWORD})
    assert reply.status_code == 503 and "few seconds" in reply.text
    assert browser(app).post("/sign-in", data={"name": "Dev", "password": PASSWORD}).status_code == 303
