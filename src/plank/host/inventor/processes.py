"""Which Inventors are running on this PC, and ending one of them."""

import json
import os
import re
import subprocess
import time

from plank.host.inventor.reader import InventorError
from plank.shared.schema import Schema

TIME_TO_END = 15  # seconds

_LIST = (
    "$ErrorActionPreference='Stop'; ConvertTo-Json -Compress @(Get-CimInstance Win32_Process -Filter"
    " \"Name='Inventor.exe'\" | ForEach-Object { @{ id = [int]$_.ProcessId;"
    " started = [string]$_.CreationDate.ToUniversalTime().Ticks;"
    " command = [string]$_.CommandLine } })"
)


class InventorProcess(Schema):
    """Windows gives an ended program's number to a new one, so the starting time belongs to its identity."""

    id: int
    started: str
    by_program: bool  # not opened by a person


def running_inventors() -> list[InventorProcess]:
    """Raises when Windows does not answer. Taking that for "none" would make the clean-up forget ours."""
    if os.name != "nt":
        return []
    answer = _run("powershell", "-NoProfile", "-NonInteractive", "-Command", _LIST)
    try:
        if answer.returncode != 0:
            raise ValueError(answer.stderr.strip()[:300] or f"code {answer.returncode}")
        return [
            InventorProcess(
                id=item["id"], started=item["started"], by_program=started_by_program(item["command"])
            )
            for item in json.loads(answer.stdout)  # "[]" when there are none, never empty
        ]
    except (ValueError, KeyError, TypeError) as error:
        raise InventorError(f"Windows did not say which Inventors are running: {error}") from error


def started_by_program(command: str) -> bool:
    """Windows adds these switches when a program asks for an Inventor. A person may open a folder named like
    them, so only a whole word that is not part of a quoted path counts."""
    words = re.findall(r'"[^"]*"|\S+', command)[1:]
    return any(word.casefold() in ("/automation", "-embedding") for word in words)


def now() -> int:
    """In the unit of `started`: ten-millionths of a second since the year 1."""
    return time.time_ns() // 100 + 621_355_968_000_000_000


def end(inventor: InventorProcess) -> bool:
    """End exactly this Inventor and the helpers it started. False if it was no longer running.

    Raises if it still runs afterwards, so that the clean-up keeps its notes and tries again later.
    """
    if inventor not in running_inventors():
        return False
    answer = _run("taskkill", "/F", "/T", "/PID", str(inventor.id))
    last = time.monotonic() + TIME_TO_END
    while inventor in running_inventors():
        if time.monotonic() > last:
            why = answer.stderr.strip()
            raise InventorError(f"Inventor (process {inventor.id}) could not be ended: {why}")
        time.sleep(0.5)
    return True


def _run(*command: str) -> subprocess.CompletedProcess:
    hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        command, capture_output=True, text=True, errors="replace", timeout=60, creationflags=hidden
    )
