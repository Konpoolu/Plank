from pathlib import Path

import pytest

from plank.host.inventor.fake import FakeInventorReader
from plank.shared.convention import load_convention
from plank.shared.gears import load_gear_words

TESTS = Path(__file__).parent


@pytest.fixture
def fixtures():
    return TESTS / "fixtures" / "extraction"


@pytest.fixture
def convention():
    return load_convention(TESTS.parent / "config" / "convention.yaml")


@pytest.fixture
def gear_words():
    return load_gear_words(TESTS.parent / "config" / "gears.yaml")


@pytest.fixture
def reading(fixtures):
    """The invented robot's CadReading."""
    return FakeInventorReader.from_extraction(fixtures / "robot.json").reading
