"""One extraction with the look-ups that several parts of the Markdown need: who is inside what, how many
copies there are, what to call a file and where its part file is."""

import hashlib
import unicodedata
from collections import Counter, defaultdict
from functools import cached_property
from pathlib import PurePosixPath

from plank.server.cache.text import escape, visible
from plank.shared.convention import Convention, category_of, split_parameter
from plank.shared.extraction import CadReading, Document, DocumentKind, Extraction, Occurrence, Parameter
from plank.shared.paths import check_name, same_file_key, stem_of
from plank.shared.schema import NotExtracted

Place = tuple[str, ...]


class Robot:
    def __init__(self, extraction: Extraction, convention: Convention):
        self.extraction = extraction
        self.convention = convention
        self.documents = {document.key: document for document in extraction.documents}
        self.top = self.documents[extraction.top_assembly]
        self.project_documents = [d for d in extraction.documents if extraction.in_project(d)]
        self.library_documents = [d for d in extraction.documents if not extraction.in_project(d)]

        self.inside: dict[Place, list[Occurrence]] = defaultdict(list)  # () is the top assembly
        self.copies: dict[str, list[Occurrence]] = defaultdict(list)  # by Document.key
        self.project_keys = {document.key for document in self.project_documents}
        self.placed = {occurrence.path: occurrence for occurrence in extraction.occurrences}
        self.unreadable: list[tuple[Occurrence, NotExtracted]] = []
        for occurrence in extraction.occurrences:
            self.inside[occurrence.path[:-1]].append(occurrence)
            if isinstance(occurrence.document, NotExtracted):
                self.unreadable.append((occurrence, occurrence.document))
            else:
                self.copies[occurrence.document].append(occurrence)

        self.part_files = part_file_names(self.project_documents)
        paths = {document.path for document in extraction.documents}
        self._times = Counter(same_file_key(PurePosixPath(path).name) for path in paths)
        self._parts_below: dict[Place, int] = {}
        self._labels: dict[str, str] = {}  # by Document.key, as are the categories
        self._categories: dict[str, str | None] = {}

    def document_at(self, occurrence: Occurrence) -> Document | None:
        """None if the file could not be read."""
        key = occurrence.document
        return None if isinstance(key, NotExtracted) else self.documents[key]

    def missing_names(self, occurrence: Occurrence) -> list[str]:
        """The missing files that the reason of an unreadable copy names. Empty if something else is wrong."""
        if not isinstance(occurrence.document, NotExtracted):
            return []
        reason = occurrence.document.not_extracted
        return [file.name for file in self.extraction.missing_files if file.name in reason]

    def is_kind(self, occurrence: Occurrence, kind: DocumentKind) -> bool:
        document = self.document_at(occurrence)
        return document is not None and document.kind is kind

    def parts_below(self, place: Place) -> int:
        """All parts in one copy of an assembly, at every depth. Counted once, as each assembly asks again."""
        if place not in self._parts_below:
            self._parts_below[place] = sum(
                self.is_kind(o, DocumentKind.PART) + self.parts_below(o.path) for o in self.inside[place]
            )
        return self._parts_below[place]

    @cached_property
    def parameter_groups(self) -> dict[str, dict[str, dict[str, list[tuple[Document, Parameter]]]]]:
        """Group -> NAME -> member -> every place that defines it, in the project's own files."""
        found = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        for document in self.project_documents:
            for parameter in document.parameters:
                if parts := split_parameter(parameter.name, self.convention):
                    group, name, member = parts
                    found[group][name][member].append((document, parameter))
        return found

    def quantity(self, document: Document) -> int:
        return 1 if document is self.top else len(self.copies[document.key])

    def label(self, document: Document) -> str:
        """The file name, or the whole path if two files have that name."""
        if document.key not in self._labels:
            self._labels[document.key] = self._new_label(document)
        return self._labels[document.key]

    def category(self, document: Document) -> str | None:
        """ "motor" or "sensor" for a library part that is one."""
        if document.key not in self._categories:
            self._categories[document.key] = category_of(document.path, self.convention)
        return self._categories[document.key]

    def _new_label(self, document: Document) -> str:
        repeated = self._times[same_file_key(document.file_name)] > 1
        name = escape(document.path if repeated else document.file_name)
        return f"{name} (model state {escape(document.model_state)})" if document.model_state else name

    def link(self, document: Document) -> str:
        """The label, linked to its part file. Library parts have none."""
        file = self.part_files.get(document.key)
        return f"[{self.label(document)}](<{file}>)" if file else self.label(document)

    def has_placeholder_material(self, document: Document) -> bool:
        """Nobody chose its material."""
        placeholders = {name.casefold() for name in self.convention.placeholder_materials}
        return isinstance(document.material, str) and document.material.casefold() in placeholders

    def has_unreliable_mass(self, document: Document) -> bool:
        """The material does not matter where the mass was typed in by hand."""
        return self.has_placeholder_material(document) and document.mass.overridden is not True


def place_text(place: Place) -> str:
    """Where a placed copy is: "27ABC-300 Arm:1 > Example Motor:1"."""
    return " > ".join(escape(name) for name in place)


def placed_library_parts(reading: CadReading) -> list[Occurrence]:
    """The copies of library parts that the design's own designers put in place, not those inside a bought
    assembly. Those whose file could not be read are left out."""
    own = {document.key for document in reading.documents if reading.in_project(document)}
    documents = {occurrence.path: occurrence.document for occurrence in reading.occurrences}
    return [
        occurrence
        for occurrence in reading.occurrences
        if not isinstance(occurrence.document, NotExtracted)
        and occurrence.document not in own
        and (len(occurrence.path) == 1 or documents.get(occurrence.path[:-1]) in own)
    ]


# --- Names of part files ------------------------------------------------------------------------------


def part_file_names(documents: list[Document]) -> dict[str, str]:
    """Document.key -> "parts/27ABC-300 Arm.md". No two are equal, even if upper and lower case count as one.

    Names that would be equal all get a code worked out from the whole path, so it never depends on the order.
    The code follows a "~", which _file_stem takes out of every name, so no file can be named to look like it.
    """
    stems = {document.key: _file_stem(document) for document in documents}
    times = Counter(same_file_key(stem) for stem in stems.values())
    names = {}
    for key, stem in stems.items():
        if times[same_file_key(stem)] > 1:
            stem = f"{stem}~{hashlib.sha256(key.encode()).hexdigest()[:12]}"
        names[key] = f"parts/{stem}.md"
    return names


def _file_stem(document: Document) -> str:
    """The file name without its extension, made only of characters that are safe in a path and in a link."""
    stem = stem_of(document.file_name)
    if document.model_state:
        stem += f" ({document.model_state})"
    stem = visible(unicodedata.normalize("NFC", stem))  # some letters have no shape
    stem = "".join(c if c.isalnum() or c in " -_.,()+&='" else "-" for c in stem)
    stem = stem.encode()[:150].decode(errors="ignore").strip(" .")  # Linux allows 255 bytes in a name
    try:
        return check_name(stem)
    except ValueError:  # nothing left, or a name that Windows keeps for itself, such as "con"
        return f"part {stem}".strip()
