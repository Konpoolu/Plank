"""The Motors section: first the motors that have a name, then every motor in the CAD with its gears."""

from plank.server.cache.groups import group_table, parameters_by_name
from plank.server.cache.robot import Place, Robot, place_text
from plank.server.cache.text import (
    MESSAGE_LIMIT,
    escape,
    not_extracted,
    plain_number,
    quoted,
    ratio,
    shown,
    table,
)
from plank.shared.extraction import DriveTrain, NamedMotor, RatioSource, StepKind
from plank.shared.schema import NotExtracted

GROUP = "MOTOR"  # from the category "motor", which the contract in plank.shared.gears knows by this name
_KIND = {StepKind.GEARS: "", StepKind.CROSSED_GEARS: " (gears at a right angle)", StepKind.BELT: " (belt)"}
_NO_GEARBOX = "counted from the output of the motor's own gearbox, whose ratio is not included"
_SPEED = "Motor speed, from its file name"
# Never the speed after the gears: a library motor's speed is readable for an AI outside, so it would give
# away the ratio that redaction hides. The calculator works it out and hides it (docs/redaction.md)
_ABOUT_SPEED = (
    "The motor's speed is only what its file name says, usually without a load. Under load it is slower. For"
    " the speed after the gears, divide it by the ratio."
)


def motors_section(robot: Robot) -> list[str]:
    drives = robot.extraction.drives
    trains = {train.motor: train for train in drives.trains}
    named = sorted(drives.motors, key=lambda m: (m.name, m.file))
    return [
        "## Motors",
        "",
        "A gear ratio is motor turns per output turn. 60:1 means that the motor turns 60 times while the"
        " output turns once.",
        "",
        *_named_motors(robot, named, trains),
        *_other_parameters(robot, {motor.name for motor in named}),
        "### Every motor placed in the CAD",
        "",
        *_placed_motors(robot, named, trains),
    ]


# --- Motors with a name -------------------------------------------------------------------------------


def _named_motors(robot: Robot, named: list[NamedMotor], trains: dict[Place, DriveTrain]) -> list[str]:
    heading = ["### Named motors", ""]
    if not named:
        if GROUP not in robot.convention.groups:
            return []  # this company does not give motors a name
        return [*heading, "Not given: no parameter in this CAD names a motor, so no port is known.", ""]
    files = {document.path: robot.link(document) for document in robot.project_documents}
    rows = []
    for motor in named:
        train = None if isinstance(motor.motor, NotExtracted) else trains.get(motor.motor)
        rows.append(
            [
                escape(motor.name),
                shown(motor.port, _port),
                _named_ratio(motor, train),
                _ratio_source(motor, train),
                shown(motor.motor, place_text),
                files.get(motor.file) or escape(motor.file),
            ]
        )
    headings = ["Name", "Port", "Gear ratio", "Where the ratio comes from", "Motor", "Parameters are in"]
    return [*heading, *table(headings, rows)]


def _port(port: float | str) -> str:
    return quoted(port) if isinstance(port, str) else plain_number(port)


def _named_ratio(motor: NamedMotor, train: DriveTrain | None) -> str:
    """Says beside the number what it leaves out, because a reader may copy only this cell."""
    text = shown(motor.ratio, ratio)
    if motor.ratio_source is RatioSource.DISAGREES:
        return f"**unclear**: {text} by parameter, {shown(motor.ratio_from_gears, ratio)} by the gears"
    if motor.ratio_source in (RatioSource.GEARS, RatioSource.CONFIRMED):
        return f"{text}{_to_last_part(train)}"
    return text


def _to_last_part(train: DriveTrain | None) -> str:
    """The gears can lead further than the CAD shows, so a ratio from them names the part it is for."""
    if not train:
        return ""
    text = ", with no gears found"
    if train.steps:  # in quotes, because Inventor's "Gear:1" would look like a second ratio
        text = f", to the last driven part, named {quoted(train.steps[-1].driven[-1])}"
    return f"{text}; {_NO_GEARBOX}" if train.has_gearbox else text


def _ratio_source(motor: NamedMotor, train: DriveTrain | None) -> str:
    source = motor.ratio_source
    if source is None:
        return "no ratio"
    notes = [str(source)]
    if source is RatioSource.DISAGREES:
        notes = ["the parameter and the gears disagree, so ask a designer which one is right"]
    if source is RatioSource.PARAMETER and isinstance(motor.ratio_from_gears, NotExtracted):
        notes = [f"parameter. From the gears: {not_extracted(motor.ratio_from_gears)}"]
    if train and train.has_gearbox and source is RatioSource.PARAMETER:
        notes.append("the motor has its own gearbox, which the parameter must include")
        if not isinstance(motor.ratio_from_gears, NotExtracted):
            notes.append(
                f"the gears after it give {ratio(motor.ratio_from_gears)}, which is only a part of that"
            )
    if train and train.has_gearbox and source is RatioSource.DISAGREES:
        notes.append(f"the one by the gears is {_NO_GEARBOX}")
    if train and train.assumptions and source is not RatioSource.PARAMETER:
        notes.append("the gears need the assumptions in the next table")
    return "; ".join(notes)


def _other_parameters(robot: Robot, known: set[str]) -> list[str]:
    """Motor parameters that the table above does not show, so that no value is ever left out."""
    if GROUP not in robot.convention.groups:
        return []
    more_members = set(robot.convention.groups[GROUP]) - {"PORT", "RATIO"}
    if not more_members and set(parameters_by_name(robot, GROUP)) <= known:
        return []
    return ["### Motor parameters as typed", "", *group_table(robot, GROUP)]


# --- Every motor --------------------------------------------------------------------------------------


def _placed_motors(robot: Robot, named: list[NamedMotor], trains: dict[Place, DriveTrain]) -> list[str]:
    if not trains:
        if any(robot.category(d) == GROUP.lower() for d in robot.library_documents):
            return ["The robot does have motors: see Library parts. Their gears were not worked out.", ""]
        return ["None: Plank found no motor in the CAD.", ""]
    names: dict[Place, list[str]] = {}
    for motor in named:
        if not isinstance(motor.motor, NotExtracted):
            names.setdefault(motor.motor, []).append(escape(motor.name))
    speeds = {place: _speed_in_name(robot, place) for place in trains}
    with_speed = any(speeds.values())  # another library may never put speeds in names
    rows = [
        [
            place_text(place),
            ", ".join(names.get(place, ["no name"])),
            f"{ratio(train.ratio)}{_to_last_part(train)}"
            if not isinstance(train.ratio, NotExtracted)
            else not_extracted(train.ratio),
            _working(train),
            "; ".join(escape(text, MESSAGE_LIMIT) for text in train.assumptions) or "none",
            *([speeds[place] or "not in its name"] if with_speed else []),
        ]
        for place, train in sorted(trains.items())
    ]
    typed = " A ratio typed as a parameter is in the table of named motors." if named else ""
    return [
        f"Worked out only from the gears and belts in the CAD.{typed} 10T -> 60T means that a gear with 10"
        " teeth turns one with 60. A drive can continue after the last driven part in a way the CAD does not"
        " show; then the real output has another ratio.",
        *([_ABOUT_SPEED] if with_speed else []),
        "",
        *table(
            [
                "Motor",
                "Name",
                "Ratio from the gears",
                "Working",
                "Assumptions",
                *([_SPEED] if with_speed else []),
            ],
            rows,
        ),
    ]


def _speed_in_name(robot: Robot, place: Place) -> str:
    """The rpm that a motor's file name gives. Empty without one, or with two that differ."""
    document = robot.document_at(robot.placed[place]) if place in robot.placed else None
    found = robot.convention.facts_in_name(document.file_name).get("rpm", []) if document else []
    return f"{plain_number(found[0])} rpm at the motor's output shaft" if len(set(found)) == 1 else ""


def _working(train: DriveTrain) -> str:
    steps = ", ".join(f"{s.driving_teeth}T -> {s.driven_teeth}T{_KIND[s.kind]}" for s in train.steps)
    if isinstance(train.ratio, NotExtracted):
        return f"unfinished: {steps}, then unknown" if steps else "none"
    return f"{steps} = {ratio(train.ratio)}" if steps else "no gears found"
