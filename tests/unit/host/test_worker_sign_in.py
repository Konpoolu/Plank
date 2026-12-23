import io
import os
import subprocess
from pathlib import Path

import pytest
from worker_lab import TOKEN, Lab

from plank.host import __main__ as main
from plank.host import sign_in as sign_in_module
from plank.host.settings import HostSettings, load_settings
from plank.host.sign_in import SignIn, load_sign_in, safe_address, save_sign_in


@pytest.fixture
def lab(tmp_path, fixtures, convention, gear_words):
    lab = Lab(tmp_path, fixtures, convention, gear_words)
    yield lab
    lab.close()


@pytest.mark.parametrize("typed, full", [
    ("192.168.1.10:8420", "http://192.168.1.10:8420"),
    (" http://127.0.0.1:8420/ ", "http://127.0.0.1:8420"),
    ("http://[::1]:8420", "http://[::1]:8420"),
    ("plankserver:8420", "http://plankserver:8420"),
    ("plank.example.ts.net", "https://plank.example.ts.net"),
    ("8.8.8.8", "https://8.8.8.8"),
])  # fmt: skip
def test_the_address_is_completed(typed, full):
    assert safe_address(typed) == full


@pytest.mark.parametrize("typed", [
    "http://plank.example.ts.net", "http://8.8.8.8:8420", "http://192.168.1.10@example.com", "", "ftp://nas",
    "https://example.com/portal", "http://",
    "http://134744072", "http://0x8080808:8420", "134744072", "http://%38.8.8.8", "http://１３４７４４０７２",
])  # fmt: skip
def test_unsafe_addresses_are_refused(typed):
    with pytest.raises(ValueError):
        safe_address(typed)


def sign_in(lab, monkeypatch, token: str, address: str = "") -> int:
    monkeypatch.setattr("builtins.input", lambda _: address)
    monkeypatch.setattr(main.getpass, "getpass", lambda _: token)
    return main.sign_in(HostSettings(server=lab.address, data_folder=lab.data))


def test_signing_in_checks_the_token_and_keeps_it(lab, monkeypatch, capsys):
    assert sign_in(lab, monkeypatch, "a-wrong-token") == 1
    assert sign_in(lab, monkeypatch, "half a token") == 1
    assert sign_in(lab, monkeypatch, TOKEN, "http://8.8.8.8") == 1
    assert load_sign_in(lab.data) is None
    assert sign_in(lab, monkeypatch, TOKEN) == 0
    assert load_sign_in(lab.data) == SignIn(server=lab.address, token=TOKEN)
    shown = "".join(capsys.readouterr())
    assert TOKEN not in shown and "half a token" not in shown and "a-wrong-token" not in shown


@pytest.mark.skipif(os.name != "nt", reason="on Linux the file is created with mode 600")
def test_other_windows_accounts_cannot_read_the_token(lab, monkeypatch):
    icacls = Path(os.environ["SystemRoot"], "System32/icacls.exe")
    lab.data.mkdir()
    everyone = [icacls, lab.data, "/grant", "*S-1-1-0:(OI)(CI)R"]  # as C:\\plank is open to every account
    subprocess.run(everyone, check=True, capture_output=True)
    assert sign_in(lab, monkeypatch, TOKEN) == 0
    rights = subprocess.run([icacls, lab.data / "sign-in.json"], capture_output=True, text=True).stdout
    assert rights.count(":(") == 1 and "(F)" in rights and "(I)" not in rights


@pytest.mark.skipif(os.name != "nt", reason="on Linux the file is created with mode 600")
def test_a_token_that_cannot_be_hidden_is_not_stored(lab, monkeypatch, capsys):
    failed = subprocess.CompletedProcess([], 5, stdout="S-1-5-21-1")
    monkeypatch.setattr(sign_in_module.subprocess, "run", lambda *_, **__: failed)
    assert sign_in(lab, monkeypatch, TOKEN) == 1
    assert "the token was not stored" in capsys.readouterr().err
    assert list(lab.data.glob("sign-in*")) == []


def test_the_settings_file_lists_every_setting_with_its_default(monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[3])
    monkeypatch.setattr("plank.host.settings.LOCAL_FILE", Path("no such file"))
    assert load_settings() == HostSettings()
    assert all(f"\n{name}:" in Path("config/host.yaml").read_text() for name in HostSettings.model_fields)


def test_without_a_sign_in_the_worker_says_what_to_do(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(main, "start_logging", lambda *_, **__: None)
    monkeypatch.setattr(main, "_only_one_worker", lambda: io.BytesIO())
    assert main.run(HostSettings(data_folder=tmp_path)) == 1
    assert "plank.host sign-in" in caplog.text


def test_signing_in_while_the_worker_reads_the_file(tmp_path, monkeypatch):
    """Windows refuses to replace a file that is open."""
    replace, refusals = Path.replace, [PermissionError(), PermissionError()]

    def sometimes(self, target):
        if refusals:
            raise refusals.pop()
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", sometimes)
    found = SignIn(server="http://127.0.0.1:8420", token=TOKEN)
    save_sign_in(tmp_path, found)
    assert load_sign_in(tmp_path) == found
