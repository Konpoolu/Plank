"""The portal's pages. Each calls the same functions as the API and then shows a template."""

from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi import Path as InAddress
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from plank.server.api import accounts
from plank.server.api.access import COOKIE, PUBLIC, is_encrypted, needs, network_of, who
from plank.server.api.accounts import Caller, Right, Role, TokenKind
from plank.server.clock import now
from plank.server.context.agent import LONGEST_QUESTION
from plank.server.context.questions import AWAY
from plank.server.errors import Refused
from plank.server.files import backup, locks, versions
from plank.server.jobs import status
from plank.server.settings import ServerSettings

HERE = Path(__file__).parent
router = APIRouter()
_templates = Jinja2Templates(HERE / "templates")  # escapes everything it shows

Who = Annotated[Caller, Depends(who)]
Text = Annotated[str, Form()]
Id = Annotated[int, InAddress(ge=1, le=2**63 - 1)]  # what SQLite can hold
Roles = Annotated[set[Role], Form()]


def show(request: Request, template: str, status: int = 200, **values) -> HTMLResponse:
    values["caller"] = getattr(request.state, "caller", None)
    return _templates.TemplateResponse(request, template, values, status_code=status)


def show_error(request: Request, error: Refused) -> HTMLResponse:
    return show(request, "error.html", error.status, message=error.message)


def go(address: str) -> RedirectResponse:
    return RedirectResponse(address, status_code=303)  # reloading the next page never repeats the form


@router.get("/static/plank.css")
@needs(PUBLIC)
def css():
    return FileResponse(HERE / "static" / "plank.css", media_type="text/css")


@router.get("/")
@needs(Right.OWN_TOKENS)
def home(request: Request):
    state, last = request.app.state, None
    if Right.ADMIN in who(request).rights:
        last = backup.last_backup(state.settings)
    old = last is None or now() - last > timedelta(hours=36)
    designs = status.all_designs(state.db, state.cache)
    with state.db.read() as con:
        hosts = status.all_hosts(con)
    return show(
        request,
        "home.html",
        last_backup=last,
        backup_is_old=old,
        designs=designs,
        hosts=hosts,
        model_ready=state.models.is_ready,
        ai_projects=state.settings.ai_projects,
        redaction=state.settings.redaction,
    )


# --- Plank's own agent ---------------------------------------------------------------------------------


def only_people(caller: Caller) -> None:
    """An AI tool gets only the projects that an admin opened to it, and this page shows all of them."""
    if Right.OWN_TOKENS not in caller.rights:
        raise Refused(403, "people_only", "This page is for people who signed in with a password.")


def _show_ask(request: Request, caller: Caller, status_code: int = 200, **values) -> HTMLResponse:
    state = request.app.state
    current = {d.project: d.current for d in status.all_designs(state.db, state.cache) if d.current}
    asked = []
    for question in state.questions.of(caller.id):
        newest = current.get(question.project)
        is_old = question.answer and newest and newest != question.answer.version
        asked.append((question, newest if is_old else None))
    waiting = any(question.is_open for question, _ in asked)
    shown = {"chosen": asked[0][0].project if asked else "", "typed": ""} | values
    return show(
        request, "ask.html", status_code, questions=asked, projects=list(current), waiting=waiting,
        ready=state.models.is_ready or waiting, away=AWAY, longest=LONGEST_QUESTION, **shown,
    )  # fmt: skip


@router.get("/ask")
@needs(Right.READ)
def ask_page(request: Request, caller: Who):
    only_people(caller)
    return _show_ask(request, caller)


@router.post("/ask")
@needs(Right.READ)
def ask(request: Request, caller: Who, project: Text, question: Text):
    only_people(caller)
    try:
        request.app.state.questions.ask(caller.id, project, question)
    except Refused as error:
        return _show_ask(request, caller, error.status, problem=error.message, chosen=project, typed=question)
    return go("/ask")


# --- Signing in ---------------------------------------------------------------------------------------


def _over_https_only(request: Request) -> HTMLResponse | None:
    """With secure_cookies on, send people to the HTTPS address before they type a password.

    On the plain home address the browser would drop the cookie, so signing in would fail without a word.
    """
    settings = request.app.state.settings
    if not settings.secure_cookies or is_encrypted(request):
        return None
    return show(request, "use_https.html", address=settings.public_url + request.url.path)


@router.get("/sign-in")
@needs(PUBLIC)
def sign_in_page(request: Request):
    return _over_https_only(request) or show(request, "sign_in.html")


@router.post("/sign-in")
@needs(PUBLIC)
def sign_in(request: Request, name: Text, password: Text):
    if elsewhere := _over_https_only(request):
        return elsewhere
    state = request.app.state
    try:
        session = accounts.sign_in(
            state.db, state.slow_down, name, password, state.settings.session_hours, network_of(request)
        )
    except Refused as error:
        return show(request, "sign_in.html", error.status, problem=error.message)
    reply = go("/")
    reply.set_cookie(
        COOKIE,
        session,
        max_age=state.settings.session_hours * 3600,
        httponly=True,  # scripts cannot read it
        samesite="strict",
        secure=state.settings.secure_cookies,
    )
    return reply


@router.post("/sign-out")
@needs(Right.OWN_TOKENS)
def sign_out(request: Request):
    with request.app.state.db.write() as con:
        accounts.sign_out(con, request.cookies.get(COOKIE, ""))
    reply = go("/sign-in")
    reply.delete_cookie(COOKIE)
    return reply


@router.get("/set-password/{link}")
@needs(PUBLIC)
def set_password_page(request: Request, link: str):
    if elsewhere := _over_https_only(request):
        return elsewhere
    with request.app.state.db.read() as con:
        _, name = accounts.check_link(con, link)
    return show(request, "set_password.html", name=name, shortest=accounts.PASSWORD_LENGTH[0])


@router.post("/set-password/{link}")
@needs(PUBLIC)
def set_password(request: Request, link: str, password: Text, again: Text):
    if elsewhere := _over_https_only(request):
        return elsewhere
    db = request.app.state.db
    with db.read() as con:
        _, name = accounts.check_link(con, link)
    try:
        if password != again:
            raise Refused(400, "bad_password", "The two passwords are different. Type them again.")
        accounts.choose_password(db, link, password)
    except Refused as error:
        if error.code != "bad_password":
            raise
        values = {"name": name, "shortest": accounts.PASSWORD_LENGTH[0], "problem": error.message}
        return show(request, "set_password.html", error.status, **values)
    tokens = "Your tokens still work: if you lost one, cancel it on the Tokens page."
    return show(request, "sign_in.html", done=f"Password saved. Sign in as {name}. {tokens}")


# --- Personal tokens ----------------------------------------------------------------------------------


@router.get("/tokens")
@needs(Right.OWN_TOKENS)
def tokens_page(request: Request, caller: Who):
    with request.app.state.db.read() as con:
        return show(request, "tokens.html", tokens=accounts.list_tokens(con, caller))


@router.post("/tokens")
@needs(Right.OWN_TOKENS)
def create_token(request: Request, caller: Who, name: Text, kind: Annotated[TokenKind, Form()]):
    with request.app.state.db.write() as con:
        token = accounts.create_token(con, caller, name, kind)
        tokens = accounts.list_tokens(con, caller)
    return show(request, "tokens.html", tokens=tokens, new_token=token)  # the only time it is shown


@router.post("/tokens/{token}/cancel")
@needs(Right.OWN_TOKENS)
def cancel_token(request: Request, caller: Who, token: Id):
    with request.app.state.db.write() as con:
        accounts.cancel_token(con, caller, token)
    return go("/tokens")


# --- Accounts, for admins -----------------------------------------------------------------------------


def link_address(settings: ServerSettings, link: str) -> str:
    return f"{settings.public_url}/set-password/{link}"


def _show_accounts(request: Request, **values) -> HTMLResponse:
    with request.app.state.db.read() as con:
        return show(request, "accounts.html", people=accounts.list_people(con), roles=list(Role), **values)


@router.get("/accounts")
@needs(Right.ADMIN)
def accounts_page(request: Request):
    return _show_accounts(request)


@router.post("/accounts")
@needs(Right.ADMIN)
def create_account(request: Request, caller: Who, name: Text, role: Roles = frozenset()):
    state = request.app.state
    with state.db.write() as con:
        person = accounts.create_person(con, name, set(role), caller.name)
        link = accounts.make_link(con, person, state.settings.link_hours, caller.name)
    return _show_accounts(request, link=link_address(state.settings, link), link_for=name)


@router.post("/accounts/{person}/link")
@needs(Right.ADMIN)
def new_link(request: Request, caller: Who, person: Id):
    state = request.app.state
    with state.db.write() as con:
        link = accounts.make_link(con, person, state.settings.link_hours, caller.name)
        _, name = accounts.check_link(con, link)
    return _show_accounts(request, link=link_address(state.settings, link), link_for=name)


@router.post("/accounts/{person}/roles")
@needs(Right.ADMIN)
def set_roles(request: Request, caller: Who, person: Id, role: Roles = frozenset()):
    with request.app.state.db.write() as con:
        accounts.set_roles(con, person, set(role), caller.name)
    return go("/accounts")


@router.post("/accounts/{person}/disable")
@needs(Right.ADMIN)
def disable(request: Request, caller: Who, person: Id):
    with request.app.state.db.write() as con:
        accounts.disable(con, person, caller.name)
    return go("/accounts")


@router.post("/accounts/{person}/enable")
@needs(Right.ADMIN)
def enable(request: Request, caller: Who, person: Id):
    with request.app.state.db.write() as con:
        accounts.enable(con, person, caller.name)
    return go("/accounts")


# --- Checked-out files, for admins --------------------------------------------------------------------


@router.get("/locks")
@needs(Right.ADMIN)
def locks_page(request: Request):
    with request.app.state.db.read() as con:
        projects = [(p.id, locks.list_locks(con, p.id)) for p in versions.list_projects(con)]
    return show(request, "locks.html", projects=[(name, held) for name, held in projects if held])


@router.post("/locks/release")
@needs(Right.ADMIN)
def release_lock(request: Request, caller: Who, project: Text, path: Text):
    with request.app.state.db.write() as con:
        locks.release_for(con, project, path, caller)
    return go("/locks")
