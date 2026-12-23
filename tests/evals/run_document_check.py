"""Checks the invented documents in tests/evals/documents with the redacting model (decision 65), as the
server would, and says which planted secrets would still leave. Needs the local model on this computer, and
never while Inventor reads (decision 48).

    python tests/evals/run_document_check.py [--model qwen3.5-4b | --settings FILE] [--no-backstop]

A planted secret counts as hidden when its document, redacted with what was found, no longer holds it.
"""

import argparse
import time
from pathlib import Path

import yaml

from plank.host.model import LocalModel, from_settings
from plank.host.settings import load_settings
from plank.server.redaction import documents
from plank.server.redaction.secrets import Secrets, is_number
from plank.server.redaction.text import Table

HERE = Path(__file__).parent / "documents"


class Desk:
    """Stands in for the server's desk: asks the local model directly."""

    def __init__(self, model: LocalModel):
        self.model, self.questions, self.seconds = model, 0, 0.0

    def ask(self, messages, form):
        start = time.monotonic()
        reply = self.model.reply(messages, form)
        self.questions, self.seconds = self.questions + 1, self.seconds + time.monotonic() - start
        return reply


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--model", default="qwen3.5-4b")
    options.add_argument("--address", default="http://127.0.0.1:11434")
    options.add_argument("--settings", type=Path, help="a host settings file: its model instead of --model")
    options.add_argument("--no-backstop", action="store_true", help="the model alone, to see what it finds")
    args = options.parse_args()
    model = (
        from_settings(load_settings(args.settings))
        if args.settings
        else LocalModel(args.address, args.model, seconds=240)
    )
    desk = Desk(model)
    checks = documents.DocumentChecks(Path("unused"), None, desk)
    planted = yaml.safe_load((HERE / "planted.yaml").read_text(encoding="utf-8"))
    leaks = total = 0
    for name, secrets in planted.items():
        text = (HERE / name).read_text(encoding="utf-8")
        found = set() if args.no_backstop else documents.backstop(text)
        for piece in documents.pieces(text):
            found.update(checks._ask(piece))
        hidden = Secrets()
        for item in found:
            hidden.add_number(float(item)) if is_number(item) else hidden.add_name(item)
        redacted = Table(hidden, b"k" * 32).redact(text)
        left = [s for s in secrets if s in redacted]
        leaks, total = leaks + len(left), total + len(secrets)
        print(f"{name}: {len(secrets) - len(left)} of {len(secrets)} hidden. Left: {left or 'none'}")
    asked = f"{desk.questions} questions, {desk.seconds:.0f} s"
    print(f"{total - leaks} of {total} planted secrets hidden; {asked}")
    desk.model.unload()


if __name__ == "__main__":
    main()
