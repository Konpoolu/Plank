"""Milestone 7: an invented mechanism moves as a hand calculation predicts, and a program drives the invented
robot's arm. Every expected number is worked out here from the inputs, not taken from a run."""

import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mujoco")

from plank.shared.extraction import Extraction  # noqa: E402
from plank.shared.schema import NotExtracted  # noqa: E402
from plank.sim.builder import GRAVITY, CannotBuild, build  # noqa: E402
from plank.sim.program import run  # noqa: E402
from plank.sim.runner import Simulation, Unstable  # noqa: E402
from plank.sim.settings import SimulationSettings  # noqa: E402

EXAMPLE = Path(__file__).parents[3] / "examples" / "sim-python" / "arm_to_angle.py"
NO_ROTATION = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def part(path, mass, centre_mm, inertia, **mass_more):
    xx, yy, zz = inertia
    return {
        "path": path, "kind": "part", "material": "Invented", "sha256": "0" * 64,
        "mass": {"mass_kg": mass, "overridden": False, "center_of_mass_mm": centre_mm,
                 "inertia_kg_mm2": {"xx": xx, "yy": yy, "zz": zz, "xy": 0, "yz": 0, "xz": 0}} | mass_more,
    }  # fmt: skip


def mechanism(mover, ratio=10.0, base_mass=5.0):
    """A top assembly with a fixed base and one part that a joint can move, and a motor MOVER with `ratio`."""
    top = {"path": "27ABC Robot/27ABC-000 Robot.iam", "kind": "assembly", "material": None,
           "sha256": "0" * 64,
           "mass": {"mass_kg": 1.0, "overridden": False, "center_of_mass_mm": (0, 0, 0),
                    "inertia_kg_mm2": {"xx": 1, "yy": 1, "zz": 1, "xy": 0, "yz": 0, "xz": 0}}}  # fmt: skip
    base = part("27ABC Robot/27ABC-100-001 Base.ipt", base_mass, (0, 0, -50), (100, 100, 100))
    return Extraction.model_validate(
        {
            "project": "demo", "version": "v0001", "extractor_version": "test", "inventor_build": "test",
            "manifest_sha256": "0" * 64,
            "top_assembly": top["path"], "documents": [top, base, mover],
            "occurrences": [
                {"path": ["Base:1"], "document": base["path"],
                 "transform": {"rotation": NO_ROTATION, "translation_mm": (0, 0, 0)}},
                {"path": ["Mover:1"], "document": mover["path"],
                 "transform": {"rotation": NO_ROTATION, "translation_mm": (0, 0, 0)}},
            ],
            "drives": {"motors": [{"name": "MOVER", "file": mover["path"], "port": 1, "motor": ["Mover:1"],
                                   "ratio": ratio, "ratio_source": "parameter", "ratio_from_gears": ratio}]},
        }
    )  # fmt: skip


def settings(joint, **more):
    values = {
        "project": "demo",
        "version": "v0001",
        "up": (0, 0, 1),
        "joints": [{"name": "j", "moves": ["Mover:1"]} | joint],
    }
    return SimulationSettings.model_validate(values | more)


MOTOR = {"MOVER": {"stall_torque_nm": 2.0, "free_speed_rpm": 6000}}
ROD = part("27ABC Robot/27ABC-100-002 Rod.ipt", 2.0, (0, 0, -300), (15000, 15000, 100))


def swing_period(simulation, seconds):
    """Time from the first to the last turning point, divided by the number of whole swings between."""
    turns, before, last = [], None, None
    while simulation.time < seconds:
        simulation.tick({})
        angle = simulation.joints()["j"]
        if before is not None and last is not None and (angle - last) * (last - before) < 0:
            turns.append(simulation.time)
        before, last = last, angle
    return (turns[-1] - turns[0]) / ((len(turns) - 1) / 2)


def test_a_pendulum_swings_with_the_period_of_a_hand_calculation():
    model = build(mechanism(ROD), settings({"kind": "hinge", "axis": (0, 1, 0), "start": 2}))
    m, d = 2.0, 0.3  # kg, m from the axis to the centre of mass
    pivot = 15000e-6 + m * d**2  # kg·m2: about the centre of mass plus m·d²
    expected = 2 * math.pi * math.sqrt(pivot / (m * GRAVITY * d))
    assert swing_period(Simulation(model), 6) == pytest.approx(expected, rel=0.005)


def test_a_motor_speeds_an_arm_up_as_a_hand_calculation_predicts():
    """The axis points up, so gravity does not turn it. J·ω' = ratio·T·(1 − ratio·ω/ω_free)."""
    spinner = part("27ABC Robot/27ABC-100-002 Disc.ipt", 2.0, (100, 0, 0), (1000, 1000, 2000))
    model = build(
        mechanism(spinner, ratio=10.0),
        settings({"kind": "hinge", "axis": (0, 0, 1), "motor": "MOVER"}, motors=MOTOR),
    )
    J = 2000e-6 + 2.0 * 0.1**2  # kg·m2
    free = 6000 * 2 * math.pi / 60  # rad/s
    tau = J * free / (10.0**2 * 2.0)
    simulation = Simulation(model)
    while simulation.time < tau - 1e-9:
        simulation.tick({"MOVER": 1.0})
    expected = free / 10 * (1 - math.exp(-simulation.time / tau)) * 60 / (2 * math.pi) * 10  # motor rpm
    assert simulation.motors()["MOVER"].velocity_rpm == pytest.approx(expected, rel=0.01)
    while simulation.time < 8 * tau:
        simulation.tick({"MOVER": 1.0})
    assert simulation.motors()["MOVER"].velocity_rpm == pytest.approx(6000, rel=0.001)


def test_a_limit_stops_a_strong_motor():
    """A light lift was held 82 mm past the end of its travel."""
    carriage = part("27ABC Robot/27ABC-100-002 Carriage.ipt", 1.0, (0, 0, 0), (100, 100, 100))
    joint = {"kind": "slide", "axis": (0, 0, 1), "motor": "MOVER", "mm_per_turn": 100, "start": 900,
             "limits": (0, 1000)}  # fmt: skip
    simulation = Simulation(build(mechanism(carriage, ratio=100.0), settings(joint, motors=MOTOR)))
    highest = 0
    for _ in range(100):
        simulation.tick({"MOVER": 1.0})
        highest = max(highest, simulation.joints()["j"])
    assert highest < 1010
    assert simulation.joints()["j"] == pytest.approx(1000, abs=1)


def test_a_joint_far_past_its_limit_stops_the_run():
    joint = {"kind": "slide", "axis": (0, 0, 1), "limits": (0, 1000)}
    simulation = Simulation(build(mechanism(ROD), settings(joint)))
    simulation.data.qpos[0] = 5  # metres: as if the numbers had run away without MuJoCo noticing
    with pytest.raises(Unstable, match="Joint j went far past its limits"):
        simulation.tick({})


def test_a_lift_holds_still_at_the_duty_its_weight_needs():
    carriage = part("27ABC Robot/27ABC-100-002 Carriage.ipt", 4.0, (0, 0, 0), (100, 100, 100))
    joint = {"kind": "slide", "axis": (0, 0, 1), "motor": "MOVER", "mm_per_turn": 100, "start": 500,
             "limits": (0, 1000)}  # fmt: skip
    model = build(mechanism(carriage, ratio=20.0), settings(joint, motors=MOTOR))
    # m·g = ratio·T·duty·2π / travel_per_turn, with the travel in metres
    hold = 4.0 * GRAVITY * 0.1 / (2 * math.pi * 20.0 * 2.0)
    simulation = Simulation(model)
    for _ in range(50):
        simulation.tick({"MOVER": hold})
    assert simulation.joints()["j"] == pytest.approx(500, abs=0.01)
    # Without the motor's help it sinks at the speed where the motor's braking carries the weight:
    # m·g = ratio·T·(ratio·ω/ω_free)·k with ω = v·k, and k = 2π / travel_per_turn
    k = 2 * math.pi / 0.1
    sinking = 4.0 * GRAVITY / (20.0**2 * 2.0 / (6000 * 2 * math.pi / 60) * k**2)  # m/s
    start = simulation.joints()["j"]
    for _ in range(50):
        simulation.tick({"MOVER": 0.0})
    assert (start - simulation.joints()["j"]) / 1000 == pytest.approx(sinking * 1.0, rel=0.01)


def test_a_measured_mass_scales_only_the_parts_on_the_scale():
    model = build(
        mechanism(ROD),
        settings({"kind": "hinge", "axis": (0, 1, 0)}, measured_mass_kg=10.0, not_on_scale=["Base:1"]),
    )
    assert model.total_mass_kg == pytest.approx(10.0)
    assert model.joints[0].mass_kg == pytest.approx(5.0)  # 10 kg less the base's 5 kg, which was not weighed
    assert any("multiplied by 2.5000" in note for note in model.notes)


@pytest.mark.parametrize(
    "change, expected",
    [
        ({"inertia_kg_mm2": {"not_extracted": "no material"}}, "has no inertia"),
        ({"mass_kg": {"not_extracted": "no material"}}, "has no mass"),
    ],
)
def test_a_missing_value_stops_the_build_and_names_the_part(change, expected):
    rod = part("27ABC Robot/27ABC-100-002 Rod.ipt", 2.0, (0, 0, -300), (15000, 15000, 100), **change)
    with pytest.raises(CannotBuild, match=expected) as error:
        build(mechanism(rod), settings({"kind": "hinge", "axis": (0, 1, 0)}))
    assert "Mover:1" in str(error.value)


def test_an_inertia_no_real_body_has_is_refused_with_the_parts_name():
    impossible = part("27ABC Robot/27ABC-100-002 Rod.ipt", 2.0, (0, 0, 0), (100, 100, 2000))
    with pytest.raises(CannotBuild, match="in 'Mover:1'"):
        build(mechanism(impossible), settings({"kind": "hinge", "axis": (0, 1, 0)}))


def test_a_joint_must_move_a_part_that_exists_and_a_motor_needs_a_ratio():
    with pytest.raises(CannotBuild, match="not a part in this version"):
        build(mechanism(ROD), settings({"kind": "hinge", "axis": (0, 1, 0), "moves": ["Gone:1"]}))
    extraction = mechanism(ROD)
    motors = extraction.drives.motors[0].model_copy(
        update={"ratio": NotExtracted(not_extracted="two motors")}
    )
    extraction = extraction.model_copy(
        update={"drives": extraction.drives.model_copy(update={"motors": [motors]})}
    )
    with pytest.raises(CannotBuild, match="no ratio for motor MOVER: two motors"):
        build(extraction, settings({"kind": "hinge", "axis": (0, 1, 0), "motor": "MOVER"}, motors=MOTOR))


# --- The team's program in charge ---


@pytest.fixture
def robot(fixtures):
    """The invented robot of tests/fixtures/extraction, with its arm on a hinge and its lift left out."""
    extraction = Extraction.model_validate_json((fixtures / "robot.json").read_text(encoding="utf-8"))
    joint = {"name": "arm", "kind": "hinge", "moves": ["27ABC-300 Arm:1"], "axis": (0, 1, 0), "motor": "ARM",
             "limits": (-30, 150)}  # fmt: skip
    motors = {"ARM": {"stall_torque_nm": 2.0, "free_speed_rpm": 6000}}
    values = {"project": extraction.project, "version": extraction.version, "up": (0, 0, 1),
              "joints": [joint],
              "leave_out": ["27ABC-400 Lift:1"], "motors": motors}  # fmt: skip
    return build(extraction, SimulationSettings.model_validate(values))


def test_the_example_program_drives_the_invented_robots_arm_to_an_angle(robot, tmp_path):
    result = run(Simulation(robot), [sys.executable, str(EXAMPLE), "45", "6"], 3.0, 60, tmp_path)
    assert result.problem is None, result.errors
    assert result.rows[-1]["arm"] == pytest.approx(45, abs=2)
    assert len(result.rows) == 151  # the start and 150 ticks of 20 ms


@pytest.mark.parametrize(
    "code, expected",
    [
        ("import time; time.sleep(30)", "did not answer within the time limit"),
        ("print('hello', flush=True)", "not an answer"),
        ('print(\'{"motors": {"ARM": NaN}}\', flush=True)', "not an answer"),
        ("pass", "ended before the simulation did"),
    ],
)
def test_a_program_that_misbehaves_is_stopped_and_the_reason_given(robot, tmp_path, code, expected):
    result = run(Simulation(robot), [sys.executable, "-c", code], 1.0, 2, tmp_path)
    assert expected in result.problem


def test_the_settings_and_the_example_in_the_docs_hold_the_arm(fixtures, tmp_path):
    """With its measured 6 kg the arm swung for ever, because the example hardly slowed it down."""
    from plank.sim.settings import load_settings

    docs = (EXAMPLE.parents[2] / "docs/simulation.md").read_text(encoding="utf-8")
    shown = docs.split("```yaml\n")[1].split("```")[0].replace("version: v0001", "version: v0013")
    (tmp_path / "simulation.yaml").write_text(shown, encoding="utf-8")
    extraction = Extraction.model_validate_json((fixtures / "robot.json").read_text(encoding="utf-8"))
    model = build(extraction, load_settings(tmp_path / "simulation.yaml"))
    result = run(Simulation(model), [sys.executable, str(EXAMPLE), "45", "6"], 5.0, 60, tmp_path)
    assert result.problem is None, result.errors
    assert all(abs(row["arm"] - 45) < 0.5 for row in result.rows[-50:])


SETTINGS = """\
project: demo
version: v0013
up: [0, 0, 1]
leave_out: ["27ABC-400 Lift:1"]
joints:
  - {name: arm, kind: hinge, moves: ["27ABC-300 Arm:1"], axis: [0, 1, 0], motor: ARM, limits: [-30, 150]}
motors:
  ARM: {stall_torque_nm: 2.0, free_speed_rpm: 6000}
"""


def test_the_command_writes_a_report_and_a_csv(fixtures, tmp_path, capsys):
    from plank.sim.__main__ import main

    (tmp_path / "simulation.yaml").write_text(SETTINGS, encoding="utf-8")
    out = tmp_path / "out"
    code = main(
        ["run", "--settings", str(tmp_path / "simulation.yaml"), "--extraction", str(fixtures / "robot.json"),
         "--seconds", "1", "--out", str(out), "--", sys.executable, str(EXAMPLE), "30", "6"]
    )  # fmt: skip
    assert code == 0, capsys.readouterr()
    report = (out / "report.txt").read_text(encoding="utf-8")
    assert "Simulation of demo v0013" in report and "not a measured weight" in report
    assert "ratio 6 from the CAD" in report and "No collision shapes" in report
    assert (out / "run.csv").read_text(encoding="utf-8").startswith("t,arm,duty ARM")


def test_the_command_names_what_is_missing(fixtures, tmp_path, capsys):
    from plank.sim.__main__ import main

    (tmp_path / "simulation.yaml").write_text(SETTINGS.replace('leave_out: ["27ABC-400 Lift:1"]\n', ""))
    code = main(
        ["run", "--settings", str(tmp_path / "simulation.yaml"), "--extraction", str(fixtures / "robot.json"),
         "--", sys.executable, "-c", "pass"]
    )  # fmt: skip
    assert code == 1 and "Example Bracket:1' could not be read" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("javac") is None, reason="no Java compiler on this computer")
def test_a_java_program_drives_the_arm_through_the_java_adapter(robot, tmp_path):
    java = EXAMPLE.parents[1] / "sim-java"
    built = tmp_path / "classes"
    command = [
        "javac",
        "--release",
        "8",
        "-d",
        str(built),
        str(java / "PlankSim.java"),
        str(java / "ArmToAngle.java"),
    ]
    compiled = subprocess.run(command, capture_output=True, text=True)
    assert compiled.returncode == 0, compiled.stderr
    result = run(Simulation(robot), ["java", "-cp", str(built), "ArmToAngle", "45", "6"], 3.0, 60, tmp_path)
    assert result.problem is None, result.errors
    assert result.rows[-1]["arm"] == pytest.approx(45, abs=2)


# --- Found in the bug hunt of 2026-12-21 --------------------------------------------------------------


def _run_code(code, tmp_path, seconds=0.1):
    simulation = Simulation(build(mechanism(ARM_PART), settings(ARM_JOINT, motors=ONE_MOTOR)))
    return run(simulation, [sys.executable, "-c", code], seconds, 20, tmp_path)


ARM_PART = part("27ABC Robot/27ABC-300-001 Arm.ipt", 2.0, (100, 0, 0), (500, 500, 500))
ARM_JOINT = {"name": "ARM", "kind": "hinge", "moves": ["Mover:1"], "axis": (0, 1, 0), "motor": "MOVER"}
ONE_MOTOR = {"MOVER": {"stall_torque_nm": 2.6, "free_speed_rpm": 5676}}


@pytest.mark.parametrize(
    "written",
    [
        r"b'\xff\xfe\n'",  # not UTF-8: the reading thread ended, and the run waited for the whole time limit
        r"""b'{"motors": {"MOVER": 1' + b'0' * 400 + b'}}\n'""",
        r"b'[' * 9000 + b'\n'",
    ],
)
def test_bytes_that_are_no_answer_are_named_at_once(tmp_path, written):
    code = f"import sys, time; sys.stdout.buffer.write({written}); sys.stdout.flush(); time.sleep(30)"
    assert "something that is not an answer" in _run_code(code, tmp_path).problem


def test_a_duty_for_a_motor_that_moves_nothing_is_reported(tmp_path):
    """A misspelled name gives the real motor 0, which looks like a mechanism that is too weak."""
    code = 'import sys\nfor line in sys.stdin: print(\'{"motors": {"MOVR": 1}}\', flush=True)'
    result = _run_code(code, tmp_path)
    assert result.problem is None and result.unknown == {"MOVR"}


@pytest.mark.parametrize("name", ["leave_out", "not_on_scale"])
def test_a_part_that_does_not_exist_cannot_be_left_out(name):
    """A misspelled path would change the mass of the model without a word."""
    with pytest.raises(CannotBuild, match="'Bse:1', which is not in this version"):
        build(mechanism(ARM_PART), settings(ARM_JOINT, motors=ONE_MOTOR, **{name: ["Bse:1"]}))


def test_joints_that_sit_inside_each_other_are_refused():
    """Working out their masses never ended."""
    wrist = {"name": "ONE", "kind": "hinge", "moves": ["A:1", "B:1/In:1"], "axis": (0, 1, 0)}
    arm = {"name": "TWO", "kind": "hinge", "moves": ["B:1", "A:1/In:1"], "axis": (0, 1, 0)}
    with pytest.raises(CannotBuild, match="ONE and TWO each sit inside the other"):
        build(mechanism(ARM_PART), settings(wrist, joints=[wrist, arm]))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"joints": [ARM_JOINT, ARM_JOINT | {"name": "OTHER"}]}, "motor MOVER moves two joints"),
        ({"joints": [ARM_JOINT | {"name": "t"}]}, "'t' is the column for the time"),
    ],
)
def test_settings_that_would_give_wrong_numbers_are_refused(change, expected):
    with pytest.raises(ValueError, match=expected):
        settings(ARM_JOINT, motors=ONE_MOTOR, **change)


def test_a_model_that_mujoco_starts_again_stops_the_run():
    """MuJoCo sets the time back to 0 for a wrong position or speed too, so the run would never end."""
    simulation = Simulation(build(mechanism(ARM_PART), settings(ARM_JOINT, motors=ONE_MOTOR)))
    simulation.data.qvel[0] = 1e300
    with pytest.raises(Unstable):
        simulation.tick({})


@pytest.mark.parametrize("wrong", ["yaml", "program", "server"])
def test_the_command_explains_what_it_cannot_use(fixtures, tmp_path, capsys, monkeypatch, wrong):
    from plank.sim.__main__ import main

    file = tmp_path / "simulation.yaml"
    file.write_text("a: [" if wrong == "yaml" else SETTINGS, encoding="utf-8")
    monkeypatch.setenv("PLANK_TOKEN", "x")
    where = (
        ["--server", "http://127.0.0.1:9"]
        if wrong == "server"
        else ["--extraction", str(fixtures / "robot.json")]
    )
    out = ["--out", str(tmp_path / "out")]
    program = "no-such-program" if wrong == "program" else "python"
    assert main(["run", "--settings", str(file), *where, *out, "--", program]) == 1
    said = {"yaml": "simulation.yaml", "program": "no-such-program", "server": "cannot be reached"}
    assert said[wrong] in capsys.readouterr().err
