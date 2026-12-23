"""Account requests made by programs. People use the pages in portal/pages.py."""

from typing import Annotated

from fastapi import APIRouter, Depends

from plank.server.api.access import needs, who
from plank.server.api.accounts import Caller, Right
from plank.server.api.bodies import CarefulRoute
from plank.shared.api import Me

router = APIRouter(route_class=CarefulRoute)


@router.get("/api/me")
@needs(Right.READ)
def me(caller: Annotated[Caller, Depends(who)]) -> Me:
    return Me(name=caller.name, rights=sorted(caller.rights))
