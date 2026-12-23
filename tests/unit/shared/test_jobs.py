import pytest
from pydantic import ValidationError

from plank.shared.jobs import Job, JobFailure
from plank.shared.schema import canonical_json


def make_job(convention, gear_words, **changes):
    data = {
        "id": "7",
        "type": "extract",
        "project": "demo",
        "version": "v0013",
        "attempt": 1,
        "lease_id": "x",
    }
    return Job(**data | changes, convention=convention, gear_words=gear_words)


def test_job_survives_the_trip_to_the_host(convention, gear_words):
    job = make_job(convention, gear_words)
    assert Job.model_validate_json(canonical_json(job)) == job


@pytest.mark.parametrize("bad", [{"attempt": 3}, {"type": "run_code"}, {"version": "13"}, {"lease_id": ""}])
def test_bad_jobs_are_refused(convention, gear_words, bad):
    with pytest.raises(ValidationError):
        make_job(convention, gear_words, **bad)


def test_a_reason_cannot_fill_the_database():
    with pytest.raises(ValidationError):
        JobFailure(lease_id="x", reason="a" * 501)


ORDER = {
    "proposal": 3,
    "operations": [{"op": "set_property", "file": "a.ipt", "name": "Vendor", "value": "x"}],
}


def test_an_edit_job_carries_its_operations(convention, gear_words):
    job = make_job(convention, gear_words, type="edit", edit=ORDER)
    assert Job.model_validate_json(canonical_json(job)) == job


@pytest.mark.parametrize("bad", [{"type": "edit"}, {"type": "extract", "edit": ORDER}])
def test_operations_only_with_an_edit_job(convention, gear_words, bad):
    with pytest.raises(ValidationError):
        make_job(convention, gear_words, **bad)
