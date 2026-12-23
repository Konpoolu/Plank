"""Searches what the leak test's server (leak_server.py) sent to Anthropic for every planted secret and every
name and larger number that the redaction pass knows for the robot, and Claude Code's answers for placeholders
that were not put back.

    python tests/evals/leak_check.py OUT [ANSWER_FILES...]

A number can match by chance, such as Claude Code's own 120000 ms timeout: look at each hit before calling it
a leak.
"""

import json
import re
import sys
from pathlib import Path

from leak_server import plant

from plank.server.redaction.secrets import secrets_of
from plank.server.redaction.text import PLACEHOLDER
from plank.shared.convention import load_convention
from plank.shared.extraction import Extraction

ROOT = Path(__file__).parents[2]


def main() -> None:
    out, answers = Path(sys.argv[1]), [Path(name) for name in sys.argv[2:]]
    planted = json.loads((out / "planted.json").read_text(encoding="utf-8"))
    robot = json.loads(
        (ROOT / "tests" / "fixtures" / "extraction" / "robot.json").read_text(encoding="utf-8")
    )
    plant(robot)
    extraction = Extraction.model_validate(robot)
    convention = load_convention(ROOT / "config" / "convention.yaml")
    known = secrets_of("demo", extraction, convention, extraction.drives)
    sent = sorted(out.glob("sent-*.json"))
    bodies = "".join(file.read_text(encoding="utf-8") for file in sent)
    low = bodies.lower()
    secrets = set(planted["cad"]) | {secret for found in planted["documents"].values() for secret in found}
    print(f"{len(sent)} requests sent; replies that finished: {_finished(out)}")
    print("planted secrets found:", sorted(s for s in secrets if s in bodies) or "none")
    names = [n for n in known.names if re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", low)]
    print("names of the robot found:", sorted(names) or "none")
    numbers = [
        n
        for n in known.numbers
        if ("." in n or len(n) >= 3) and re.search(rf"(?<![\d.]){re.escape(n)}(?![\d])", bodies)
    ]
    print("numbers of the robot found (check each):", sorted(numbers) or "none")
    left = [
        m[0]
        for file in answers
        for m in PLACEHOLDER.finditer(file.read_text(encoding="utf-8", errors="replace"))
    ]
    print("placeholders not put back in the answers:", left or "none")


def _finished(out: Path) -> str:
    replies = sorted(out.glob("reply-*.txt"))
    done = [file for file in replies if "message_stop" in file.read_text(encoding="utf-8", errors="replace")]
    return f"{len(done)} of {len(replies)}"


if __name__ == "__main__":
    main()
