"""Looking through a folder with more files than one thread looks at."""

import hashlib

import pytest

from plank.client import workspace
from plank.client.errors import Problem
from plank.client.workspace import ProjectNotes, Workspace
from plank.shared.api import ProjectKind

MANY = workspace.LOOKED_AT_ONCE * 2 + 50


@pytest.fixture
def library(tmp_path):
    for number in range(MANY):
        file = tmp_path / "Library" / f"Kind {number % 7}" / f"Part {number}.ipt"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"%d" % number)
    return Workspace(tmp_path)


@pytest.fixture
def notes():
    return ProjectNotes(project="library", folder="Library", kind=ProjectKind.LIBRARY)


def test_every_file_keeps_its_own_size_and_contents(library, notes, convention):
    (library.folder / "Library" / "Kind 0" / "Part 0.ipt.lck").write_bytes(b"never pushed")
    files, seen = library.scan(notes, convention.files)
    expected = {f"Kind {n % 7}/Part {n}.ipt": hashlib.sha256(b"%d" % n).hexdigest() for n in range(MANY)}
    assert {file.path: file.sha256 for file in files.values()} == expected
    assert all(file.size == len(file.path.removesuffix(".ipt").split()[-1]) for file in files.values())
    assert files.keys() == seen.keys()


def test_only_a_changed_file_is_hashed_again(library, notes, convention, monkeypatch):
    _, seen = library.scan(notes, convention.files)
    (library.folder / "Library" / "Kind 3" / "Part 3.ipt").write_bytes(b"changed")
    hashed, really = [], workspace._hash
    monkeypatch.setattr(workspace, "_hash", lambda root, path: hashed.append(path) or really(root, path))
    files, _ = library.scan(notes.model_copy(update={"seen": seen}), convention.files)
    assert hashed == ["Kind 3/Part 3.ipt"]
    assert files["kind 3/part 3.ipt"].sha256 == hashlib.sha256(b"changed").hexdigest()


def test_a_file_that_cannot_be_looked_at_stops_the_scan(library, notes, convention, monkeypatch):
    really = workspace.os.stat

    def look(path, *more, **options):
        if str(path).endswith("Part 200.ipt"):
            raise PermissionError(13, "Permission denied")
        return really(path, *more, **options)

    monkeypatch.setattr(workspace.os, "stat", look)
    with pytest.raises(Problem, match="Part 200.ipt"):
        library.scan(notes, convention.files)
