"""The portal's pages for proposed edits (docs/edits.md): a design's proposals, a form to make one, and one
proposal with its buttons.

Only for people who signed in with a password. Proposing needs the right `suggest`; approving, rejecting
and accepting need `review` (designers, decision 71). The values in a proposal are CAD values, so these pages,
like the other pages of a design, are never open to an AI tool's token.
"""

from fastapi import APIRouter, Request
from pydantic import ValidationError

from plank.server.api.access import needs
from plank.server.api.accounts import Right
from plank.server.errors import Refused
from plank.server.files import proposals
from plank.server.jobs import status
from plank.server.portal.pages import Id, Text, Who, go, only_people, show
from plank.shared.edits import EDITABLE_PROPERTIES, NewProposal, OperationKind
from plank.shared.schema import ProjectId

router = APIRouter()


@router.get("/designs/{project}/proposals")
@needs(Right.READ)
def proposals_page(request: Request, caller: Who, project: ProjectId):
    only_people(caller)
    return _show_list(request, caller, project)


def _show_list(request: Request, caller, project: str, status_code: int = 200, **values):
    state = request.app.state
    design = status.cache_status(state.db, state.cache, project)  # refuses a project that does not exist
    return show(
        request,
        "proposals.html",
        status_code,
        project=project,
        design=design,
        proposals=proposals.list_for(state.db, project),
        may_propose=Right.SUGGEST in caller.rights,
        properties=EDITABLE_PROPERTIES,
        files=proposals.editable_files(state.db, project, state.convention),
        **values,
    )


@router.post("/designs/{project}/proposals")
@needs(Right.SUGGEST)
def propose(
    request: Request,
    caller: Who,
    project: ProjectId,
    kind: Text,
    file: Text,
    name: Text,
    value: Text = "",
    unit: Text = "",
    reason: Text = "",
):
    """One operation from the form. Programs and Claude Code can send up to ten at once."""
    only_people(caller)
    state = request.app.state
    typed = {"kind": kind, "file": file, "name": name, "value": value, "unit": unit, "reason": reason}
    current = status.cache_status(state.db, state.cache, project).current
    try:
        if current is None:
            raise Refused(
                409, "not_read", f"No version of {project} has been read yet, so nothing can be checked."
            )
        operation = {"op": kind, "file": file.strip(), "name": name.strip(), "value": value.strip()}
        if kind == OperationKind.SET_PARAMETER:
            operation["unit"] = unit.strip()
        new = NewProposal.model_validate(
            {"base_version": current, "reason": reason.strip(), "operations": [operation]}
        )
        number = proposals.propose(state.db, state.cache, state.convention, project, new, caller)
    except ValidationError as error:
        problem = " ".join(_explain(e) for e in error.errors())
        return _show_list(request, caller, project, 422, problem=problem, typed=typed)
    except Refused as error:
        return _show_list(request, caller, project, error.status, problem=error.message, typed=typed)
    return go(f"/designs/{project}/proposals/{number}")


# The form's names for its boxes, for messages
LABELS = {
    "file": "File",
    "name": "Parameter or property",
    "value": "New value",
    "unit": "Unit",
    "reason": "Why",
}


def _explain(error) -> str:
    """One of pydantic's problems in the words of the form."""
    field = str(error["loc"][-1]) if error["loc"] else ""
    if field == "name" and error["type"] == "literal_error":
        return f"A property must be one of: {', '.join(EDITABLE_PROPERTIES)}."
    return f"{LABELS.get(field, 'The edit')}: {error['msg']}."


@router.get("/designs/{project}/proposals/{number}")
@needs(Right.READ)
def proposal_page(request: Request, caller: Who, project: ProjectId, number: Id):
    only_people(caller)
    return _show_one(request, caller, project, number)


def _show_one(request: Request, caller, project: str, number: int, status_code: int = 200, **values):
    found = proposals.find(request.app.state.db, project, number)
    return show(
        request,
        "proposal.html",
        status_code,
        proposal=found,
        may_review=Right.REVIEW in caller.rights,
        read_back={item.operation: item.value for item in found.read_back},
        **values,
    )


@router.post("/designs/{project}/proposals/{number}/approve")
@needs(Right.REVIEW)
def approve(request: Request, caller: Who, project: ProjectId, number: Id):
    only_people(caller)
    return _decide(
        request, caller, project, number, lambda s: proposals.approve(s.db, project, number, caller)
    )


@router.post("/designs/{project}/proposals/{number}/reject")
@needs(Right.REVIEW)
def reject(request: Request, caller: Who, project: ProjectId, number: Id):
    only_people(caller)
    return _decide(
        request, caller, project, number, lambda s: proposals.reject(s.db, s.store, project, number, caller)
    )


@router.post("/designs/{project}/proposals/{number}/accept")
@needs(Right.REVIEW)
def accept(request: Request, caller: Who, project: ProjectId, number: Id):
    only_people(caller)
    return _decide(
        request, caller, project, number, lambda s: proposals.accept(s.db, s.store, project, number, caller)
    )


def _decide(request: Request, caller, project: str, number: int, action):
    try:
        action(request.app.state)
    except Refused as error:
        return _show_one(
            request, caller, project, number, error.status, problem=error.message, files=error.files
        )
    return go(f"/designs/{project}/proposals/{number}")
