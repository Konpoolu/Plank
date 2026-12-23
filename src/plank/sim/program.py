"""Runs the team's program beside the simulation: one JSON line each way every 20 ms (decision 78).

The program is code from the team, so it runs in a process of its own with a time limit, and only what it
writes in the agreed form is used.
"""

import csv
import json
import math
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from plank.sim.runner import Simulation, Unstable

LONGEST_LINE = 10_000  # characters a program may write in one answer


class ProgramFailed(Exception):
    """The program hung, ended, or wrote something that is not an answer. The message says which."""


@dataclass
class Run:
    rows: list[dict] = field(default_factory=list)  # one for every tick
    problem: str | None = None  # why it stopped early
    unknown: set[str] = field(default_factory=set)  # names the program gave duties for that drive no joint
    errors: str = ""  # what the program wrote to its error output, at most the end of it


def run(simulation: Simulation, command: list[str], seconds: float, time_limit: float, folder: Path) -> Run:
    """Simulate `seconds` of time with the program in charge, and give up after `time_limit` real seconds."""
    folder.mkdir(parents=True, exist_ok=True)
    errors_file = folder / "program-errors.txt"
    result = Run()
    with errors_file.open("wb") as errors:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
            errors="replace",  # other bytes are no answer, and must not end the thread that reads them
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=_read_lines, args=(process, lines), daemon=True).start()
    end = time.monotonic() + time_limit
    try:
        result.rows.append(_row(simulation, {}))
        while simulation.time < seconds - 1e-9:
            process.stdin.write(json.dumps(_message(simulation)) + "\n")
            process.stdin.flush()
            duties = _answer(lines, end)
            result.unknown |= duties.keys() - simulation.motors().keys()
            simulation.tick(duties)
            result.rows.append(_row(simulation, duties))
    except (ProgramFailed, Unstable) as error:
        result.problem = str(error)
    except OSError:  # its input closed: it ended
        result.problem = "The program ended before the simulation did."
    finally:
        process.kill()
        process.wait()
        result.errors = errors_file.read_text(encoding="utf-8", errors="replace")[-4000:]
    return result


def _read_lines(process: subprocess.Popen, lines: queue.Queue) -> None:
    for line in process.stdout:
        lines.put(line)
    lines.put(None)


def _message(simulation: Simulation) -> dict:
    motors = {
        name: {"position_rot": r.position_rot, "velocity_rpm": r.velocity_rpm}
        for name, r in simulation.motors().items()
    }
    return {"t": round(simulation.time, 6), "motors": motors, "joints": simulation.joints()}


def _answer(lines: queue.Queue, end: float) -> dict[str, float]:
    try:
        line = lines.get(timeout=max(0.0, end - time.monotonic()))
    except queue.Empty:
        raise ProgramFailed("The program did not answer within the time limit.") from None
    if line is None:
        raise ProgramFailed("The program ended before the simulation did.")
    if len(line) > LONGEST_LINE:
        raise ProgramFailed("The program wrote a line that is too long to be an answer.")
    try:
        answer = json.loads(line)
        duties = answer["motors"]
        if not isinstance(duties, dict) or not all(
            isinstance(name, str) and isinstance(duty, int | float) and math.isfinite(duty)
            for name, duty in duties.items()
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise ProgramFailed(
            'The program wrote something that is not an answer such as {"motors": {"ARM": 0.5}}.'
        ) from None
    return {name: float(duty) for name, duty in duties.items()}


def _row(simulation: Simulation, duties: dict[str, float]) -> dict:
    row = {"t": round(simulation.time, 6)}
    row |= {f"{name}": value for name, value in simulation.joints().items()}
    row |= {f"duty {name}": duties.get(name, 0.0) for name in simulation.motors()}
    return row


def write_csv(run: Run, file: Path) -> None:
    if not run.rows:
        return
    with file.open("w", newline="", encoding="utf-8") as opened:
        writer = csv.DictWriter(opened, fieldnames=list(run.rows[-1]))
        writer.writeheader()
        writer.writerows(run.rows)
