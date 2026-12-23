"""JSON from outside, checked before anything makes an object of each value.

A few MB of `{},{},{}` or of unknown names would need many GB of memory once pydantic describes each mistake.
It stops by itself at the first mistake in a list (`Many` in shared/schema.py). The limits here are for
the rest.
"""

import json
import re

from fastapi import Request
from fastapi.routing import APIRoute

MOST_NAMES = 1000  # in one object. Each unknown name is a mistake of its own. Real objects have far fewer
MOST_VALUES = 1_000_000  # in the body of a request. The longest list of files in 20 MB has half as many
_HALF_CHARACTER = re.compile(rb"\\u[dD][89a-fA-F]")  # most of them follow each other in pairs, as they should


class NotOrdinary(ValueError):
    """The text is JSON that nobody would send by accident."""


def read_json(text: bytes, most_values: int = MOST_VALUES):
    """Raises NotOrdinary, or another ValueError if it is not JSON at all."""
    if text.count(b",") > most_values:  # commas inside names count too, which does no harm
        raise NotOrdinary(f"It has more than {most_values:,} values.")
    found = json.loads(text, object_pairs_hook=_ordinary_object)
    if _HALF_CHARACTER.search(text):
        try:
            json.dumps(found, ensure_ascii=False).encode()
        except UnicodeEncodeError:  # neither a reply nor the database can hold it
            raise NotOrdinary("It has half of a character that needs two, such as an emoji.") from None
    return found


def _ordinary_object(pairs: list[tuple]) -> dict:
    if len(pairs) > MOST_NAMES:
        raise NotOrdinary(f"It has an object with more than {MOST_NAMES:,} names.")
    return dict(pairs)


class _CarefulRequest(Request):
    async def json(self):
        try:
            return read_json(await self.body())
        except NotOrdinary as problem:
            raise json.JSONDecodeError(str(problem), "", 0) from None  # FastAPI answers this one properly


class CarefulRoute(APIRoute):
    """For every router whose requests have a JSON body: `APIRouter(route_class=CarefulRoute)`."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handle_carefully(request: Request):
            return await handle(_CarefulRequest(request.scope, request.receive))

        return handle_carefully
