"""What Plank keeps for this person on this PC: sign-in, logs and the window's settings.

Never in the CAD workspace.
"""

import ipaddress
import os
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import field_validator

from plank.client.errors import Problem
from plank.shared.schema import Schema, canonical_json


class SignIn(Schema):
    server: str  # such as http://192.168.1.10:8420. People may leave out the http:// or https://
    token: str

    @field_validator("server")
    @classmethod
    def _full_address(cls, typed: str) -> str:
        return full_address(typed)


def full_address(typed: str) -> str:
    """What a person typed as the server, with http:// or https:// in front.

    Without either, only an address that is clearly on the own network gets http://. Guessing it for a
    public one would send the token unencrypted.
    """
    typed = typed.strip().rstrip("/")
    if "://" in typed:
        return typed
    try:
        host = urlsplit(f"//{typed}").hostname or ""
        own_network = ipaddress.ip_address(host).is_private
    except ValueError:  # a name
        own_network = "." not in host or host.endswith((".local", ".localhost"))
    return f"http://{typed}" if own_network else f"https://{typed}"


def refuse_unencrypted(address: str) -> None:
    """Before a new sign-in: over plain http:// everyone on the way could read the token.

    A company may have names of its own for its own network, so for a name it counts where it leads.
    """
    parts = urlsplit(address)
    if parts.scheme != "http":
        return
    try:
        found = {item[4][0] for item in socket.getaddrinfo(parts.hostname, None)}
    except (OSError, UnicodeError):
        return  # it leads nowhere, so nothing is sent, and the sign-in says that it cannot be reached
    if any(ipaddress.ip_address(host.partition("%")[0]).is_global for host in found):
        raise Problem(
            f"{address} is on the internet, and with http:// your token would travel unencrypted. Use"
            f" https://{parts.netloc} instead."
        )


class Settings(Schema):
    """What the window remembers."""

    workspace: str | None = None


def home() -> Path:
    if folder := os.environ.get("PLANK_HOME"):
        return Path(folder)
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Plank"
    return Path.home() / ".local" / "share" / "plank"


def log_folder() -> Path:
    return home() / "logs"


def _sign_in_file() -> Path:
    return home() / "sign-in.json"


def save_sign_in(sign_in: SignIn) -> None:
    """Keep the token in this person's own folder, which Windows hides from the PC's other users."""
    file = _sign_in_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.unlink(missing_ok=True)
    with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as opened:
        opened.write(canonical_json(sign_in))


def load_sign_in() -> SignIn:
    try:
        return SignIn.model_validate_json(_sign_in_file().read_bytes())
    except FileNotFoundError:
        raise Problem(
            "You are not signed in on this PC. Make a token on the Tokens page of the Plank server, then run:"
            " plank sign-in SERVER"
        ) from None
    except ValueError:
        raise Problem("The saved sign-in cannot be read. Sign in again with: plank sign-in SERVER") from None


def load_settings() -> Settings:
    try:
        return Settings.model_validate_json((home() / "window.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return Settings()


def save_settings(settings: Settings) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "window.json").write_text(canonical_json(settings), encoding="utf-8")


def forget_sign_in() -> None:
    _sign_in_file().unlink(missing_ok=True)
