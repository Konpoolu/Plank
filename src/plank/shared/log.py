"""Logging for every component: one file per run, plus the console.

Never log prompts, CAD values, tokens or the redaction map.
"""

import logging
import os
import sys
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def start_logging(
    component: str, folder: Path, *, level: int = logging.INFO, keep: int = 30, console: bool = True
) -> Path:
    """Start logging for this program and return the log file, so that errors can say where it is.

    Call once, first thing. Crashes are logged too. Only the newest `keep` runs stay on disk.
    Programs that talk to designers pass console=False and show their own messages instead.
    """
    folder.mkdir(parents=True, exist_ok=True)
    _delete_old_runs(folder, component, keep - 1)
    path = folder / f"{component}-{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.log"

    # A server can run for weeks, so a long run is split into parts of 10 MB
    file = RotatingFileHandler(path, maxBytes=10_000_000, backupCount=5, encoding="utf-8")
    root = logging.getLogger()
    root.setLevel(level)
    for handler in (file, logging.StreamHandler()) if console else (file,):
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)

    log = logging.getLogger(f"plank.{component}")

    def crashed(kind, error, trace):
        if issubclass(kind, KeyboardInterrupt):
            log.info("stopped by the user")
        else:
            log.critical("crashed", exc_info=(kind, error, trace))

    sys.excepthook = crashed
    threading.excepthook = lambda args: crashed(args.exc_type, args.exc_value, args.exc_traceback)
    log.info("started, writing to %s", path)
    return path


def _delete_old_runs(folder: Path, component: str, keep: int) -> None:
    def age(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0  # another program that started at the same moment has just deleted it

    runs = sorted(folder.glob(f"{component}-[0-9]*.log"), key=age, reverse=True)
    for run in runs[keep:]:
        for part in [run, *folder.glob(f"{run.name}.*")]:
            try:
                part.unlink()
            except OSError:
                pass  # still open in another program; the next run deletes it
