"""The example programs state numbers of the invented robot. They must agree with what Plank says."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
CONSTANTS = ROOT / "examples/frc-java/src/main/java/frc/robot/Constants.java"
FTC = ROOT / "examples/ftc-java/TeamCode/src/main/java/org/firstinspires/ftc/teamcode/Constants.java"
CAD = ROOT / "tests/fixtures/extraction/expected/CAD.md"


def test_the_frc_example_has_the_arm_that_the_cache_shows():
    java = CONSTANTS.read_text(encoding="utf-8")
    port = int(re.search(r"kMotorCanId = (\d+);", java)[1])
    ratio = float(re.search(r"kGearRatio = ([\d.]+);", java)[1])
    assert f"| ARM | {port} | {ratio:g}:1, " in CAD.read_text(encoding="utf-8")


def test_the_lift_is_left_out_for_the_reason_that_the_cache_gives():
    java = CONSTANTS.read_text(encoding="utf-8")
    assert "LiftConstants" not in java
    reason = "there is no parameter 'MOTOR_LIFT_PORT'"
    assert reason in re.sub(r"\s*\n\s*// ", " ", java)
    assert f"| LIFT | not extracted: {reason} | 12:1 |" in CAD.read_text(encoding="utf-8")


def test_the_ftc_example_has_the_arm_that_the_cache_shows():
    java = FTC.read_text(encoding="utf-8")
    name = re.search(r'MOTOR_NAME = "(\w+)";', java)[1]
    ratio = float(re.search(r"GEAR_RATIO = ([\d.]+);", java)[1])
    assert re.search(rf"^\| {name.upper()} \| \d+ \| {ratio:g}:1, ", CAD.read_text(encoding="utf-8"), re.M)


def test_the_ftc_example_leaves_out_what_the_cache_does_not_have():
    java = re.sub(r"\s*\n\s*// ", " ", FTC.read_text(encoding="utf-8"))
    cad = CAD.read_text(encoding="utf-8")
    for reason in (
        "there is no parameter 'MOTOR_LIFT_PORT'",
        "Not given: no parameter in this CAD describes a wheel",
    ):
        assert reason in java and reason in cad
    assert "LiftConstants" not in java and "Pedro" in java


NEWER_THAN_JAVA_8 = re.compile(r"\bvar\s+\w+\s*=|\brecord\s+\w+\(|\"\"\"")  # var, records, text blocks


def test_the_ftc_example_stays_java_8():
    for source in (ROOT / "examples/ftc-java").rglob("*.java"):
        assert not NEWER_THAN_JAVA_8.search(source.read_text(encoding="utf-8")), source
