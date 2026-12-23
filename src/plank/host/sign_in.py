"""Which server the worker belongs to, and the token that proves it. Kept in the host's data folder only."""

import ipaddress
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import field_validator

from plank.shared.schema import Schema, canonical_json


class NotPrivate(Exception):
    """The token was not stored, because others on this PC could read it. The message is for people."""


class SignIn(Schema):
    server: str
    token: str

    @field_validator("server")
    @classmethod
    def _safe(cls, typed: str) -> str:
        return safe_address(typed)

    @field_validator("token")
    @classmethod
    def _whole(cls, typed: str) -> str:
        if not typed or not all("!" <= letter <= "~" for letter in typed):
            raise ValueError("this is not a whole Plank token. Copy it again")
        return typed


def safe_address(typed: str) -> str:
    """The server's address in full. Plain http:// shows the token to others, so only at home."""
    typed = typed.strip().rstrip("/")
    own = _on_own_network(urlsplit(typed if "://" in typed else f"//{typed}").hostname or "")
    address = typed if "://" in typed else f"{'http' if own else 'https'}://{typed}"
    parts = urlsplit(address)
    extra = parts.path or parts.query or parts.fragment or "@" in address or address.endswith(":")
    # 134744072 and 0x8080808 are other ways to write 8.8.8.8
    number = re.fullmatch(r"\d+|0x.*", parts.hostname or "")
    if parts.scheme not in ("http", "https") or not parts.hostname or extra or number:
        raise ValueError(f"'{typed}' is not a server address. It looks like http://192.168.1.10:8420")
    if parts.scheme == "http" and not own:
        raise ValueError(
            f"{typed} is not on your own network, so the token would travel unencrypted. Use https:// instead"
        )
    return address


def _on_own_network(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_private  # this computer (127.0.0.1) counts too
    except ValueError:  # a name. Only a home network can know one without a dot
        ordinary = re.fullmatch(r"[a-z0-9._-]+", host)
        return bool(ordinary) and ("." not in host or host.endswith((".local", ".localhost")))


def _file(data_folder: Path) -> Path:
    return data_folder / "sign-in.json"


def save_sign_in(data_folder: Path, sign_in: SignIn) -> None:
    file = _file(data_folder)
    new = file.with_suffix(".new")
    file.parent.mkdir(parents=True, exist_ok=True)
    new.unlink(missing_ok=True)
    os.close(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # on Linux only this user may read it
    try:
        _only_for_this_user(new)  # while it is still empty
    except NotPrivate:
        new.unlink()
        raise
    new.write_text(canonical_json(sign_in), encoding="utf-8")
    for wait in (0.05, 0.1, 0.2, 0.5, 1.0):
        try:
            new.replace(file)  # in one step, because a running worker may be reading it
            return
        except PermissionError:  # Windows refuses at the very moment that the worker has it open
            time.sleep(wait)
    new.replace(file)


def _only_for_this_user(file: Path) -> None:
    """Windows gives a new file the permissions of its folder, and in C:\\plank every account may read."""
    if os.name != "nt":
        return
    system = Path(os.environ["SystemRoot"], "System32")  # in full: other programs are called whoami too
    hidden = {"capture_output": True, "text": True, "errors": "replace", "timeout": 60}
    hidden["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        who = subprocess.run([system / "whoami.exe", "/user", "/fo", "csv", "/nh"], **hidden)
        number = re.search(r"S-1-[\d-]+", who.stdout)  # the account's own number, the same in every language
        if number:
            only = ["/inheritance:r", "/grant:r", f"*{number[0]}:F"]
            if subprocess.run([system / "icacls.exe", file, *only], **hidden).returncode == 0:
                return
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise NotPrivate(
        f"Windows could not hide {file.parent} from other accounts on this PC, so the token was not stored."
        " Use a data_folder on an ordinary Windows disk (NTFS), then sign in again."
    )


def load_sign_in(data_folder: Path) -> SignIn | None:
    """None if this PC has not signed in, or the file cannot be used."""
    try:
        return SignIn.model_validate_json(_file(data_folder).read_bytes())
    except (OSError, ValueError):
        return None  # the error itself could show the token
