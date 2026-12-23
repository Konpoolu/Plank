"""The decision at the heart of a pull, for every combination of one file's three states."""

from itertools import product

import pytest

from plank.client.pull import PullPlan, plan_pull
from plank.shared.manifest import ManifestFile


def file(contents, path="Arm/Plate.ipt"):
    return ManifestFile(path=path, size=1, sha256=contents * 64)


def decide(base, local, target, was=None, now=None):
    lists = [{"arm/plate.ipt": file(c)} if c else {} for c in (base, local, target)]
    return plan_pull(*lists, was, now, PullPlan(version=None, manifest=None, only=now))


@pytest.mark.parametrize("base, local, target", list(product([None, "a", "b", "c"], repeat=3)))
def test_every_case(base, local, target):
    plan = decide(base, local, target)
    touched = plan.write + plan.remove
    if local == target:
        assert not touched and not plan.conflicts
    elif local == base:  # the designer changed nothing, so they get the version exactly
        assert [f.sha256[0] for f in plan.write] == ([target] if target else [])
        assert [f.sha256[0] for f in plan.remove] == ([] if target else [local])
    else:  # the designer's own change is never touched without asking
        assert not touched
        assert len(plan.conflicts) == (0 if base == target else 1)
        assert len(plan.mine) == (1 if base == target else 0)


def test_files_that_were_not_wanted_are_not_deletions():
    assert decide("a", None, "a", was=["Lift"], now=["Lift"]).mine == []
    assert decide("a", None, "b", was=["Lift"], now=["Lift"]).write == []
    # Wanted from now on: download it, rather than think that the designer deleted it
    assert decide("a", None, "a", was=["Lift"], now=["lift", "ARM"]).write == [file("a")]
    # On this PC anyway: keep it up to date
    assert decide("a", "a", "b", was=["Lift"], now=["Lift"]).write == [file("b")]
