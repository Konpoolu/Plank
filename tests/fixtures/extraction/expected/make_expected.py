"""Writes the Markdown that the invented robot must give, beside this file.

    python tests/fixtures/extraction/expected/make_expected.py

Run it after changing the robot or the renderer, then read the difference in git before accepting it. The
tests compare every byte. extraction.json is not written, because it equals ../robot.json.
"""

import shutil
from pathlib import Path

from plank.server.cache import EXTRACTION, Release, render
from plank.shared.convention import load_convention
from plank.shared.extraction import Extraction
from plank.shared.manifest import LibraryVersion

HERE = Path(__file__).parent
CONVENTION = HERE.parents[3] / "config" / "convention.yaml"
RELEASE = Release(
    pushed_by="designer-a", libraries=[LibraryVersion(project="frc-parts-library", version="v0004")]
)


def make_files() -> dict[str, str]:
    """Path inside the version's folder -> exact text."""
    extraction = Extraction.model_validate_json((HERE.parent / "robot.json").read_text(encoding="utf-8"))
    files = render(extraction, RELEASE, load_convention(CONVENTION))
    return {path: text for path, text in files.items() if path != EXTRACTION}


if __name__ == "__main__":
    shutil.rmtree(HERE / "parts", ignore_errors=True)
    for name, text in make_files().items():
        (HERE / name).parent.mkdir(exist_ok=True)
        (HERE / name).write_text(text, encoding="utf-8", newline="\n")
