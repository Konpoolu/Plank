"""The list of secrets that the gateway hides: every released version of every design, kept in memory.

A version is read again only when its cache changes. A version without a cache yet adds nothing: nobody can
read its values through Plank either. Each document blocks the gateway until the redacting
model has checked it (decision 65, `documents.py`); then what was found in it joins the list.
"""

import os
import secrets as random
import threading
from collections.abc import Iterable
from pathlib import Path

from plank.server.cache import CacheFolder
from plank.server.cache.render import EXTRACTION
from plank.server.database import Database
from plank.server.documents import DocumentFolder
from plank.server.files import versions
from plank.server.redaction.documents import DocumentChecks
from plank.server.redaction.secrets import Secrets, secrets_of
from plank.server.redaction.text import Learned, RedactionError, Table
from plank.shared.api import ProjectKind
from plank.shared.convention import Convention
from plank.shared.extraction import Extraction
from plank.shared.manifest import ManifestFile

KEY_BYTES = 32


class Book:
    def __init__(
        self,
        db: Database,
        cache: CacheFolder,
        documents: DocumentFolder,
        convention: Convention,
        key: Path,
        checks: DocumentChecks,
        readable: Iterable[float] = (),
    ):
        self._db, self._cache, self._documents, self._convention = db, cache, documents, convention
        self._key_file, self.checks, self._readable = key, checks, tuple(readable)
        # (project, version) -> its documents, and its CAD's secrets with the state of the cache they are of.
        # Inventor reads a version minutes after its release, and can read it again: then they change
        self._files: dict[tuple[str, str], list[ManifestFile]] = {}
        self._read: dict[tuple[str, str], tuple[int, Secrets | None]] = {}
        self._from_documents: dict[str, Secrets] = {}  # hash of a checked document -> what was found in it
        self._learned = Learned()
        self._table: Table | None = None
        self._table_of: frozenset = frozenset()
        self._lock = threading.Lock()

    def table(self) -> Table:
        """Placeholders for everything released so far. Raises RedactionError when it cannot be trusted."""
        try:
            with self._db.read() as con:
                wanted = [
                    (project.id, version.version, versions.read_manifest(con, project.id, version.version))
                    if (project.id, version.version) not in self._files
                    else (project.id, version.version, None)
                    for project in versions.list_projects(con)
                    if project.kind == ProjectKind.DESIGN and project.latest
                    for version in versions.list_versions(con, project.id)
                ]
            with self._lock:
                for project, version, manifest in wanted:
                    if manifest is not None:
                        self._files[project, version] = self._documents.documents_of(manifest)
                    state = self._cache.state_of(project, version)
                    if self._read.get((project, version), (None, None))[0] != state:
                        self._read[project, version] = (state, self._read_version(project, version))
                files = {file.sha256: file for p, v, _ in wanted for file in self._files[p, v]}
                unchecked = [file for sha256, file in sorted(files.items()) if not self._document_read(file)]
                if unchecked:
                    self.checks.want(unchecked)
                    raise RedactionError(self.checks.why_waiting(len(unchecked)))
                done = frozenset([(p, v, self._read[p, v][0]) for p, v, _ in wanted] + sorted(files))
                if self._table is None or done != self._table_of:
                    everything = Secrets()
                    for _, secrets in (self._read[p, v] for p, v, _ in wanted):
                        if secrets is not None:
                            everything.update(secrets)
                    for sha256 in sorted(files):
                        everything.update(self._from_documents[sha256])
                    self._table, self._table_of = (
                        Table(everything, self._key(), self._learned, self._readable),
                        done,
                    )
                return self._table
        except RedactionError:
            raise
        except Exception as error:  # anything unexpected blocks the request: never send it unredacted
            raise RedactionError(f"the list of secrets could not be read ({type(error).__name__})") from None

    def _read_version(self, project: str, version: str) -> Secrets | None:
        text = self._cache.read(project, version, EXTRACTION)
        if text is None:
            return None  # not read by Inventor yet, or it failed: not readable through Plank
        extraction = Extraction.model_validate_json(text)
        return secrets_of(project, extraction, self._convention, extraction.drives)

    def _document_read(self, file: ManifestFile) -> bool:
        """Whether the model has checked a document; if so, what it found is in _from_documents."""
        if file.sha256 in self._from_documents:
            return True
        found = self.checks.found(file)
        if found is None:
            return False
        secrets = Secrets()
        for text in found:
            secrets.add_found(text)
        self._from_documents[file.sha256] = secrets
        return True

    def _key(self) -> bytes:
        """The server's own key for placeholders. Made once; losing it only changes the placeholders."""
        if not self._key_file.exists():
            self._key_file.parent.mkdir(parents=True, exist_ok=True)
            new = self._key_file.with_suffix(".new")
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
                file.write(random.token_bytes(KEY_BYTES))
                file.flush()
                os.fsync(file.fileno())
            os.replace(new, self._key_file)
        key = self._key_file.read_bytes()
        if len(key) != KEY_BYTES:
            raise RedactionError("the redaction key file is damaged")
        return key
