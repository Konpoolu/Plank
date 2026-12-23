"""Passwords and random secrets. The database only ever holds hashes of them."""

import hashlib
import hmac
import secrets
import threading

from plank.server.errors import Refused

# scrypt is slow and uses 32 MB on purpose, so that a stolen database is expensive to guess from
_N, _R, _P = 2**15, 8, 3
_MEMORY = 64 * 1024 * 1024
_two_at_once = threading.Semaphore(2)  # the server is small; a crowd signing in must not fill its memory
_in_line = threading.BoundedSemaphore(10)  # with more waiting, they would hold up every other request too


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${_scrypt(password, salt, _N, _R, _P).hex()}"


def password_matches(password: str, stored: str | None) -> bool:
    """Takes as long for a person who does not exist (None), so the time taken reveals nothing."""
    _, n, r, p, salt, expected = (stored or _NOBODY).split("$")
    found = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(found, bytes.fromhex(expected)) and stored is not None


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if not _in_line.acquire(blocking=False):
        raise Refused(503, "busy", "Many people are signing in right now. Try again in a few seconds.")
    try:
        with _two_at_once:
            return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=_MEMORY)
    finally:
        _in_line.release()


_NOBODY = f"scrypt${_N}${_R}${_P}${'00' * 16}${'00' * 64}"


# Sessions, tokens and one-time links are "<row number>.<secret>". The number finds the row, and then the
# hashes are compared in constant time.


def new_secret() -> tuple[str, str]:
    """A long random value and the hash to store."""
    secret = secrets.token_urlsafe(32)
    return secret, _sha256(secret)


def split_value(value: str) -> tuple[int, str] | None:
    number, dot, secret = value.partition(".")
    if not dot or not (number.isascii() and number.isdigit()) or len(number) > 15:
        return None
    return int(number), secret


def secret_matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(_sha256(secret), stored_hash)


def _sha256(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8", "surrogateescape")).hexdigest()
