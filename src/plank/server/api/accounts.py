"""People, passwords, sessions, one-time links, personal tokens and Windows hosts. Rules: docs/accounts.md.

Functions that take a connection run inside the caller's transaction. Log who did what, never a secret.
"""

import contextlib
import logging
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass, replace
from enum import StrEnum

from plank.server.clock import stamp
from plank.server.credentials import (
    hash_password,
    new_secret,
    password_matches,
    secret_matches,
    split_value,
)
from plank.server.database import Connection, Database
from plank.server.errors import Refused

log = logging.getLogger("plank.server.accounts")

PASSWORD_LENGTH = (10, 200)
TOKEN_START = "plank_"  # makes a leaked token easy to recognise
HOST_START = "plank_host_"


class Role(StrEnum):
    ADMIN = "admin"
    DESIGNER = "designer"
    PROGRAMMER = "programmer"


class Right(StrEnum):
    """What a request needs. Together with ROLE_RIGHTS, this is the table in docs/accounts.md."""

    READ = "read"  # CAD.md, violations, history
    DOWNLOAD = "download"  # CAD files
    PUSH = "push"  # check out, push, restore
    SUGGEST = "suggest"
    REVIEW = "review"  # accept or reject a proposed version
    ADMIN = "admin"  # accounts, other people's locks, settings
    OWN_TOKENS = "own_tokens"  # everyone, but only when signed in with a password
    HOST = "host"  # the Windows host's own requests. No role and no personal token has it
    GATEWAY = (
        "gateway"  # an AI tool's requests to Anthropic, through the redacting gateway (docs/redaction.md)
    )


ROLE_RIGHTS = {
    Role.ADMIN: {Right.READ, Right.DOWNLOAD, Right.ADMIN, Right.GATEWAY},
    Role.DESIGNER: {Right.READ, Right.DOWNLOAD, Right.PUSH, Right.SUGGEST, Right.REVIEW, Right.GATEWAY},
    Role.PROGRAMMER: {Right.READ, Right.SUGGEST, Right.GATEWAY},
}


class TokenKind(StrEnum):
    FILES = "files"  # the file manager
    AI = "ai"  # an AI tool


# A token never has more than this, whatever its owner may do. None can manage accounts or make tokens.
TOKEN_RIGHTS = {
    TokenKind.FILES: {Right.READ, Right.DOWNLOAD, Right.PUSH},
    TokenKind.AI: {Right.READ, Right.GATEWAY, Right.SUGGEST},  # propose, never approve (decision 70)
}


@dataclass(frozen=True)
class Caller:
    """Who sent a request, and what they may do with the way they signed in."""

    id: int  # of the person, or of the host when the rights are only Right.HOST
    name: str
    rights: frozenset[Right]
    is_ai: bool = False  # signed in with an AI tool's token


# --- People -------------------------------------------------------------------------------------------


def create_person(con: Connection, name: str, roles: set[Role], by: str) -> int:
    name = _good_name(name)
    if find_person(con, name) is not None:
        raise Refused(409, "name_taken", f"There is already an account named {name}. Choose another name.")
    _need_role(roles)
    person = con.execute(
        "INSERT INTO people (name, name_key, created_at) VALUES (?, ?, ?)", (name, _key(name), stamp())
    ).lastrowid
    con.executemany("INSERT INTO roles VALUES (?, ?)", [(person, role) for role in sorted(roles)])
    log.info("%s created the account %s with roles %s", by, name, ", ".join(sorted(roles)))
    return person


def set_roles(con: Connection, person: int, roles: set[Role], by: str) -> None:
    name = _person(con, person)["name"]
    _need_role(roles)
    con.execute("DELETE FROM roles WHERE person = ?", (person,))
    con.executemany("INSERT INTO roles VALUES (?, ?)", [(person, role) for role in sorted(roles)])
    _need_an_admin(con)
    log.info("%s changed the roles of %s to %s", by, name, ", ".join(sorted(roles)))


def disable(con: Connection, person: int, by: str) -> None:
    """Their sessions, links and tokens stop working at once."""
    name = _person(con, person)["name"]
    con.execute("UPDATE people SET disabled_at = ? WHERE id = ? AND disabled_at IS NULL", (stamp(), person))
    con.execute("DELETE FROM sessions WHERE person = ?", (person,))
    con.execute("DELETE FROM links WHERE person = ?", (person,))
    con.execute(
        "UPDATE tokens SET cancelled_at = ? WHERE person = ? AND cancelled_at IS NULL", (stamp(), person)
    )
    _need_an_admin(con)
    log.info("%s disabled the account %s", by, name)


def enable(con: Connection, person: int, by: str) -> None:
    """The old password works again. Old tokens stay cancelled."""
    name = _person(con, person)["name"]
    con.execute("UPDATE people SET disabled_at = NULL WHERE id = ?", (person,))
    log.info("%s enabled the account %s", by, name)


def list_people(con: Connection) -> list[dict]:
    roles: dict[int, list[str]] = {}
    for row in con.execute("SELECT person, role FROM roles ORDER BY role"):
        roles.setdefault(row["person"], []).append(row["role"])
    people = con.execute("SELECT id, name, password, disabled_at FROM people ORDER BY name_key")
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "roles": roles.get(row["id"], []),
            "disabled": row["disabled_at"] is not None,
            "has_password": row["password"] is not None,
        }
        for row in people
    ]


def find_person(con: Connection, name: str) -> int | None:
    row = con.execute("SELECT id FROM people WHERE name_key = ?", (_key(name),)).fetchone()
    return row["id"] if row else None


def _good_name(name: str) -> str:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 40 or any(unicodedata.category(c).startswith("C") for c in name):
        raise Refused(400, "bad_name", "A name needs 1 to 40 ordinary characters. Choose another name.")
    return name


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _person(con: Connection, person: int):
    row = con.execute("SELECT * FROM people WHERE id = ?", (person,)).fetchone()
    if row is None:
        raise Refused(404, "no_person", "That account does not exist. Reload the page and try again.")
    return row


def _need_role(roles: set[Role]) -> None:
    if not roles:
        raise Refused(400, "no_role", "Choose at least one role. To shut someone out, disable the account.")


def _need_an_admin(con: Connection) -> None:
    left = con.execute(
        "SELECT 1 FROM people JOIN roles ON roles.person = people.id"
        " WHERE role = 'admin' AND disabled_at IS NULL AND password IS NOT NULL LIMIT 1"
    ).fetchone()
    if left is None:
        raise Refused(
            409,
            "last_admin",
            "This is the only admin who can sign in. Make someone else an admin first, and let them choose a"
            " password.",
        )


# --- One-time links and passwords ---------------------------------------------------------------------


def make_link(con: Connection, person: int, hours: int, by: str) -> str:
    """Return the secret part of a new link. Earlier links for the same person stop working."""
    row = _person(con, person)
    if row["disabled_at"]:
        raise Refused(409, "disabled", f"The account {row['name']} is disabled. Enable it first.")
    con.execute("DELETE FROM links WHERE person = ?", (person,))
    secret, secret_hash = new_secret()
    number = con.execute(
        "INSERT INTO links (person, secret_hash, expires_at) VALUES (?, ?, ?)",
        (person, secret_hash, stamp(hours=hours)),
    ).lastrowid
    log.info("%s made a one-time link for %s", by, row["name"])
    return f"{number}.{secret}"


def check_link(con: Connection, value: str) -> tuple[int, str]:
    """Return the id and name of the person a link is for, without using it up."""
    row = _find_secret(con, "links", value)
    if row is None or row["expires_at"] <= stamp():
        raise Refused(
            410, "bad_link", "This link has been used, replaced or has expired. Ask an admin for a new one."
        )
    return row["person"], _person(con, row["person"])["name"]


def choose_password(db: Database, link: str, password: str) -> str:
    """Use a link up and return the person's name. Signs them out everywhere else."""
    with db.read() as con:
        check_link(con, link)
    shortest, longest = PASSWORD_LENGTH
    if not shortest <= len(password) <= longest:
        raise Refused(400, "bad_password", f"Use {shortest} to {longest} characters for the password.")
    hashed = hash_password(password)  # slow, so not while holding the database
    with db.write() as con:
        person, name = check_link(con, link)  # again: someone may have used it meanwhile
        con.execute("DELETE FROM links WHERE person = ?", (person,))
        con.execute("DELETE FROM sessions WHERE person = ?", (person,))
        con.execute("UPDATE people SET password = ? WHERE id = ?", (hashed, person))
    log.info("%s chose a password", name)
    return name


class SlowDown:
    """Limits wrong passwords. Everything is counted per network address (`network_of`), so a stranger can
    only slow down their own network and never locks out the real person somewhere else.

    - One name from one network: waits 2 s after the 5th try, doubling up to 60 s.
    - All names from one network: 20 wrong tries, then one more each minute. People at one school share an
      address, so this is generous, and a right password costs nothing.
    """

    FREE, LONGEST = 5, 60
    BUDGET, REFILL = 20, 60  # tries, and seconds until one comes back
    REMEMBERED = 10_000  # names and networks kept; the oldest go first

    def __init__(self):
        self._lock = threading.Lock()
        self._names: dict[tuple[str, str], tuple[int, float]] = {}  # -> tries, time until which to wait
        self._networks: dict[str, float] = {}  # -> time at which the whole budget is back

    def attempt(self, name: str, network: str) -> None:
        """Count an attempt before checking it, so that many at the same moment are slowed down too."""
        with self._lock:
            now = time.monotonic()
            tries, until = self._names.get((name, network), (0, 0.0))
            full_again = max(self._networks.get(network, 0.0), now)
            wait = max(until, full_again - (self.BUDGET - 1) * self.REFILL) - now
            if wait > 0:
                raise Refused(
                    429, "slow_down", f"Too many wrong passwords. Wait {int(wait) + 1} seconds and try again."
                )
            tries += 1
            pause = min(2 ** (tries - self.FREE + 1), self.LONGEST) if tries >= self.FREE else 0
            self._remember(self._names, (name, network), (tries, now + pause))
            self._remember(self._networks, network, full_again + self.REFILL)

    def worked(self, name: str, network: str) -> None:
        with self._lock:
            self._names.pop((name, network), None)
            if network in self._networks:
                self._networks[network] -= self.REFILL

    def _remember(self, table: dict, key, value) -> None:
        table.pop(key, None)  # so that it becomes the newest
        table[key] = value
        if len(table) > self.REMEMBERED:
            del table[next(iter(table))]


def sign_in(db: Database, slow_down: SlowDown, name: str, password: str, hours: int, network: str) -> str:
    """Check a name and password and return the value for the session cookie."""
    counted = _key(name)[:100]
    slow_down.attempt(counted, network)
    with db.read() as con:
        row = con.execute("SELECT * FROM people WHERE name_key = ?", (_key(name),)).fetchone()
    right = password_matches(password[: PASSWORD_LENGTH[1] + 1], row["password"] if row else None)
    if not right or row["disabled_at"]:
        # The typed name is not logged when unknown: people sometimes type their password there
        log.warning("failed sign-in for %s from %s", row["name"] if row else "an unknown name", network)
        raise Refused(
            401, "wrong_password", "The name or password is wrong. Try again, or ask an admin for a new link."
        )
    slow_down.worked(counted, network)
    secret, secret_hash = new_secret()
    with db.write() as con:
        con.execute("DELETE FROM sessions WHERE expires_at <= ?", (stamp(),))
        number = con.execute(
            "INSERT INTO sessions (person, secret_hash, expires_at) VALUES (?, ?, ?)",
            (row["id"], secret_hash, stamp(hours=hours)),
        ).lastrowid
    log.info("%s signed in", row["name"])
    return f"{number}.{secret}"


def sign_out(con: Connection, session: str) -> None:
    row = _find_secret(con, "sessions", session)
    if row:
        con.execute("DELETE FROM sessions WHERE id = ?", (row["id"],))


# --- Personal tokens ----------------------------------------------------------------------------------


def create_token(con: Connection, caller: Caller, name: str, kind: TokenKind) -> str:
    """Return the token. Only its hash is kept, so it can never be shown again."""
    name = " ".join(name.split())
    if not 1 <= len(name) <= 40:
        raise Refused(400, "bad_name", "Give the token a name of 1 to 40 characters, such as 'laptop'.")
    secret, secret_hash = new_secret()
    number = con.execute(
        "INSERT INTO tokens (person, name, kind, secret_hash, created_at) VALUES (?, ?, ?, ?, ?)",
        (caller.id, name, kind, secret_hash, stamp()),
    ).lastrowid
    log.info("%s made token %s for %s", caller.name, number, kind)
    return f"{TOKEN_START}{number}.{secret}"


def list_tokens(con: Connection, caller: Caller) -> list[dict]:
    rows = con.execute(
        "SELECT id, name, kind, created_at, last_used_at FROM tokens"
        " WHERE person = ? AND cancelled_at IS NULL ORDER BY id",
        (caller.id,),
    )
    return [dict(row) for row in rows]


def cancel_token(con: Connection, caller: Caller, token: int) -> None:
    changed = con.execute(
        "UPDATE tokens SET cancelled_at = ? WHERE id = ? AND person = ? AND cancelled_at IS NULL",
        (stamp(), token, caller.id),
    ).rowcount
    if not changed:
        raise Refused(404, "no_token", "That token does not exist or is already cancelled. Reload the page.")
    log.info("%s cancelled token %s", caller.name, token)


# --- Windows hosts ------------------------------------------------------------------------------------
# A host is not a person: its token opens only /api/host/..., and no person can call those.


def create_host(con: Connection, name: str, by: str) -> str:
    """Return the host's token. Only its hash is kept, so it can never be shown again."""
    name = _good_name(name)
    if _find_host(con, name) is not None:
        raise Refused(
            409, "name_taken", f"There is already a host named {name}. Cancel it first, or use another name."
        )
    secret, secret_hash = new_secret()
    number = con.execute(
        "INSERT INTO hosts (name, name_key, secret_hash, created_at) VALUES (?, ?, ?, ?)",
        (name, _key(name), secret_hash, stamp()),
    ).lastrowid
    log.info("%s made a token for the host %s", by, name)
    return f"{HOST_START}{number}.{secret}"


def cancel_host(con: Connection, name: str, by: str) -> None:
    """Its token stops working at once. A job it was doing goes to another host when its lease ends."""
    host = _find_host(con, name)
    if host is None:
        raise Refused(404, "no_host", f"There is no host named {name}, or it is already cancelled.")
    con.execute("UPDATE hosts SET cancelled_at = ? WHERE id = ?", (stamp(), host))
    log.info("%s cancelled the host %s", by, name)


def _find_host(con: Connection, name: str) -> int | None:
    row = con.execute(
        "SELECT id FROM hosts WHERE name_key = ? AND cancelled_at IS NULL", (_key(name),)
    ).fetchone()
    return row["id"] if row else None


# --- Recognising a request ----------------------------------------------------------------------------


def caller_from_session(db: Database, value: str) -> Caller | None:
    with db.read() as con:
        row = _find_secret(con, "sessions", value)
        if row is None or row["expires_at"] <= stamp():
            return None
        return _caller(con, row["person"], limit=None)


def caller_from_token(db: Database, value: str) -> Caller | None:
    if not value.startswith(TOKEN_START):
        return None
    with db.read() as con:
        row = _find_secret(con, "tokens", value.removeprefix(TOKEN_START))
        if row is None or row["cancelled_at"]:
            return None
        kind = TokenKind(row["kind"])
        caller = _caller(con, row["person"], limit=TOKEN_RIGHTS[kind])
    if caller and (row["last_used_at"] or "") < stamp(hours=-1):  # not on every one of 1,000 uploads
        # Only for the Tokens page, so a busy or full database must not stop the request itself
        with contextlib.suppress(sqlite3.OperationalError), db.write() as con:
            con.execute("UPDATE tokens SET last_used_at = ? WHERE id = ?", (stamp(), row["id"]))
    return replace(caller, is_ai=kind is TokenKind.AI) if caller else None


def caller_from_host_token(db: Database, value: str) -> Caller | None:
    with db.read() as con:
        row = _find_secret(con, "hosts", value.removeprefix(HOST_START))
    if row is None or row["cancelled_at"]:
        return None
    return Caller(row["id"], row["name"], frozenset({Right.HOST}))


def _caller(con: Connection, person: int, limit: set[Right] | None) -> Caller | None:
    row = _person(con, person)
    if row["disabled_at"]:
        return None
    roles = [Role(r["role"]) for r in con.execute("SELECT role FROM roles WHERE person = ?", (person,))]
    rights = set().union(*(ROLE_RIGHTS[role] for role in roles))
    rights = rights | {Right.OWN_TOKENS} if limit is None else rights & limit
    return Caller(person, row["name"], frozenset(rights))


def _find_secret(con: Connection, table: str, value: str):
    parts = split_value(value)
    if parts is None:
        return None
    row = con.execute(f"SELECT * FROM {table} WHERE id = ?", (parts[0],)).fetchone()
    return row if row and secret_matches(parts[1], row["secret_hash"]) else None
