"""The documents beside the CAD, as the tools show them: never as if their text were a value of the CAD."""

import time

from plank.server.cache.text import quoted, visible
from plank.server.context.search import has_word, tokens_of
from plank.server.documents import Document, DocumentFolder, Line, Unreadable
from plank.shared.manifest import ManifestFile
from plank.shared.paths import same_file_key

LINES_SHOWN = 25
NAMES_SHOWN = 100
SECONDS = 60  # for documents that were never read before, in one question


def document_list(folder: DocumentFolder, files: list[ManifestFile]) -> str:
    if not files:
        return "There are no documents in this version."
    lines = []
    for file in files[:NAMES_SHOWN]:
        problem = folder.problem(file)
        about = f"cannot be read: {problem}" if problem else f"{max(1, round(file.size / 1000))} KB"
        lines.append(f"- {visible(file.path)} ({about})")
    if len(files) > NAMES_SHOWN:
        lines.append(f"- and {len(files) - NAMES_SHOWN} more. find_in_documents searches them too.")
    return "\n".join(["Documents:", *lines])


def read_lines(folder: DocumentFolder, files: list[ManifestFile], name: str, start: str, longest: int) -> str:
    """One document from its beginning or from a place in it, up to `longest` characters."""
    found = _named(files, name)
    if len(found) != 1:
        if not found:
            return f"not in cache: this version has no document named {quoted(name)}. See list_documents."
        return f"{len(found)} documents match. Ask again with one.\n{document_list(folder, found)}"
    path = visible(found[0].path)
    try:
        document = folder.read(found[0])
    except Unreadable as problem:
        return f"not in cache: {path} cannot be read: {problem}."
    first = _index_of(document, start)
    if first is None:
        there_is = "It has no text at all."
        if document.lines:
            there_is = f"It goes from {_place(document.lines[0])} to {_place(document.lines[-1])}."
        return f"not in cache: {path} has no text at {quoted(start)}. {there_is}"
    shown, size = [f"Document {path}:", *_notes(document), ""], 0
    for line in document.lines[first:]:
        text = _shown(line)
        size += len(text) + 1
        if size > longest:
            shown.append(f'\nCUT HERE because it is too long. Ask again with start "{_place(line)}".')
            break
        shown.append(text)
    return "\n".join(shown if document.lines else [*shown, "It has no text."])


def find_lines(folder: DocumentFolder, files: list[ManifestFile], words: list[str]) -> str:
    """The lines that hold every word. A word may be in the file's name, place or heading too."""
    found, skipped, known = [], [], set()
    until = time.monotonic() + SECONDS
    for file in files:
        path = visible(file.path)
        if time.monotonic() > until and not folder.is_read(file):
            skipped.append(f"- {path}: there was no time left. Ask again")
            continue
        try:
            document = folder.read(file)
        except Unreadable as problem:
            skipped.append(f"- {path}: {problem}")
            continue
        headings = _headings(document)
        for line in document.lines:
            heading = headings.get(line.table)
            own = tokens_of(line.text)
            around = tokens_of(f"{file.path} {line.place} {heading.text if heading else ''}")
            in_line = {word for word in words if has_word(own, word)}
            matched = in_line | {word for word in words if has_word(around, word)}
            known |= matched
            if in_line and len(matched) == len(words):
                found.append((-len(in_line), path, heading, line))
    return "\n".join([*_found(found, files, words, known), *_not_searched(skipped)])


def changed_documents(old: list[ManifestFile], new: list[ManifestFile]) -> list[str]:
    before, after = ({file.path: file.sha256 for file in files} for files in (old, new))
    changed = [(path, "new") for path in after.keys() - before.keys()]
    changed += [(path, "removed") for path in before.keys() - after.keys()]
    changed += [(p, "changed") for p in before.keys() & after.keys() if before[p] != after[p]]
    if not changed:
        return []
    more = [f"- and {len(changed) - NAMES_SHOWN} more"] if len(changed) > NAMES_SHOWN else []
    lines = [f"- {visible(path)}: {what}" for path, what in sorted(changed)[:NAMES_SHOWN]]
    return ["", "Documents beside the CAD:", *lines, *more]


def _named(files: list[ManifestFile], name: str) -> list[ManifestFile]:
    """The exact path first, then the exact file name, then names that hold it."""
    wanted = same_file_key(name.strip())
    if not wanted:
        return []
    keys = [(same_file_key(visible(file.path)), file) for file in files]
    for fits in (
        lambda key: key == wanted,
        lambda key: key.rsplit("/", 1)[-1] == wanted,
        lambda key: wanted in key,
    ):
        if found := [file for key, file in keys if fits(key)]:
            return found
    return []


def _index_of(document: Document, start: str) -> int | None:
    """Where a place begins. "sheet Motors" means its first row."""
    wanted = start.strip().casefold()
    if not wanted:
        return 0
    places = [_place(line).casefold() for line in document.lines]
    return next((i for i, p in enumerate(places) if p == wanted or p.startswith(f"{wanted},")), None)


def _place(line: Line) -> str:
    return visible(line.place)


def _shown(line: Line) -> str:
    """Begins with its place, so that no text from a document can look like a line from Plank."""
    return f"{_place(line)}: {visible(line.text)}"


def _notes(document: Document) -> list[str]:
    return [f"NOTE: {note}" for note in document.notes]


def _headings(document: Document) -> dict[str, Line]:
    first = {}
    for line in document.lines:
        if line.table:
            first.setdefault(line.table, line)
    return first


def _found(found: list, files: list[ManifestFile], words: list[str], known: set[str]) -> list[str]:
    if not found:
        asked = ", ".join(words)
        text = f"not in cache: no line in the {len(files)} documents holds all of these words: {asked}."
        if unknown := [word for word in words if word not in known]:
            text += f" Found nowhere: {', '.join(unknown)}."
        return [text, "Do not guess the value."]
    found.sort(key=lambda item: item[0])
    groups: dict[tuple, list[Line]] = {}
    for _, path, heading, line in found[:LINES_SHOWN]:
        groups.setdefault((path, heading), []).append(line)
    shown = []
    for (path, heading), lines in groups.items():
        shown.append(f"From the document {path}:")
        if heading and heading not in lines:
            shown.append(f"{_shown(heading)}   (first row of the table)")
        shown += [*(_shown(line) for line in lines), ""]
    if len(found) > LINES_SHOWN:
        shown.append(f"{len(found) - LINES_SHOWN} more lines match. Add a word to see fewer.")
    return shown


def _not_searched(skipped: list[str]) -> list[str]:
    more = [f"- and {len(skipped) - NAMES_SHOWN} more"] if len(skipped) > NAMES_SHOWN else []
    return ["", "NOT SEARCHED:", *skipped[:NAMES_SHOWN], *more] if skipped else []
