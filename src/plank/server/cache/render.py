"""From one extraction to every file of a version. A pure function: no AI, clock, network or random order."""

from plank.server.cache.index import LIBRARY_PLACES, VIOLATIONS, render_index
from plank.server.cache.part_files import render_library_places, render_part, render_violations
from plank.server.cache.robot import Robot
from plank.shared.convention import Convention
from plank.shared.extraction import Extraction
from plank.shared.manifest import LibraryVersion
from plank.shared.schema import Schema, canonical_json

INDEX = "CAD.md"
EXTRACTION = "extraction.json"


class Release(Schema):
    """What CAD.md says about the push and cannot find in the extraction."""

    pushed_by: str
    libraries: list[LibraryVersion]


def render(extraction: Extraction, release: Release, convention: Convention) -> dict[str, str]:
    """Every file of one version: path inside its folder -> exact text. Includes EXTRACTION itself."""
    robot = Robot(extraction, convention)
    return {
        INDEX: render_index(robot, release.pushed_by, release.libraries),
        EXTRACTION: canonical_json(extraction),
        VIOLATIONS: render_violations(robot),
        LIBRARY_PLACES: render_library_places(robot),
        **{file: render_part(robot, robot.documents[key]) for key, file in robot.part_files.items()},
    }
