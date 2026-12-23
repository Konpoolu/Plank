"""Who may call which route. A route that says nothing is refused for everyone.

Every route names what it needs:

    @router.get("/api/projects")
    @needs(Right.READ)
    def list_projects(...): ...
"""

import ipaddress

from fastapi import Request

from plank.server.api.accounts import (
    HOST_START,
    Caller,
    Right,
    caller_from_host_token,
    caller_from_session,
    caller_from_token,
)
from plank.server.database import Database
from plank.server.errors import Refused, closed_to_ai

COOKIE = "plank_session"
# Plank's token for the gateway, where `authorization` holds the person's own Anthropic sign-in (redaction.md)
TOKEN_HEADER = "x-plank-token"
PUBLIC = "public"  # no sign-in needed


def needs(right: Right | str):
    """Say what a route needs: one Right, or PUBLIC."""

    def mark(route):
        route.plank_needs = right
        return route

    return mark


def check_access(request: Request) -> None:
    """Runs before every route, because create_app makes it a dependency of the whole application."""
    needed = getattr(request.scope.get("endpoint"), "plank_needs", None)
    if needed is None:
        raise Refused(403, "closed_route", "This page is not open to anyone yet. Tell an admin.")
    _refuse_early_visitors(request)
    _refuse_other_sites(request)
    request.state.caller = None if needed == PUBLIC else _allow(request, needed)


def _allow(request: Request, needed: Right) -> Caller:
    db, header = request.app.state.db, request.headers.get("authorization")
    if TOKEN_HEADER in request.headers:
        header = f"Bearer {request.headers[TOKEN_HEADER]}"
    if header is not None:
        scheme, _, token = header.partition(" ")
        caller = _caller_from_bearer(db, token.strip()) if scheme.lower() == "bearer" else None
        problem = (
            "Your token was not accepted. It was cancelled, or copied wrongly. Make a new one on the Tokens"
            " page and sign in again."
        )
    else:
        cookie = request.cookies.get(COOKIE)
        caller = caller_from_session(db, cookie) if cookie else None
        problem = "You are not signed in, or were signed out after a while. Sign in and try again."
    if caller is None:
        raise Refused(401, "not_signed_in", problem)
    if needed not in caller.rights:
        raise Refused(
            403, "wrong_role", f"{caller.name}, this sign-in may not do that. Ask an admin if you need it."
        )
    if caller.is_ai:
        _refuse_closed_projects(request)
    return caller


def _refuse_closed_projects(request: Request) -> None:
    """With redaction on, AI tools get only addresses that redact (decision 67). With it off, only the
    projects that an admin opened (`ai_projects`).

    Here and not in a route, so that it holds for every address, also for later ones.
    """
    if request.app.state.settings.redaction:
        path = request.url.path
        if not (path == "/api/mcp" or path == "/api/me" or path.startswith("/api/gateway/")):
            raise Refused(
                403, "redacted_only", "With redaction on, AI tools may use only /api/mcp and the gateway."
            )
        return
    project = request.path_params.get("project")
    if project is not None and project not in request.app.state.settings.ai_projects:
        raise Refused(403, "not_open_to_ai", closed_to_ai(project))


def _caller_from_bearer(db: Database, token: str) -> Caller | None:
    """A person's token or a host's. They look different and are kept in different tables."""
    if token.startswith(HOST_START):
        return caller_from_host_token(db, token)
    return caller_from_token(db, token)


def _refuse_early_visitors(request: Request) -> None:
    """Someone started the public connection before Plank's public address was set: stay closed."""
    settings = request.app.state.settings
    if is_encrypted(request) and not settings.public_url.startswith("https://"):
        raise Refused(403, "not_open", "This server is not open to the internet yet.")


def _refuse_other_sites(request: Request) -> None:
    """Stop another web page from sending our forms with someone's cookie.

    Browsers say which site a form came from. Programs send a token instead, which browsers never add alone.
    """
    if (
        request.method in ("GET", "HEAD")
        or "authorization" in request.headers
        or TOKEN_HEADER in request.headers
    ):
        return
    if request.headers.get("origin") != f"{request.url.scheme}://{request.headers.get('host')}":
        raise Refused(403, "other_site", "This was not sent from Plank's own page. Open Plank and try again.")


def who(request: Request) -> Caller:
    """The person asking, for routes that need a right."""
    return request.state.caller


# uvicorn fills in the two below from X-Forwarded-Proto and X-Forwarded-For, but only when the request comes
# from this computer itself, where the proxy runs (`run` in __main__.py). Nobody else can set them.


def is_encrypted(request: Request) -> bool:
    return request.url.scheme == "https"


def network_of(request: Request) -> str:
    """Where a request comes from: an IPv4 address, or the IPv6 /64 that one home or phone gets."""
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "unknown"
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address if address.version == 4 else ipaddress.ip_network((address.packed, 64), strict=False))
