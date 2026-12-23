"""Parts lists of assemblies, and the answers that code gives from them without the model."""

import pytest
from small_robots import LIBRARY, RELEASE, document, missing, placed, robot
from test_context_tools import Design

from plank.server.cache import render
from plank.server.context import agent, inventory
from plank.server.context.compare import compare
from plank.server.context.markdown import rows_of, top_of

TOP, ARM, WRIST, OTHER_ARM = (
    document(f"27ABC-{name}.iam") for name in ("000 Robot", "300 Arm", "310 Wrist", "320 Arm Mount")
)
PLATE, BRACKET = document("27ABC-300-001 Plate.ipt"), document("27ABC-310-001 Bracket.ipt")
MOTOR = document(f"{LIBRARY}/Electronics/Motors/Big Motor.iam")
ROTOR = document(f"{LIBRARY}/Electronics/Motors/Rotor.ipt")
WHEEL = document(f"{LIBRARY}/Wheels/Wheel.iam")
SCREW = document(f"{LIBRARY}/Screws/Screw.ipt")


def wrist(at):
    return [
        placed(at, WRIST),
        placed(f"{at} > Bracket:1", BRACKET),
        placed(f"{at} > Screw:1", SCREW),
        placed(f"{at} > Motor:1", MOTOR),
        placed(f"{at} > Motor:1 > Rotor:1", ROTOR),
    ]


READ = robot(
    TOP,
    [ARM, WRIST, OTHER_ARM, PLATE, BRACKET, MOTOR, ROTOR, WHEEL, SCREW],
    [
        placed("Arm:1", ARM),
        placed("Arm:1 > Plate:1", PLATE),
        placed("Arm:1 > Plate:2", PLATE),
        placed("Arm:1 > Screw:1", SCREW),
        placed("Arm:1 > Gone:1", missing("the file was not found")),
        placed("Arm:1 > Wheel:1", WHEEL),
        placed("Arm:1 > Wheel:1 > Screw:1", SCREW),
        *wrist("Arm:1 > Wrist:1"),
        *wrist("Arm:1 > Wrist:2"),
        placed("Mount:1", OTHER_ARM),
        placed("Mount:1 > Plate:1", PLATE),
    ],
)


@pytest.fixture
def files(convention):
    return render(READ, RELEASE, convention)


@pytest.fixture
def ask(files):
    rows = [row for path, text in files.items() if path.endswith(".md") for row in rows_of(path, text)]
    return lambda question: inventory.answer(rows, top_of(files["CAD.md"]), question)


def cells(files, name, section):
    return {r.cells[0]: r.cells[1:] for r in rows_of(name, files[f"parts/{name}.md"]) if r.section == section}


def test_every_file_has_one_row_with_its_quantities(files):
    assert cells(files, "27ABC-300 Arm", "Parts list") == {
        "27ABC-300-001 Plate.ipt": ("part", "-", "2", "2"),
        "27ABC-310 Wrist.iam": ("assembly", "-", "2", "2"),
        "27ABC-310-001 Bracket.ipt": ("part", "-", "0", "2"),
        "Big Motor.iam": ("library assembly", "motor", "0", "2"),
        "Screw.ipt": ("part", "-", "1", "3"),  # not the one inside the wheel
        "Wheel.iam": ("library assembly", "-", "1", "1"),
        "not extracted: the file was not found": ("not known", "-", "1", "1"),
    }


def test_totals_look_inside_library_assemblies_and_count_a_motor_once(files):
    assert cells(files, "27ABC-300 Arm", "Totals") == {
        "all parts": ("3", "10"),
        "files that could not be read": ("1", "1"),
        "motor": ("0", "2"),
    }
    assert "3 directly, 10 in all" in files["CAD.md"]


def test_a_part_has_no_parts_list(files):
    assert "Parts list" not in files["parts/27ABC-300-001 Plate.md"]


@pytest.mark.parametrize(
    "question, start",
    [
        ("How many motors are in the wrist?", "27ABC-310 Wrist has 1 motor."),
        ("How many motors does the 27ABC-300 Arm have?", "27ABC-300 Arm has 2 motors in all levels."),
        ("how many motors are in the arm mount", "27ABC-320 Arm Mount has 0 motors."),
        ("How many motors are there?", "27ABC-000 Robot has 2 motors in all levels"),
        ("How many parts are in the arm?", "27ABC-300 Arm has 10 parts in all levels, 3 of them"),
        (
            "How many plates are in the arm?",
            "In 27ABC-300 Arm, these names fit: 2 x 27ABC-300-001 Plate.ipt.",
        ),
    ],
)
def test_counts(ask, question, start):
    assert ask(question).text.startswith(start)


@pytest.mark.parametrize(
    "question, name, rows",
    [
        ("What is the BOM on the 27ABC-300 Arm?", "27ABC-300 Arm", 7),
        ("What parts are in the arm?", "27ABC-300 Arm", 7),
        ("Please give me the parts list of the wrist.", "27ABC-310 Wrist", 3),
        ("What's in the wrist?", "27ABC-310 Wrist", 3),
        ("List all the parts of the robot", "27ABC-000 Robot", 9),
        ("bill of materials", "27ABC-000 Robot", 9),
    ],
)
def test_lists(ask, question, name, rows):
    said = ask(question)
    assert said.found and said.text.startswith(f"{name} is made of") and len(said.rows) == rows


@pytest.mark.parametrize(
    "question",
    [
        "What parts in the arm are aluminum?",  # one word more than code understands
        "What is the BOM of the elevator?",
        "What is the arm plate made of?",
        "How many motors are in the arm and the wrist?",
        "How many motors are on port 5?",
        "How many gears are in the arm?",
        "How many teeth does the big gear have?",
        "How many plates are there?",  # CAD.md has the quantity of each file in the whole robot
        "How many teeth does the 60T gear of the 27ABC have?",  # two assemblies fit, but it asks for no part
        "What is the gear ratio of the arm?",
        "What is the mass of the wrist?",
    ],
)
def test_everything_else_goes_to_the_model(ask, question):
    assert ask(question) is None


def test_a_name_that_fits_two_assemblies_is_asked_back(ask):
    said = ask("What is in the 27ABC?")
    assert not said.found and "Several assemblies fit" in said.text and "27ABC-310 Wrist" in said.text


def test_a_version_without_parts_lists_says_so():
    said = inventory.answer([], "parts/27ABC-000 Robot.md", "What is the BOM of the arm?")
    assert not said.found and "read again" in said.text
    assert inventory.answer([], "", "How many motors are there?") is None


def test_new_parts_lists_are_not_changes_of_the_design(files):
    path = "parts/27ABC-300 Arm.md"
    new = rows_of(path, files[path])
    old = [row for row in new if row.section not in ("Parts list", "Totals")]
    assert compare(old, new) == ([], [])
    fewer = rows_of(path, files[path].replace("| part | - | 2 | 2 |", "| part | - | 1 | 1 |"))
    assert any("Directly inside: was 1, now 2" in line for line in compare(fewer, new)[0])


def test_the_agent_answers_without_the_model(settings, monkeypatch, convention):
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")

    def model(messages, form):
        raise AssertionError("the model was asked")

    said = agent.ask(lab.tools, model, "demo", "What is the BOM of the arm?")
    assert said.found and said.version == "v0001" and said.rows and said.headings[0] == "File"
