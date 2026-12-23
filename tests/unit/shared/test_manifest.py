import hashlib
import time

import pytest
from pydantic import ValidationError

from plank.shared.manifest import Manifest
from plank.shared.schema import canonical_json

HASH = "0" * 64


def manifest(*paths, **changes):
    data = {
        "project": "demo",
        "folder": "27ABC Robot",
        "base_version": None,
        "top_assembly": paths[0],
        "files": [{"path": p, "size": 1, "sha256": HASH} for p in paths],
    }
    return Manifest.model_validate(data | changes)


def test_order_of_files_does_not_change_the_hash():
    a = manifest("b.iam", "a.ipt")
    b = manifest("a.ipt", "b.iam", top_assembly="b.iam")
    assert a.sha256() == b.sha256()
    assert a.sha256() == hashlib.sha256(canonical_json(a).encode()).hexdigest()


def test_survives_being_written_and_read():
    original = manifest("27ABC-000 Robot.iam")
    assert Manifest.model_validate_json(canonical_json(original)) == original


@pytest.mark.parametrize(
    "path",
    [
        "../outside.ipt",
        "a/../../outside.ipt",
        "/etc/passwd",
        "C:/Windows/x.ipt",
        "C:x.ipt",
        "a\\b.ipt",
        "a//b.ipt",
        "./a.ipt",
        "",
        "NUL",
        "con.ipt",
        "ends with dot.",
        "ends with space ",
        "line\nbreak.ipt",
    ],
)
def test_dangerous_paths_are_refused(path):
    with pytest.raises(ValidationError):
        manifest("ok.iam", path)


def test_folder_is_one_name():
    with pytest.raises(ValidationError):
        manifest("ok.iam", folder="a/b")


def test_paths_that_windows_treats_as_one_file_are_refused():
    with pytest.raises(ValidationError, match="listed twice"):
        manifest("Plate.ipt", "plate.IPT")


def test_top_assembly_must_be_in_the_files():
    with pytest.raises(ValidationError, match="not in the list"):
        manifest("a.ipt", top_assembly="b.iam")


def test_library_has_no_top_assembly():
    assert manifest("a.ipt", top_assembly=None).top_assembly is None


def test_misspelled_field_is_refused():
    with pytest.raises(ValidationError):
        manifest("a.ipt", base_versoin="v0001")


@pytest.mark.parametrize("bad", [{"sha256": "ABC"}, {"size": -1}])
def test_bad_file_entries_are_refused(bad):
    entry = {"path": "a.ipt", "size": 1, "sha256": HASH} | bad
    with pytest.raises(ValidationError):
        manifest("a.ipt", files=[entry])


def test_many_repeated_paths_are_refused_quickly():
    paths = [f"{n}.ipt" for n in range(20_000)]
    started = time.monotonic()
    with pytest.raises(ValidationError, match="listed twice"):
        manifest(*paths, "1.IPT")
    assert time.monotonic() - started < 2  # comparing each with each other took longer than that


@pytest.mark.parametrize("version", ["v0001", "v9999", "v10000"])
def test_version_names(version):
    assert manifest("a.ipt", base_version=version).base_version == version


@pytest.mark.parametrize("version", ["v001", "v00001", "v٠٠٠١", "v" + "9" * 40])
def test_other_version_names_are_refused(version):
    """Each version has one name, and its number fits in the database."""
    with pytest.raises(ValidationError):
        manifest("a.ipt", base_version=version)
