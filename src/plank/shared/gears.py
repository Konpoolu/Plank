"""Works out gear ratios from an assembly that has already been read. Ordinary arithmetic: no Inventor, no AI.

How it works, and when it must say "not worked out": docs/gear-ratios.md. The host runs this once and stores
the result in extraction.json, so that CAD.md, the simulation and the violations all use the same answer.
"""

import math
import re
from collections import defaultdict
from enum import StrEnum
from pathlib import Path
from typing import Literal

from plank.shared.convention import (
    Convention,
    ParameterRule,
    category_of,
    comparable,
    split_parameter,
    value_problem,
)
from plank.shared.extraction import (
    CadReading,
    Document,
    DocumentKind,
    Drives,
    DriveTrain,
    NamedMotor,
    Parameter,
    Place,
    RatioSource,
    Violation,
)
from plank.shared.paths import stem_of
from plank.shared.schema import NotExtracted, Schema
from plank.shared.units import UnitKind

# --- config/gears.yaml --------------------------------------------------------------------------------


class NameRule(Schema):
    names: re.Pattern[str]
    exclude: re.Pattern[str] | None = None

    def fits(self, name: str) -> bool:
        return bool(self.names.search(name)) and not (self.exclude and self.exclude.search(name))


class BeltParameters(Schema):
    pulley_teeth: tuple[str, str]
    belt_teeth: str
    tooth_pitch: str


class MotorParameters(Schema):
    category: str
    group: str
    port: str
    ratio: str

    def full_name(self, name: str, member: str) -> str:
        return f"{self.group}_{name}_{member}"


class GearWords(Schema):
    """Explained in config/gears.yaml."""

    version: Literal[1]
    gear: NameRule
    crossed_gear: NameRule
    shaft: NameRule
    bearing: NameRule
    pulley: NameRule
    belt: NameRule
    belt_parameters: BeltParameters
    motor_parameters: MotorParameters
    motor_with_gearbox: re.Pattern[str]


def load_gear_words(path: Path) -> GearWords:
    import yaml

    return GearWords.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class Role(StrEnum):
    """Why a part matters for ratios. The reader looks for the axis of exactly these."""

    MOTOR = "motor"
    GEAR = "gear"
    CROSSED_GEAR = "crossed gear"
    SHAFT = "shaft"
    BEARING = "bearing"
    PULLEY = "pulley"
    BELT = "belt"


def role_of(path: str, model_state: str | None, convention: Convention, words: GearWords) -> Role | None:
    """What a file is, by its folder and name. None for everything that does not turn."""
    if category_of(path, convention) == words.motor_parameters.category:
        return Role.MOTOR
    name = f"{stem_of(path)} {model_state or ''}"
    if words.gear.fits(name) or words.crossed_gear.fits(name):
        return Role.CROSSED_GEAR if words.crossed_gear.fits(name) else Role.GEAR
    for role in (Role.PULLEY, Role.BELT, Role.BEARING, Role.SHAFT):
        if getattr(words, role.value).fits(name):
            return role
    return None


# --- The calculation ----------------------------------------------------------------------------------

SAME_RATIO = 0.005  # relative. People round 5.903 to 5.9; one tooth on a 100T gear already makes 1%


def work_out_drives(reading: CadReading, convention: Convention, words: GearWords) -> Drives:
    """Find the meshes, follow them from every motor and match motors with their parameters."""
    from plank.shared.gear_trains import Machine  # here, because that module needs the roles above

    machine = Machine(reading, convention, words)
    trains = [machine.train(motor) for motor in machine.motors]
    meshes = [mesh.step(min(mesh.a, mesh.b, key=lambda piece: piece.place)) for mesh in machine.meshes]
    return Drives(trains=trains, motors=_name_motors(reading, convention, words, trains), meshes=meshes)


def check_ratios(
    reading: CadReading, drives: Drives, convention: Convention, words: GearWords
) -> list[Violation]:
    """Ratio parameters that the gears contradict, and belts whose name contradicts their parameters."""
    found = []
    with_gearbox = {train.motor for train in drives.trains if train.has_gearbox}
    for motor in drives.motors:
        if motor.ratio_source is RatioSource.DISAGREES:
            parameter = words.motor_parameters.full_name(motor.name, words.motor_parameters.ratio)
            message = (
                f"parameter '{parameter}' is {motor.ratio:.4g}, "
                f"but the gears give {motor.ratio_from_gears:.4g}"
            )
            if motor.motor in with_gearbox:
                message += " after the motor's own gearbox, and the whole ratio cannot be smaller than that"
            found.append(Violation(rule="ratio-mismatch", file=motor.file, message=message))
    found += _check_belt_names(reading, convention, words)
    unique = {(v.rule, v.file or "", v.message): v for v in found}  # a file in two model states counts once
    return [unique[key] for key in sorted(unique)]


def _check_belt_names(reading: CadReading, convention: Convention, words: GearWords):
    parameter = words.belt_parameters.belt_teeth
    for document in reading.documents:
        if role_of(document.path, document.model_state, convention, words) is not Role.BELT:
            continue
        inside = whole_number(document, parameter)
        named = convention.facts_in_name(stem_of(document.path)).get("teeth", [])
        if inside and named and inside not in named:
            counts = " and ".join(f"{count:g}" for count in named)
            message = f"its name says {counts} teeth, but its parameter '{parameter}' is {inside}"
            yield Violation(rule="name-mismatch", file=document.path, message=message)


def whole_number(document: Document, name: str) -> int | None:
    """A parameter that counts something, or None if it is missing or cannot be a count."""
    for parameter in document.parameters:
        value = parameter.value
        if parameter.name == name and parameter.kind is UnitKind.NONE and isinstance(value, float):
            return int(value) if value.is_integer() and value >= 1 else None
    return None


# --- Which motor a NAME means, and which ratio it gets ------------------------------------------------

Found = list[tuple[Document, Parameter]]  # every place that defines one parameter


def _name_motors(
    reading: CadReading, convention: Convention, words: GearWords, trains: list[DriveTrain]
) -> list[NamedMotor]:
    """One entry per NAME in parameters such as MOTOR_<NAME>_PORT."""
    names: dict[str, dict[str, Found]] = defaultdict(lambda: defaultdict(list))
    for document in reading.documents:
        if not reading.in_project(document):
            continue
        for parameter in document.parameters:
            parts = split_parameter(parameter.name, convention)
            if parts and parts[0] == words.motor_parameters.group:
                names[parts[1]][parts[2]].append((document, parameter))

    meant = {name: _motor_of(members, reading, trains) for name, members in names.items()}
    result = []
    for name, members in names.items():
        motor = meant[name]
        rivals = sorted(other for other in meant if other != name and meant[other] == motor)
        if rivals and not isinstance(motor, NotExtracted):
            reason = f"{' and '.join(sorted([name, *rivals]))} could all mean the same motor, '{motor[-1]}'"
            motor = NotExtracted(not_extracted=reason)
        result.append(_named_motor(name, members, motor, trains, convention, words.motor_parameters))
    return result


def _motor_of(
    members: dict[str, Found], reading: CadReading, trains: list[DriveTrain]
) -> Place | NotExtracted:
    """The only motor in the assembly that holds the parameters. The NAME itself is never used as a hint."""
    paths = sorted({document.path for found in members.values() for document, _ in found})
    answers = [_motor_beside(path, reading, trains) for path in paths]
    if any(answer != answers[0] for answer in answers):
        reason = f"its parameters are in {len(paths)} files that mean different motors"
        return NotExtracted(not_extracted=reason)
    return answers[0]


def _motor_beside(path: str, reading: CadReading, trains: list[DriveTrain]) -> Place | NotExtracted:
    paths = {d.key: d.path for d in reading.documents}
    placed = defaultdict(list)  # file -> where it is. The top assembly is everywhere
    placed[paths[reading.top_assembly]].append(())
    missing = []
    for occurrence in reading.occurrences:
        if isinstance(occurrence.document, NotExtracted):
            missing.append(occurrence.path)
        else:
            placed[paths[occurrence.document]].append(occurrence.path)

    homes = placed[path]
    if any(d.path == path and d.kind is DocumentKind.PART for d in reading.documents):
        homes = sorted({place[:-1] for place in homes})  # a part describes the assembly it sits in
    if len(homes) == 1:
        home_file = next(file for file, places in placed.items() if homes[0] in places)
        homes = placed[home_file]
    file_name = path.rsplit("/", 1)[-1]
    if len(homes) != 1:
        reason = f"{file_name} is used in {len(homes)} places, so its parameters could mean any of them"
        return NotExtracted(not_extracted=reason)
    inside = homes[0]
    where = home_file.rsplit("/", 1)[-1]
    motors = [train.motor for train in trains if train.motor[: len(inside)] == inside]
    if not motors:
        return NotExtracted(not_extracted=f"there is no motor in {where}")
    if len(motors) > 1:
        return NotExtracted(not_extracted=f"cannot tell which of the {len(motors)} motors in {where} it is")
    unread = sorted(place[-1] for place in missing if place[: len(inside)] == inside)
    if unread:
        reason = f"'{unread[0]}' in {where} could not be read and may be a second motor"
        return NotExtracted(not_extracted=reason)
    return motors[0]


def _one_value(full_name: str, rule: ParameterRule | None, found: Found) -> float | str | NotExtracted | None:
    """What a parameter says, or None if there is none. Places that contradict each other give no value."""
    if not found:
        return None
    for _, parameter in found:
        problem = value_problem(parameter, rule)
        if problem:
            return NotExtracted(not_extracted=f"parameter '{full_name}' {problem}")
    if len({comparable(parameter.value) for _, parameter in found}) > 1:
        return NotExtracted(not_extracted=f"parameter '{full_name}' has different values in different places")
    return found[0][1].value


def _named_motor(
    name: str,
    members: dict[str, Found],
    motor: Place | NotExtracted,
    trains: list[DriveTrain],
    convention: Convention,
    typed: MotorParameters,
) -> NamedMotor:
    """Apply the table "Which value is used" in docs/gear-ratios.md."""
    rules = convention.groups[typed.group]  # exists, as otherwise no parameter had given this name
    port, stated = (
        _one_value(typed.full_name(name, member), rules.get(member), members.get(member, []))
        for member in (typed.port, typed.ratio)
    )
    from_gears, has_gearbox = motor, False
    if not isinstance(motor, NotExtracted):
        train = next(train for train in trains if train.motor == motor)
        from_gears, has_gearbox = train.ratio, train.has_gearbox

    if isinstance(stated, NotExtracted):
        ratio, source = stated, None  # someone meant to override the gears, so do not show theirs instead
    elif stated is None:
        ratio, source = from_gears, RatioSource.GEARS
    elif isinstance(from_gears, NotExtracted):
        ratio, source = stated, RatioSource.PARAMETER
    elif has_gearbox and stated > from_gears * (1 - SAME_RATIO):
        ratio, source = stated, RatioSource.PARAMETER  # it includes the gearbox, which the gears leave out
    elif math.isclose(stated, from_gears, rel_tol=SAME_RATIO):
        ratio, source = stated, RatioSource.CONFIRMED
    else:
        ratio, source = stated, RatioSource.DISAGREES
    missing_port = NotExtracted(not_extracted=f"there is no parameter '{typed.full_name(name, typed.port)}'")
    return NamedMotor(
        name=name,
        file=min(document.path for found in members.values() for document, _ in found),
        port=missing_port if port is None else port,
        motor=motor,
        ratio=ratio,
        ratio_source=None if isinstance(ratio, NotExtracted) else source,
        ratio_from_gears=from_gears,
    )
