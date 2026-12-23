"""Puts the server together."""

import logging
import sqlite3
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from plank.server import cache
from plank.server.api import (
    account_routes,
    cache_routes,
    file_routes,
    gateway_routes,
    host_routes,
    mcp_routes,
    model_routes,
    proposal_routes,
)
from plank.server.api.access import check_access
from plank.server.api.accounts import SlowDown, caller_from_token
from plank.server.api.guard import Guard
from plank.server.context import ContextTools
from plank.server.context.questions import Questions
from plank.server.database import Database
from plank.server.documents import DocumentFolder
from plank.server.errors import Refused, disk_full
from plank.server.files.store import FileStore
from plank.server.jobs import results
from plank.server.llm import ModelDesk
from plank.server.portal import design_pages, pages, proposal_pages
from plank.server.redaction.book import Book
from plank.server.redaction.documents import DocumentChecks
from plank.server.redaction.gateway import Upstream
from plank.server.settings import ServerSettings
from plank.shared.api import ErrorReply
from plank.shared.convention import load_convention
from plank.shared.gears import load_gear_words

log = logging.getLogger("plank.server.api")

ROUTERS = [
    account_routes.router,
    file_routes.router,
    host_routes.router,
    cache_routes.router,
    mcp_routes.router,
    gateway_routes.router,
    model_routes.router,
    pages.router,
    design_pages.router,
    proposal_pages.router,
    proposal_routes.router,
]


def create_app(settings: ServerSettings, log_file: Path | None = None) -> FastAPI:
    db = Database(settings.database_file)
    db.prepare()
    # No /docs pages: they would be open to everyone and need the internet
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(check_access)])
    app.state.settings = settings
    app.state.db = db
    keep_free = settings.keep_free_mb * 1_000_000
    app.state.store = FileStore(settings.file_folder, keep_free)
    app.state.results = results.ResultFolder(settings.data_folder / "results")
    app.state.cache = cache.CacheFolder(settings.cache_folder, keep_free)
    app.state.convention = load_convention(settings.convention_file)
    app.state.documents = DocumentFolder(
        settings.data_folder / "documents", app.state.store, app.state.convention.files, keep_free
    )
    app.state.models = ModelDesk()
    app.state.questions = Questions(ContextTools(db, app.state.cache, app.state.documents), app.state.models)
    app.state.gear_words = load_gear_words(settings.gear_words_file)
    app.state.slow_down = SlowDown()
    app.state.redaction_book = Book(
        db,
        app.state.cache,
        app.state.documents,
        app.state.convention,
        settings.data_folder / "redaction.key",
        DocumentChecks(settings.data_folder / "redaction", app.state.documents, app.state.models),
        settings.readable_numbers,
    )
    app.state.anthropic = Upstream()
    app.state.knows_token = lambda token: caller_from_token(db, token) is not None  # for the guard
    app.state.log_name = log_file.name if log_file else "the newest one"
    for router in ROUTERS:
        app.include_router(router)
    app.add_exception_handler(Refused, _refused)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _bad_request)
    app.add_exception_handler(sqlite3.OperationalError, _database_error)
    app.add_exception_handler(ClientDisconnect, _connection_lost)
    app.add_middleware(Guard, crashed=_crashed)
    return app


def _refused(request: Request, error: Refused):
    if request.url.path.startswith("/api/"):
        reply = ErrorReply(code=error.code, message=error.message, files=error.files)
        return JSONResponse(reply.model_dump(), status_code=error.status)
    if error.code == "not_signed_in":
        return RedirectResponse("/sign-in", status_code=303)
    return pages.show_error(request, error)


def _http_error(request: Request, error: HTTPException):
    message = "The server could not answer this request. Try again."
    if error.status_code in (404, 405):
        message = (
            "There is nothing at this address. If the file manager asked for it, the file manager and the"
            " server may be different versions of Plank: update both."
        )
    return _refused(request, Refused(error.status_code, "http_error", message))


def _bad_request(request: Request, error: RequestValidationError):
    # FastAPI's own reply repeats what was sent, and that could be a password. Say only where and what.
    places = [f"{'.'.join(str(p) for p in e['loc'][1:]) or 'body'}: {e['msg']}" for e in error.errors()[:5]]
    message = "The server did not understand this request. " + "; ".join(places)
    return _refused(request, Refused(422, "bad_request", message))


def _database_error(request: Request, error: sqlite3.OperationalError):
    if "full" in str(error):
        log.error("the disk is full")
        return _refused(request, disk_full())
    return _crashed(request, error)


def _connection_lost(request: Request, error: ClientDisconnect):
    log.info("the other computer went away during an upload; nothing was kept")
    return Response(status_code=499)  # nobody is left to read it


def _crashed(request: Request, error: Exception):
    log.error("unexpected problem", exc_info=error)
    message = (
        "The server had an unexpected problem and stopped this request. Try once more. If it happens again,"
        f" give an admin the name of this server log: {request.app.state.log_name}"
    )
    return _refused(request, Refused(500, "server_problem", message))
