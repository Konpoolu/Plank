"""Plank's own agent with a scripted model: whatever a model says, no unchecked number may be shown."""

import json

import pytest
from test_context_tools import Design, faster_arm

from plank.server.context import agent
from plank.server.context.checks import adds_masses, made_up_input, numbers_in, problem_with, wrong_circle
from plank.server.context.evidence import Fact, choose
from plank.server.context.markdown import Row
from plank.server.context.search import has_word, tokens_of

ARM = Fact(
    "CAD.md > Motors > Named motors",
    "Name: ARM; Port: 5; Gear ratio: 6:1; Where the ratio comes from: worked out from gears",
)
LIFT = Fact("CAD.md > Motors > Named motors", "Name: LIFT; Port: 9; Gear ratio: 12:1")
PLATE = Fact(
    "CAD.md > Parts > Assembly 300: Arm", "File: 27ABC-300-001 Arm Plate.ipt; Quantity: 2; Mass: 1.200 kg"
)
FACTS = [ARM, LIFT, PLATE]


def check(answer, cited, question, results=()):
    return problem_with(answer, list(cited), list(results), question, FACTS)


@pytest.mark.parametrize(
    "answer, cited, question",
    [
        ("The arm's ratio is 6:1.", [ARM], "What is the gear ratio of the arm?"),
        ("ARM is on port 5 and LIFT on port 9.", [ARM, LIFT], "Ports of arm and lift?"),
        ("The arm plate weighs 1.2 kg.", [PLATE], "How heavy is the arm plate?"),
        ("There are 2 arm plates.", [PLATE], "How many arm plates are there?"),
        ("27ABC-300-001 Arm Plate.ipt weighs 1.200 kg.", [PLATE], "What is the mass of the arm plate?"),
    ],
)
def test_right_answers_pass(answer, cited, question):
    assert check(answer, cited, question) is None


@pytest.mark.parametrize(
    "answer, cited, question, why",
    [
        ("The arm's ratio is 8:1.", [ARM], "What is the ratio of the arm?", "not in the facts"),
        ("The arm's ratio is 12:1.", [ARM], "What is the ratio of the arm?", "is in fact 2"),
        ("The arm's ratio is 5:1.", [ARM], "What is the ratio of the arm?", "is not a ratio"),
        ("It is 12:1.", [LIFT], "What is the ratio of the arm?", "about 'arm'"),
        ("The arm plate weighs 1.2 lb.", [PLATE], "Mass of the arm plate?", "not in the facts"),
        ("The arm plate weighs 1.2.", [PLATE], "Mass of the arm plate?", "not in the facts"),
        ("The arm's ratio is six to one.", [ARM], "What is the ratio of the arm?", "in digits"),
        ("Yes, it is 8:1.", [ARM], "Is the ratio of the arm 8:1?", "only in the question"),
        ("There are 5 motors.", [ARM], "How many motors are there?", "Do not count"),
        ("The arm's ratio is 6:1.", [], "What is the ratio of the arm?", "no fact"),
        ("The arm plate is 27ABC-999.", [PLATE], "Which file is the arm plate?", "27abc-999"),
    ],
)
def test_wrong_answers_do_not(answer, cited, question, why):
    assert why in check(answer, cited, question)


def test_numbers_with_their_units():
    assert numbers_in("6:1 and -3.50 mm, (1, 2.5) kg at 1,000 rpm") == {
        (6, ""), (1, ""), (-3.5, "mm"), (1, "kg"), (2.5, "kg"), (1000, "rpm"),
    }  # fmt: skip
    assert numbers_in("27ABC-300 v0003 Arm2") == set()


def test_a_calculation_uses_only_given_values():
    assert made_up_input("6000 rpm / 6", [ARM], [], "How fast at 6000 rpm?") is None
    assert made_up_input("5676 rpm / 6", [ARM], [], "How fast is the arm?") == "5676 rpm"


@pytest.mark.parametrize(
    "expression, problem",
    [
        ("2 * pi * 101.600 mm", "is a diameter"),
        ("101.6 mm * pi * 2", "is a diameter"),
        ("pi * 101.6 mm ^ 2", "is a diameter"),
        ("pi * 101.6 mm", None),
        ("2 * pi * 101.6 mm / 2", None),
        ("2 * pi * (101.6 mm * 0.5)", None),
        ("pi * 101.6 mm ^ 2 / 4", None),
        ("pi * 20 mm", "is a radius"),
        ("2 * pi * 20 mm", None),
        ("pi * 20 mm ^ 2", None),
        ("6000 rpm / 6 * 2 * pi * 101.6 mm / 1 rev", "is a diameter"),
        ("6000 rpm / 6 * pi * 101.6 mm / 1 rev", None),
        ("2 * 101.6 mm", None),  # no circle
        ("2 * pi * 6", None),  # neither
    ],
)
def test_a_diameter_is_not_taken_for_a_radius(expression, problem):
    wheel = Fact("CAD.md > Wheels", "Name: DRIVE; DIAMETER: 101.600 mm")
    drum = Fact("Drum.md > Parameters", "Name: DrumRadius; Value: 20.000 mm")
    said = wrong_circle(expression, [wheel, drum, ARM])
    assert problem in said if problem else said is None
    assert wrong_circle(expression, [wheel, drum, ARM], "How far does it go in 2 turns of the wheel?") is None


def test_masses_of_the_parts_it_happens_to_see_are_not_added_up():
    assert "Never add up" in adds_masses("0 kg + 20.5 kg + 1.5 kg", "How heavy are the bumpers?")
    assert adds_masses("1.2 kg + 0.9 kg", "What do the arm plate and the carriage weigh together?") is None
    assert adds_masses("4 * 1.2 kg", "What do 4 arm plates weigh?") is None


# --- The whole agent ----------------------------------------------------------------------------------


@pytest.fixture
def lab(settings, monkeypatch, convention):
    lab = Design(settings, monkeypatch, convention)
    lab.publish("v0001")
    return lab


def says(do, text="", facts=(), unit=""):
    return json.dumps({"do": do, "text": text, "facts": list(facts), "unit": unit})


class Scripted:
    """Answers with the given replies. A function gets the conversation so far."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, messages, form):
        self.seen.append(messages[-1]["content"])
        reply = self.replies.pop(0)
        return reply(messages) if callable(reply) else reply


def number_of(start, text):
    """The number of the fact that holds this text."""
    line = next(line for line in start.splitlines() if line.startswith("[") and text in line)
    return int(line[1 : line.index("]")])


def cites(text, answer):
    return lambda messages: says("answer", answer, [number_of(messages[1]["content"], text)])


def ask(lab, question, *replies):
    model = Scripted(*replies)
    return agent.ask(lab.tools, model, "demo", question), model


def test_a_right_answer_has_its_place_and_version(lab):
    answer, model = ask(lab, "Ratio of the arm?", cites("Name: ARM; Port: 5", "The arm's ratio is 6:1."))
    assert answer.found and answer.version == "v0001" and not answer.rejected
    assert [fact.place for fact in answer.facts] == ["CAD.md > Motors > Named motors"]


def test_inventors_sign_for_no_unit_is_left_out(lab):
    answer, _ = ask(lab, "Port of the arm?", cites("Name: ARM; Port: 5", "The arm is on port 5 ul."))
    assert answer.found and answer.text == "The arm is on port 5."


def test_a_wrong_value_gets_one_more_try_and_is_then_not_shown(lab):
    wrong = cites("Name: ARM; Port: 5", "The arm's ratio is 7:1.")
    answer, model = ask(
        lab, "Ratio of the arm?", wrong, cites("Name: ARM; Port: 5", "It is 6:1 for the arm.")
    )
    assert answer.found and answer.text == "It is 6:1 for the arm." and "Not accepted" in model.seen[1]
    answer, _ = ask(lab, "Ratio of the arm?", wrong, wrong)
    assert not answer.found and "7" not in answer.text and "not in cache" in answer.text


def test_what_the_model_gives_as_a_reason_is_not_shown(lab):
    answer, _ = ask(lab, "Port of the shooter?", says("not_in_cache", "Try port 42 of the shooter."))
    assert not answer.found and "42" not in answer.text and "shooter" in answer.text


def test_a_value_that_could_not_be_read_is_no_answer(lab):
    cited = cites("Name: LIFT", "The lift's port is not extracted.")
    answer, _ = ask(lab, "Port of the lift?", cited)
    assert not answer.found and "there is no parameter" in answer.facts[0].text


@pytest.mark.parametrize(
    "text, unknown",
    [
        (
            "The calculated mass is 12.5 kg, but unreliable: V1.1 has none. A measured mass is not given.",
            False,
        ),
        ("The mass is 12.5 kg; what it weighs is unknown.", False),
        ("It is not extracted: the power could only be followed to a 42T pulley.", True),
        ("The arm has a motor. Its port is not given. The lift has port 9.", True),
    ],
)
def test_a_remark_that_something_else_is_unknown_keeps_the_value(text, unknown):
    """Found on a real robot: the right total mass was thrown away (2026-12-21)."""
    assert agent._says_unknown(text) is unknown


def test_where_a_part_is(lab):
    answer, model = ask(lab, "Where is the arm plate?", cites("Arm Plate", "There."))
    facts = model.seen[0]
    assert (
        "parts/27ABC-300-001 Arm Plate.md > Placements" in facts
        and "Position in the top assembly: (" in facts
    )
    assert "nowhere in the CAD" not in facts and "Rotation" not in facts
    _, model = ask(lab, "Where is the plate?", says("not_in_cache"))  # which one?
    assert "Placements" not in model.seen[0]


def test_where_a_library_part_is(lab):
    _, model = ask(lab, "Where is the example encoder?", cites("Example Encoder:1", "There."))
    facts = model.seen[0]
    assert "library-places.md > Placements" in facts
    assert "Example Encoder:1; Position in the top assembly: (0.000, 0.000, 30.000) mm" in facts


def test_plank_calculates_and_not_the_model(lab):
    answer, model = ask(
        lab,
        "How fast does the arm turn when its motor runs at 6000 rpm?",
        says("calculate", "5000 rpm / 6", unit="rpm"),
        says("calculate", "6000 rpm / 6", unit="rpm"),
        cites("Name: ARM; Port: 5", "The arm turns at 1000 rpm."),
    )
    assert "neither in the facts nor in the question" in model.seen[1]
    assert answer.found and answer.calculations == ["6000 rpm / 6 = 1000 rpm"]


def test_it_can_look_for_something_else(lab):
    def found_later(messages):
        return says("answer", "CAMERA is at X 101.600 mm.", [number_of(messages[-1]["content"], "CAMERA")])

    answer, _ = ask(lab, "Tell me about the plate", says("search", "camera mount"), found_later)
    assert answer.found, answer.rejected


def test_what_the_newest_push_changed(lab):
    lab.push(note="faster arm")
    lab.publish("v0002", faster_arm)
    told = "The arm's ratio changed from 6:1 to 4.8:1."
    answer, _ = ask(lab, "What changed in the newest push?", cites("was 6:1", told))
    assert (
        answer.found and answer.version == "v0002" and "Changed from v0001 to v0002" in answer.facts[0].text
    )


@pytest.mark.parametrize("reply", ["", "{", "[]", '{"do": "answer"}', says("dance"), "[" * 5000])
def test_nonsense_from_the_model_is_never_shown(lab, reply):
    answer, model = ask(lab, "Ratio of the arm?", *[reply] * agent.TURNS)
    assert not answer.found


def test_the_facts_stay_few_and_the_best_are_first(lab):
    rows = lab.tools.facts("demo").rows
    facts, unknown = choose(rows * 40, "What is the gear ratio of the arm on the turret?")
    assert "ARM" in facts[0].text and len(facts) <= 10 and unknown == ["turret"]


def test_the_words_inside_a_name_are_found():
    """On a real robot 37 of 39 such parameters could not be found in plain words."""
    for name in ("DriveWheelDiameter", "driveWheelDia", "DRIVE_WHEEL_DIAMETER", "Drive2WheelDia"):
        assert all(has_word(tokens_of(name), word) for word in ("wheel", "diameter")), name
    assert "drivewheeldiameter" in tokens_of("DriveWheelDiameter")  # the whole name too
    assert tokens_of("CANPort") == {"canport", "can", "port"}
    assert tokens_of("27ABC-300 McMASTER") == {"27abc", "300", "mcmaster", "mc", "master"}


def test_a_short_word_does_not_find_a_longer_one(lab):
    """On a real robot without an arm, "arm" found an armor plate, so the page did not say so."""
    plate = Row("CAD.md", "Parts", ("File", "Mass (kg)"), ("Armor Plate.ipt", "0.250"))
    motor = Row("CAD.md", "Motors", ("Motor", "Ratio from the gears"), ("Drivetrain", "1:1"))
    _, unknown = choose([plate, motor], "What is the gear ratio of the arm?")
    assert unknown == ["arm"]


@pytest.mark.parametrize(
    "word, text, found",
    [
        ("arm", "Armor Plate", False),
        ("arm", "two arms", True),
        ("arm", "MOTOR_ARM_PORT", True),
        ("arm", "ARM2", True),
        ("min", "Minotaur", False),
        ("rev", "Intake REV2", True),
        ("cam", "CAMERA mount", True),
        ("dia", "Diameter", True),
        ("steer", "Steering", True),
        ("gear", "gearbox", True),
        ("center", "Centre of mass", True),
        ("centre", "center_distance", True),
        ("5", "50", False),
    ],
)
def test_what_a_word_finds(word, text, found):
    assert has_word(tokens_of(text), word) is found


def test_the_s_of_a_name_is_no_word():
    assert check("The arm's ratio is 6:1.", [ARM], "Did the arm's ratio change?") is None
