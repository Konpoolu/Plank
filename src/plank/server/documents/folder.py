"""Which files of a version are documents, and their text."""

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from plank.server.documents.child import CPU_SECONDS
from plank.server.documents.readers import Line
from plank.server.files.store import FileStore
from plank.shared.convention import FileRules
from plank.shared.manifest import Manifest, ManifestFile

log = logging.getLogger("plank.server.documents")

KINDS = {
    ".txt": "text",
    ".md": "text",
    ".csv": "csv",
    ".tsv": "csv",
    ".xlsx": "excel",
    ".xlsm": "excel",
    ".docx": "word",
    ".pdf": "pdf",
}
OTHER_DOCUMENTS = {  # named in a list, so that nobody thinks they do not exist
    ".xls": "this old format cannot be read. Save it as .xlsx and push again",
    ".doc": "this old format cannot be read. Save it as .docx and push again",
}
READER = "2"  # raise it when readers.py changes what it gives, so that every document is read again
LARGEST = 20_000_000  # bytes
WAIT_SECONDS = 60  # for a document that uses no processor time, but does not end either


class Unreadable(Exception):
    """Why a document has no text, in words for people."""


@dataclass(frozen=True)
class Document:
    lines: list[Line]
    notes: list[str]


def _ending(file: ManifestFile) -> str:
    return PurePosixPath(file.path).suffix.casefold()


class DocumentFolder:
    """data_folder/documents/<reader>/<kind>-<hash of the document>.json: the texts read so far.

    They can always be read again from the file store, so they are not in the backup.
    """

    def __init__(self, root: Path, store: FileStore, rules: FileRules, keep_free: int = 0):
        self._root, self._store, self._rules, self._keep_free = root / READER, store, rules, keep_free
        self._root.mkdir(parents=True, exist_ok=True)
        self._one_reader = threading.Lock()  # the server has two cores

    def documents_of(self, manifest: Manifest) -> list[ManifestFile]:
        """Without the folders in which Inventor keeps old copies."""
        return [
            file
            for file in manifest.files
            if _ending(file) in KINDS.keys() | OTHER_DOCUMENTS.keys()
            and self._rules.needs_check_out(file.path)
        ]

    def problem(self, file: ManifestFile) -> str | None:
        """What is known without opening the document."""
        if _ending(file) in OTHER_DOCUMENTS:
            return OTHER_DOCUMENTS[_ending(file)]
        if file.size > LARGEST:
            return f"it is larger than {LARGEST // 1_000_000} MB"
        return None

    def is_read(self, file: ManifestFile) -> bool:
        return self.problem(file) is not None or self._saved(file).is_file()

    def read(self, file: ManifestFile) -> Document:
        """The text of a document of a released version. The first time takes a moment."""
        if problem := self.problem(file):
            raise Unreadable(problem)
        saved = self._saved(file)
        if not saved.is_file():
            with self._one_reader:
                if not saved.is_file():
                    answer = self._read_in_a_process(file)
                    if not self._save(saved, answer):
                        return _document(answer)
        return _document(saved.read_text(encoding="utf-8"))

    def _saved(self, file: ManifestFile) -> Path:
        return self._root / f"{KINDS[_ending(file)]}-{file.sha256}.json"

    def _read_in_a_process(self, file: ManifestFile) -> str:
        # -P: the folder in which the server runs holds data, so nothing there may be taken for code
        command = [sys.executable, "-P", "-m", "plank.server.documents.child", KINDS[_ending(file)]]
        try:
            done = subprocess.run(
                [*command, str(self._store.path(file.sha256))],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # a library's warnings can repeat the document
                timeout=WAIT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            log.warning("a document was not read within %s s", WAIT_SECONDS)
            raise Unreadable("reading it took too long") from None
        if done.returncode == -getattr(signal, "SIGXCPU", signal.SIGTERM):
            return json.dumps({"problem": f"reading it takes more than {CPU_SECONDS} s"})
        if done.returncode != 0:
            log.error("the process that reads documents ended with code %s", done.returncode)
            raise Unreadable("the server could not read it. An admin can look in the server's log")
        answer = done.stdout.decode("ascii")
        if error := json.loads(answer).get("error"):
            log.warning("a document could not be read: %s", error)
        return answer

    def _save(self, saved: Path, answer: str) -> bool:
        if shutil.disk_usage(self._root).free - len(answer) < self._keep_free:
            return False
        new = self._root / f"{uuid.uuid4().hex}.new"
        new.write_text(answer, encoding="ascii")
        os.replace(new, saved)
        return True


def _document(answer: str) -> Document:
    values = json.loads(answer)
    if "problem" in values:
        raise Unreadable(values["problem"])
    return Document([Line(*line) for line in values["lines"]], values["notes"])
