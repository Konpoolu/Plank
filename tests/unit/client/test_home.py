import pytest

from plank.client import home
from plank.client.errors import Problem
from plank.client.home import SignIn, refuse_unencrypted


@pytest.mark.parametrize("typed, full", [
    ("192.168.1.10:8420", "http://192.168.1.10:8420"),
    (" 10.0.0.5/ ", "http://10.0.0.5"),
    ("localhost:8420", "http://localhost:8420"),
    ("plankserver:8420", "http://plankserver:8420"),
    ("server.local", "http://server.local"),
    ("[fd00::1]:8420", "http://[fd00::1]:8420"),
    ("plank.example.ts.net", "https://plank.example.ts.net"),
    ("plank.example.ts.net/", "https://plank.example.ts.net"),
    ("203.0.113.5.nip.example:8420", "https://203.0.113.5.nip.example:8420"),
    ("8.8.8.8", "https://8.8.8.8"),
    ("[2606:4700::1]", "https://[2606:4700::1]"),
    ("http://plank.example.com", "http://plank.example.com"),  # typed on purpose
    ("https://192.168.1.10", "https://192.168.1.10"),
])  # fmt: skip
def test_a_token_is_not_sent_unencrypted_by_mistake(typed, full):
    assert SignIn(server=typed, token="x").server == full


@pytest.mark.parametrize("address, leads_to, refused", [
    ("http://8.8.8.8:8420", "8.8.8.8", True),
    ("http://plank.example.com", "8.8.8.8", True),
    ("http://plank.corp.example.com", "10.1.2.3", False),  # a company's own name for its own network
    ("http://100.74.0.1:8420", "100.74.0.1", False),  # Tailscale encrypts this itself
    ("http://192.168.1.10:8420", "192.168.1.10", False),
    ("http://nowhere.example.com", None, False),
    ("https://plank.example.com", "8.8.8.8", False),
])  # fmt: skip
def test_a_new_sign_in_over_the_internet_must_be_encrypted(address, leads_to, refused, monkeypatch):
    def look_up(host, port):
        if leads_to is None:
            raise OSError("no such name")
        return [(None, None, None, "", (leads_to, 0))]

    monkeypatch.setattr(home.socket, "getaddrinfo", look_up)
    if refused:
        with pytest.raises(Problem, match="unencrypted. Use https://"):
            refuse_unencrypted(address)
    else:
        refuse_unencrypted(address)
