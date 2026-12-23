"""The invented robot of the tests with more on it: similar motor names, sensors, limits and a wheel."""

import json
from pathlib import Path

from plank.server.cache.render import Release, render
from plank.server.context.compare import compare
from plank.server.context.markdown import notes_of, rows_of, top_of
from plank.server.context.tools import Facts
from plank.shared.convention import load_convention
from plank.shared.extraction import Extraction

ROOT = Path(__file__).parents[2]
ROBOT = ROOT / "tests/fixtures/extraction/robot.json"
TOP, ARM, LIFT = "27ABC-000 Robot.iam", "27ABC-300 Arm.iam", "27ABC-400 Lift.iam"

MOTORS = {  # name: CAN ID, ratio
    "FRONT_LEFT_DRIVE": (1, 6.75),
    "FRONT_LEFT_STEER": (2, 21.43),
    "FRONT_RIGHT_DRIVE": (3, 6.75),
    "FRONT_RIGHT_STEER": (4, 21.43),
    "REAR_DRIVE": (7, 8.14),
    "INTAKE": (9, 3),
    "SHOOTER_LEFT": (10, 1.5),
    "SHOOTER_RIGHT": (11, 1.5),
    "CLIMBER": (14, 45),
}
OLD_SHOOTER = 2


def parameter(name: str, value: float, kind="none", unit="ul", typed: str = "") -> dict:
    return {
        "name": name,
        "value": value,
        "kind": kind,
        "unit": unit,
        "expression": typed or f"{value} {unit}",
    }


def extraction(old: bool) -> Extraction:
    robot = json.loads(ROBOT.read_text(encoding="utf-8")) | {"version": "v0012" if old else "v0013"}
    files = {document["path"].rsplit("/", 1)[-1]: document for document in robot["documents"]}
    top = files[TOP]["parameters"]
    for name, (port, ratio) in MOTORS.items():
        ratio = OLD_SHOOTER if old and name.startswith("SHOOTER") else ratio
        top += [parameter(f"MOTOR_{name}_PORT", port), parameter(f"MOTOR_{name}_RATIO", ratio)]
        unplaced = {"not_extracted": "no motor of this name could be matched with a placed one"}
        robot["drives"]["motors"].append(
            {
                "file": files[TOP]["path"],
                "motor": unplaced,
                "name": name,
                "port": float(port),
                "ratio": float(ratio),
                "ratio_from_gears": unplaced,
                "ratio_source": "parameter",
            }
        )
    top.append(parameter("WHEEL_DRIVE_DIAMETER", 101.6, "length", "in", "4 in"))
    top.append(parameter("SENSOR_INTAKE_BEAM_PORT", 2))
    files[ARM]["parameters"] += [
        parameter("SENSOR_ARM_ENCODER_PORT", 20),
        parameter("LIMIT_ARM_MIN", -10, "angle", "deg"),
        parameter("LIMIT_ARM_MAX", 90 if old else 95, "angle", "deg"),
    ]
    files[LIFT]["parameters"] += [
        parameter("LIMIT_LIFT_MIN", 0, "length", "mm"),
        parameter("LIMIT_LIFT_MAX", 1219.2, "length", "in", "48 in"),
    ]
    return Extraction.model_validate(robot)


def rows(files: dict[str, str]) -> list:
    """As `ContextTools` reads them."""
    found = [row for path, text in files.items() if path.endswith(".md") for row in rows_of(path, text)]
    kept = [row for row in found if not (row.file == "CAD.md" and row.section.startswith("Violations"))]
    return kept + notes_of("CAD.md", files["CAD.md"])


class CacheFiles:
    """Stands in for the context tools: the same facts, without a server."""

    def __init__(self, new: dict[str, str], old: dict[str, str] | None = None, versions=("v0013", "v0012")):
        self.new, self.old, self.versions = new, old, versions

    def facts(self, project: str, changes: bool = False) -> Facts:
        new, lines = rows(self.new), []
        if changes and self.old:
            lines, _ = compare(rows(self.old), new)
        return Facts(
            self.versions[0], "", new, lines, self.versions[1] if lines else "", top_of(self.new["CAD.md"])
        )


def eval_robot() -> CacheFiles:
    convention = load_convention(ROOT / "config/convention.yaml")
    release = Release(pushed_by="Dev", libraries=[])
    return CacheFiles(*(render(extraction(old), release, convention) for old in (False, True)))


def folder(path: Path) -> CacheFiles:
    """A cache that was copied from a server."""
    return CacheFiles(
        {f.relative_to(path).as_posix(): f.read_text(encoding="utf-8") for f in path.rglob("*.md")}
    )
