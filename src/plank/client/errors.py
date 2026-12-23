"""Problems that are explained to the designer."""


class Problem(Exception):
    """Something went wrong in a way we understand. The message says what happened and what to do next."""

    def __init__(self, message: str, files: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.files = files or []  # shown under the message


class ServerRefused(Problem):
    """The server said no. `code` tells programs why, such as "stale_base"."""

    def __init__(self, code: str, message: str, files: list[str] | None = None):
        super().__init__(message, files)
        self.code = code


class Stopped(Exception):
    """The designer pressed Stop."""
