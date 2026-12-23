import importlib.util
import json

import pytest
from pydantic import ValidationError

from plank.shared.extraction import CadReading, Extraction, Parameter
from plank.shared.manifest import Manifest
from plank.shared.schema import NotExtracted, canonical_json


def test_fixture_files_match_the_script_that_makes_them(fixtures):
    spec = importlib.util.spec_from_file_location("make_robot", fixtures / "make_robot.py")
    make_robot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_robot)
    for name, text in make_robot.make_files().items():
        assert (fixtures / name).read_bytes() == text.encode(), f"run make_robot.py: {name} is out of date"


def test_fixture_extraction_belongs_to_the_fixture_manifest(fixtures):
    manifest = Manifest.model_validate_json((fixtures / "manifest.json").read_bytes())
    extraction = Extraction.model_validate_json((fixtures / "robot.json").read_bytes())
    assert extraction.manifest_sha256 == manifest.sha256()
    hashes = {f"{manifest.folder}/{f.path}": f.sha256 for f in manifest.files}
    for document in extraction.documents:
        if extraction.in_project(document):
            assert hashes[document.path] == document.sha256


def test_same_content_in_any_order_gives_the_same_bytes(reading):
    data = json.loads(canonical_json(reading))
    data["missing_files"] = [{"name": "Example.ipt", "placements": n} for n in (1, 2)]  # in two folders
    one = canonical_json(CadReading.model_validate(data))
    for name in ("documents", "occurrences", "missing_files"):
        data[name].reverse()
    assert canonical_json(CadReading.model_validate(data)) == one


def test_missing_value_keeps_its_reason(reading):
    again = CadReading.model_validate_json(canonical_json(reading))
    reasons = [o.document.not_extracted for o in again.occurrences if isinstance(o.document, NotExtracted)]
    assert reasons == ["file not found: Example Bracket.ipt"]


def broken(reading, change):
    data = json.loads(canonical_json(reading))
    change(data)
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["documents"].append(d["documents"][0]), "document is listed twice"),
        (lambda d: d["occurrences"].append(d["occurrences"][0]), "occurrence is listed twice"),
        (lambda d: d["occurrences"][0].update(document="nowhere.ipt"), "unknown document"),
        (lambda d: d.update(top_assembly="nowhere.iam"), "not in the documents"),
        (lambda d: d["documents"][0]["mass"].update(mass_kg=None), "mass_kg"),
        (lambda d: d["documents"][0]["mass"].update(mass_kg=-1), "mass_kg"),
        (lambda d: d["documents"][0]["mass"].update(mass_kg=float("nan")), "mass_kg"),
        (lambda d: d["documents"][0]["mass"].update(mass_kg={"not_extracted": ""}), "mass_kg"),
    ],
)
def test_inconsistent_readings_are_refused(reading, change, message):
    with pytest.raises(ValidationError, match=message):
        CadReading.model_validate(broken(reading, change))


@pytest.mark.parametrize(
    ("kind", "value"),
    [("length", "5"), ("text", 5.0), ("other", 5.0), ("none", True), ("boolean", 1.0)],
)
def test_parameter_value_must_fit_its_kind(kind, value):
    with pytest.raises(ValidationError):
        Parameter(name="A", expression="5", unit="?", kind=kind, value=value)


def test_text_port_is_not_turned_into_a_number():
    port = Parameter(name="A", expression="5", unit="Text", kind="text", value="5")
    assert Parameter.model_validate_json(canonical_json(port)).value == "5"


@pytest.mark.parametrize("value", [True, 1.0])
def test_true_and_one_stay_different(value):
    kind = "boolean" if value is True else "none"
    parameter = Parameter(name="A", expression="x", unit="?", kind=kind, value=value)
    again = Parameter.model_validate_json(canonical_json(parameter)).value
    assert (type(again), again) == (type(value), value)
