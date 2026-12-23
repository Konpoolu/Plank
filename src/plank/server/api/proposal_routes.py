"""Proposing an edit from a program (docs/edits.md). People also use the portal's form, and Claude Code the
MCP tool `propose_edit`. Approving and accepting need a person signed in with a password, so they are only in
the portal.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from plank.server.api.access import needs, who
from plank.server.api.accounts import Caller, Right
from plank.server.api.bodies import CarefulRoute
from plank.server.files import proposals
from plank.shared.edits import NewProposal
from plank.shared.schema import ProjectId, Schema

router = APIRouter(route_class=CarefulRoute)
Who = Annotated[Caller, Depends(who)]


class ProposalMade(Schema):
    proposal: int
    page: str  # where a designer approves it


@router.post("/api/projects/{project}/proposals", status_code=201)
@needs(Right.SUGGEST)
def propose(request: Request, caller: Who, project: ProjectId, new: NewProposal) -> ProposalMade:
    state = request.app.state
    number = proposals.propose(state.db, state.cache, state.convention, project, new, caller)
    return ProposalMade(proposal=number, page=f"/designs/{project}/proposals/{number}")
