"""Writes the invented robot used by the tests: manifest.json and robot.json beside this file.

    python tests/fixtures/extraction/make_robot.py

Every name and number is made up. Each file's pretend content is its own path, so a test that needs real
bytes can create them and the hashes will match. Change the robot here, never in the JSON.

The robot has an arm driven 6:1 by a 10T pinion that sits where a 12T gear would. Its ratio is worked out by
the real code. It also has these faults:
a missing file, a part with no material, a lift motor with no port and a sensor with no parameters.
"""

import hashlib
from pathlib import Path

from plank.shared.convention import check_convention, load_convention
from plank.shared.extraction import (
    Axis,
    CadReading,
    Cylinder,
    Document,
    Extraction,
    Inertia,
    MassProperties,
    MissingFile,
    Occurrence,
    Parameter,
    Transform,
)
from plank.shared.gears import check_ratios, load_gear_words, work_out_drives
from plank.shared.manifest import LibraryVersion, Manifest, ManifestFile
from plank.shared.schema import NotExtracted, canonical_json

HERE = Path(__file__).parent
CONFIG = HERE.parents[2] / "config"

ROBOT = "27ABC Robot"
LIBRARY = "FRC Parts Library"
TOP = f"{ROBOT}/27ABC-000 Robot.iam"
ARM = f"{ROBOT}/27ABC-300/27ABC-300 Arm.iam"
PLATE = f"{ROBOT}/27ABC-300/27ABC-300-001 Arm Plate.ipt"
GEAR = f"{ROBOT}/27ABC-300/27ABC-300-002 Arm 60T Gear 20DP.ipt"
LIFT = f"{ROBOT}/27ABC-400/27ABC-400 Lift.iam"
CARRIAGE = f"{ROBOT}/27ABC-400/27ABC-400-001 Carriage.ipt"
MOTOR = f"{LIBRARY}/Electronics/Motors/Example Motor.ipt"
MOTOR_MOUNT = f"{LIBRARY}/Electronics/Motors/Example Motor Mount.ipt"
SENSOR = f"{LIBRARY}/Electronics/Sensors/Example Encoder.ipt"
PINION = f"{LIBRARY}/Gears/10T Steel Spur Gear (20DP, 12T CD).ipt"

UNUSED = f"{ROBOT}/27ABC-300/27ABC-300-001 Arm Plate V1.ipt"  # an old revision: stored, not extracted

UPRIGHT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def sha256(path: str) -> str:
    return hashlib.sha256(path.encode()).hexdigest()


def mass(kg: float, center=(0.0, 0.0, 0.0), inertia=None, overridden=False) -> MassProperties:
    xx, yy, zz = inertia or (kg * 100, kg * 100, kg * 100)
    return MassProperties(
        mass_kg=kg,
        overridden=overridden,
        center_of_mass_mm=center,
        inertia_kg_mm2=Inertia(xx=xx, yy=yy, zz=zz, xy=0.0, yz=0.0, xz=0.0),
    )


def part(path: str, material: str, mass_properties: MassProperties, **more) -> Document:
    return Document(
        path=path, kind="part", sha256=sha256(path), material=material, mass=mass_properties, **more
    )


def assembly(path: str, mass_properties: MassProperties, *parameters: Parameter) -> Document:
    return Document(
        path=path,
        kind="assembly",
        sha256=sha256(path),
        material=None,
        mass=mass_properties,
        parameters=list(parameters),
    )


def number(name: str, value: float) -> Parameter:
    return Parameter(name=name, expression=f"{value:g} ul", unit="ul", kind="none", value=value)


def placed(*path: str, document: str | NotExtracted, at=(0.0, 0.0, 0.0)) -> Occurrence:
    return Occurrence(path=path, document=document, transform=Transform(rotation=UPRIGHT, translation_mm=at))


def make_reading() -> CadReading:
    arm, lift = "27ABC-300 Arm:1", "27ABC-400 Lift:1"
    gear_axis = Axis(
        point_mm=(0.0, 0.0, 0.0),
        direction=(0.0, 0.0, 1.0),
        start_mm=0.0,
        end_mm=12.7,
        cylinders=[Cylinder(radius_mm=4.0, area_mm2=319.2, hole=True)],
    )
    # Its shaft goes through the pinion, which is 60 mm further along
    motor_axis = Axis(
        point_mm=(0.0, 0.0, 0.0),
        direction=(0.0, 0.0, 1.0),
        start_mm=0.0,
        end_mm=72.7,
        cylinders=[Cylinder(radius_mm=30.0, area_mm2=10367.3, hole=False)],
    )
    missing = NotExtracted(not_extracted="file not found: Example Bracket.ipt")
    return CadReading(
        top_assembly=TOP,
        documents=[
            assembly(
                TOP,
                mass(6.5, center=(120.0, 0.0, 85.0), inertia=(90000.0, 120000.0, 70000.0)),
                Parameter(
                    name="MEASURED_MASS", expression="16 lbmass", unit="lbmass", kind="mass", value=7.25748
                ),
                Parameter(
                    name="MEASURED_MASS_EXCLUDES", expression="none", unit="Text", kind="text", value="none"
                ),
            ),
            assembly(ARM, mass(3.0), number("MOTOR_ARM_PORT", 5.0)),
            part(
                PLATE,
                "Aluminum 6061",
                mass(1.2, center=(100.0, 25.0, 3.0), inertia=(260.0, 4100.0, 4300.0)),
                parameters=[
                    Parameter(
                        name="MOUNT_CAMERA_X", expression="4 in", unit="in", kind="length", value=101.6
                    ),
                    Parameter(name="MOUNT_CAMERA_Y", expression="0 in", unit="in", kind="length", value=0.0),
                    Parameter(
                        name="MOUNT_CAMERA_Z", expression="10 in", unit="in", kind="length", value=254.0
                    ),
                ],
                properties={"Part Number": "27ABC-300-001"},
            ),
            part(
                GEAR,
                "Aluminum 7075",
                mass(0.4),
                axes=[gear_axis],
            ),
            assembly(LIFT, mass(2.5), number("MOTOR_LIFT_RATIO", 12.0)),
            part(CARRIAGE, "Generic", mass(0.9)),
            part(MOTOR, "Steel", mass(0.5, overridden=True), axes=[motor_axis]),
            part(MOTOR_MOUNT, "Aluminum 6061", mass(0.1)),
            part(SENSOR, "ABS Plastic", mass(0.05)),
            part(
                PINION,
                "Steel",
                mass(0.05),
                axes=[gear_axis],
            ),
        ],
        occurrences=[
            placed(arm, document=ARM),
            placed(arm, "27ABC-300-001 Arm Plate:1", document=PLATE),
            placed(arm, "27ABC-300-002 Arm 60T Gear 20DP:1", document=GEAR),
            # (12 + 60) / (2 x 20) = 1.8 in = 45.72 mm from the gear
            placed(arm, "10T Steel Spur Gear:1", document=PINION, at=(45.72, 0.0, 0.0)),
            placed(arm, "Example Motor:1", document=MOTOR, at=(45.72, 0.0, -60.0)),
            placed(arm, "Example Motor Mount:1", document=MOTOR_MOUNT, at=(45.72, 0.0, -5.0)),
            placed(arm, "Example Encoder:1", document=SENSOR, at=(0.0, 0.0, 30.0)),
            placed(lift, document=LIFT, at=(300.0, 0.0, 0.0)),
            placed(lift, "27ABC-400-001 Carriage:1", document=CARRIAGE, at=(300.0, 0.0, 200.0)),
            placed(lift, "Example Motor:1", document=MOTOR, at=(300.0, 50.0, 0.0)),
            placed(lift, "Example Bracket:1", document=missing, at=(300.0, 0.0, 20.0)),
        ],
        missing_files=[MissingFile(name="Example Bracket.ipt", placements=1)],
    )


def make_manifest(reading: CadReading) -> Manifest:
    paths = [d.path for d in reading.documents if reading.in_project(d)] + [UNUSED]
    return Manifest(
        project="demo",
        folder=ROBOT,
        base_version="v0012",
        top_assembly=TOP.removeprefix(f"{ROBOT}/"),
        libraries=[LibraryVersion(project="frc-parts-library", version="v0004")],
        files=[
            ManifestFile(path=path.removeprefix(f"{ROBOT}/"), size=len(path.encode()), sha256=sha256(path))
            for path in paths
        ],
    )


def make_files() -> dict[str, str]:
    """File name -> exact text."""
    reading = make_reading()
    manifest = make_manifest(reading)
    convention = load_convention(CONFIG / "convention.yaml")
    gear_words = load_gear_words(CONFIG / "gears.yaml")
    drives = work_out_drives(reading, convention, gear_words)
    extraction = Extraction(
        top_assembly=reading.top_assembly,
        documents=reading.documents,
        occurrences=reading.occurrences,
        missing_files=reading.missing_files,
        project="demo",
        version="v0013",
        manifest_sha256=manifest.sha256(),
        extractor_version="0.0.0-fixture",
        inventor_build="fake",
        drives=drives,
        violations=[
            *check_convention(reading, convention),
            *check_ratios(reading, drives, convention, gear_words),
        ],
    )
    return {"manifest.json": canonical_json(manifest), "robot.json": canonical_json(extraction)}


if __name__ == "__main__":
    for name, text in make_files().items():
        (HERE / name).write_text(text, encoding="utf-8", newline="\n")
