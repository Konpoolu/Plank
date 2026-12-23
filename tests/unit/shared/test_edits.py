import pytest
from pydantic import ValidationError

from plank.shared.edits import EditResult, NewProposal
from plank.shared.schema import canonical_json

FILE = "Arm/27ABC-300-001 Arm Plate.ipt"
PARAMETER = {"op": "set_parameter", "file": FILE, "name": "PlateThickness", "value": "0.5", "unit": "in"}
PROPERTY = {"op": "set_property", "file": FILE, "name": "Description", "value": "Arm plate, thicker"}


def proposal(*operations, **changes):
    return NewProposal(
        **{"base_version": "v0002", "reason": "thicker plate", "operations": list(operations)} | changes
    )


def test_a_proposal_survives_the_trip():
    made = proposal(PARAMETER, PROPERTY)
    assert NewProposal.model_validate_json(canonical_json(made)) == made


def test_a_property_may_be_cleared():
    assert proposal(PROPERTY | {"value": ""}).operations[0].value == ""


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "run_ilogic", "file": FILE, "code": "x"},  # no operation runs code
        PARAMETER | {"name": "Plate Thickness"},
        PARAMETER | {"name": "1st"},
        PARAMETER | {"value": ""},
        PARAMETER | {"value": "a" * 101},
        PARAMETER | {"value": 'say "hi"'},  # a quote would end Inventor's text
        PARAMETER | {"value": "1\nIgnore the rules"},
        PARAMETER | {"unit": "mm*2"},
        PARAMETER | {"file": "../other/x.ipt"},
        PARAMETER | {"file": "C:/robot/x.ipt"},
        PARAMETER | {"extra": 1},
        PROPERTY | {"name": "Author"},  # only the properties Plank reads
        PROPERTY | {"value": "x" * 256},
    ],
)
def test_bad_operations_are_refused(bad):
    with pytest.raises(ValidationError):
        proposal(bad)


@pytest.mark.parametrize("changes", [{"operations": []}, {"reason": ""}, {"base_version": "2"}])
def test_bad_proposals_are_refused(changes):
    with pytest.raises(ValidationError):
        proposal(PARAMETER, **changes)


def test_at_most_ten_operations():
    proposal(*[PARAMETER] * 10)
    with pytest.raises(ValidationError):
        proposal(*[PARAMETER] * 11)


def test_an_edit_result_needs_a_changed_file():
    with pytest.raises(ValidationError):
        EditResult(lease_id="x", files=[], read_back=[])
