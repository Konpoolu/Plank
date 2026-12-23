"""The server's clock. Tests replace `now` to move time forward."""

from datetime import UTC, datetime, timedelta


def now() -> datetime:
    return datetime.now(UTC)


def stamp(*, hours: float = 0) -> str:
    """Now, or so many hours from now, as text. These texts sort in time order, so SQLite can compare them."""
    return (now() + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
