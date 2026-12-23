"""Reads one document in a process of its own: python -m plank.server.documents.child KIND FILE

A document can be damaged, or made to take all memory or time. Then only this process ends, not the server.
It prints JSON: the lines and notes, or the problem.
"""

import json
import sys
from pathlib import Path

from plank.server.documents.readers import CannotRead, read

CPU_SECONDS = 20
MEMORY = 1_000_000_000  # bytes


def _limit_this_process() -> None:
    try:
        import resource
    except ImportError:
        return  # Windows, used only for development, has only the time limit in folder.py
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # it has nothing to write


def main() -> None:
    kind, file = sys.argv[1:]
    _limit_this_process()
    try:
        lines, notes = read(kind, Path(file))
        answer = {"lines": lines, "notes": notes}
    except CannotRead as error:
        answer = {"problem": str(error)}
    except MemoryError:
        answer = {"problem": "reading it takes too much memory"}
    except ImportError:
        sys.exit("a library is missing")  # not the document's fault, so folder.py does not remember it
    except Exception as error:  # the libraries raise almost anything for a damaged file
        # Only the kind of error is kept, for the log: its text can repeat the document
        problem = "it is damaged, or not the type of file that its name says"
        answer = {"problem": problem, "error": type(error).__name__}
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
