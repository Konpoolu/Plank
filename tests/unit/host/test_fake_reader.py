from pathlib import Path

import pytest

from plank.host.inventor.fake import FakeInventorReader
from plank.host.inventor.reader import InventorError, InventorReader

WORKSPACE = Path("unused")


def test_fake_reads_the_fixture_robot(reading):
    fake: InventorReader = FakeInventorReader(reading)
    assert fake.health().running
    assert fake.read(WORKSPACE, reading.top_assembly) == reading


def test_changing_a_result_does_not_change_the_next_one(reading):
    fake = FakeInventorReader(reading)
    fake.read(WORKSPACE, reading.top_assembly).documents.clear()
    assert fake.read(WORKSPACE, reading.top_assembly).documents


def test_failures_can_be_imitated(reading):
    with pytest.raises(InventorError, match="cannot open"):
        FakeInventorReader(reading).read(WORKSPACE, "other.iam")
    with pytest.raises(InventorError, match="stuck"):
        FakeInventorReader(reading, error=InventorError("stuck")).read(WORKSPACE, reading.top_assembly)
    assert FakeInventorReader(reading, signed_in=False).health().signed_in is False
    closed = FakeInventorReader(reading)
    closed.close()
    closed.close()
    with pytest.raises(InventorError, match="not running"):
        closed.read(WORKSPACE, reading.top_assembly)
