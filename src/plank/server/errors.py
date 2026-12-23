"""Saying no to a request in words a designer can act on."""


class Refused(Exception):
    """The server will not do what was asked. `message` says what happened and what to do next.

    It is shown to people, so it must never hold a password, token or one-time link.
    """

    def __init__(self, status: int, code: str, message: str, files: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code  # for programs, such as "wrong_role"
        self.message = message
        self.files = files or []  # the files it is about, when there are any


def closed_to_ai(project: str) -> str:
    return f"{project} is not open to AI tools. An admin can add it to ai_projects in the server's settings."


def disk_full() -> Refused:
    return Refused(
        507, "disk_full", "The server's disk is full. Nothing was released. Tell an admin and try later."
    )
