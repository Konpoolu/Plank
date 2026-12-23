"""Why work on a job can end. Every message is written for people."""

import traceback

from pydantic import ValidationError


class JobFailed(Exception):
    """This design cannot be read as things are. The server is told, and shows the message."""


class LeaseLost(Exception):
    """The server gave the job to someone else, so nothing about it may be sent any more."""


class Unreachable(Exception):
    """No answer from the server. Trying again later can help."""


class Refused(Exception):
    """The server answered, and said no."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class ResultRefused(Refused):
    """The server checked the extraction and cannot use it. It has already ended this attempt itself."""


class UnknownReply(Refused):
    """The server sent something this worker cannot read: they are different versions of Plank."""


class TokenRefused(Refused):
    """The server does not accept this PC's token."""


def describe(error: BaseException) -> str:
    """For the log: where an unexpected problem happened, without values that came from the CAD."""
    places = "".join(traceback.format_tb(error.__traceback__))
    if isinstance(error, ValidationError):
        return f"{places}{error.errors(include_input=False, include_url=False, include_context=False)[:5]}"
    return f"{places}{type(error).__name__}: {error}"
