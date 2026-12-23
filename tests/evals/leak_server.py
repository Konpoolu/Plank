"""A local Plank server for the leak test (docs/redaction-results.md). Never the live server. Invented data.

The invented robot 27ABC with secrets planted in its CAD, and the invented documents in tests/evals/documents,
checked by the local model on this computer (never while Inventor reads). Claude Code then works through its
gateway and MCP endpoint, and leak_check.py searches what was sent.

    python tests/evals/leak_server.py PORT OUT [--broken] [--settings FILE]

Writes OUT/token.txt (an AI tool's token), OUT/planted.json, and OUT/sent-N.json and OUT/reply-N.txt for every
request sent to Anthropic and its reply. --broken stops the redactor, to show that nothing is then sent.
--settings names a host settings file, to check the documents with that worker's own model.
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parents[2]
DOCS = ROOT / "tests" / "evals" / "documents"
DOCUMENTS = ("team-notes.md", "wiring.csv", "handoff.txt")

# Planted in the CAD: properties and parameters that a programmer's code might need
PLANTED_CAD = {
    "designer": "Morgan Ortiz",
    "vendor": "Tailspin Toys",
    "offset": "73.215",
    "camera": "Litware Vision",
}


def plant(robot: dict) -> None:
    for document in robot["documents"]:
        if document["path"].endswith("27ABC-000 Robot.iam"):
            document["properties"] = {"Designer": PLANTED_CAD["designer"], "Vendor": PLANTED_CAD["vendor"]}
        if document["path"].endswith("27ABC-300 Arm.iam"):
            offset = {"expression": "73.215 mm", "kind": "length", "name": "CAMERA_OFFSET", "unit": "mm"}
            camera = {"expression": "Litware Vision", "kind": "text", "name": "CAMERA_MODEL", "unit": "Text"}
            document["parameters"] += [offset | {"value": 73.215}, camera | {"value": PLANTED_CAD["camera"]}]


def main() -> None:
    sys.path[:0] = [str(ROOT / "tests" / "unit" / "server"), str(ROOT / "tests")]
    import pytest
    import uvicorn
    import yaml
    from people import Person
    from test_context_tools import Design

    from plank.host.model import LocalModel, from_settings
    from plank.host.settings import load_settings
    from plank.server.api.accounts import Role, TokenKind
    from plank.server.redaction.gateway import Upstream
    from plank.server.redaction.text import RedactionError
    from plank.server.settings import ServerSettings
    from plank.shared.convention import load_convention

    port, out, broken = int(sys.argv[1]), Path(sys.argv[2]), "--broken" in sys.argv
    out.mkdir(parents=True, exist_ok=True)
    settings = ServerSettings(data_folder=out / "server", public_url=f"http://127.0.0.1:{port}")
    lab = Design(settings, pytest.MonkeyPatch(), load_convention(ROOT / "config" / "convention.yaml"))
    files = lab.files | {name: (DOCS / name).read_bytes() for name in DOCUMENTS}
    for data in files.values():
        lab.design.upload(data)
    reply = lab.design.release(
        files, lab.design.latest(), libraries=[{"project": "parts", "version": "v0001"}]
    )
    assert reply.status_code == 200, reply.text
    version = reply.json()["version"]
    lab.publish(version, plant)
    planted = {
        "cad": list(PLANTED_CAD.values()),
        "documents": yaml.safe_load((DOCS / "planted.yaml").read_text()),
    }
    (out / "planted.json").write_text(json.dumps(planted, indent=1))
    pat = Person(lab.app, "Pat", Role.PROGRAMMER)
    (out / "token.txt").write_text(pat.token(TokenKind.AI)["Authorization"].removeprefix("Bearer "))

    class Desk:
        """The local model, asked directly; on the server the desk hands it to the laptop's worker."""

        is_ready = True
        model = (
            from_settings(load_settings(Path(sys.argv[sys.argv.index("--settings") + 1])))
            if "--settings" in sys.argv
            else LocalModel("http://127.0.0.1:11434", "qwen3.5-4b", seconds=240)
        )

        def ask(self, messages, form):
            return self.model.reply(messages, form)

    class Recording(Upstream):
        count = 0

        def send(self, path, query, headers, body):
            Recording.count += 1
            number = Recording.count  # another session may send while this one waits
            (out / f"sent-{number}.json").write_bytes(body)
            return Copying(super().send(path, query, headers, body), out / f"reply-{number}.txt")

    book = lab.app.state.redaction_book
    book.checks._desk = Desk()
    if broken:

        def stopped():
            raise RedactionError("the redactor was stopped for the leak test")

        book.table = stopped
    lab.app.state.anthropic = Recording()
    while not broken:  # check the documents before Claude Code starts
        try:
            book.table()
            break
        except RedactionError as waiting:
            print(waiting, flush=True)
            time.sleep(5)
    print("ready", version, flush=True)
    uvicorn.run(lab.app, host="127.0.0.1", port=port, log_level="warning")


class Copying:
    """The reply as Anthropic sent it, copied to a file while it is read."""

    def __init__(self, reply, file: Path):
        self._reply, self._file = reply, open(file, "wb")  # noqa: SIM115 (closed with the reply)
        self.status = reply.status

    def getheaders(self):
        return self._reply.getheaders()

    def read(self):
        return self._copy(self._reply.read())

    def readline(self):
        return self._copy(self._reply.readline())

    def _copy(self, data: bytes) -> bytes:
        self._file.write(data)
        self._file.flush()
        return data

    def close(self):
        self._file.close()
        self._reply.close()


if __name__ == "__main__":
    main()
