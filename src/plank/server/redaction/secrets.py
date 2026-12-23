"""What the deterministic pass hides: names and numbers taken from a design's own CAD (docs/redaction.md).

Only the project's own files count. Library parts are shop parts that anyone can buy, so their names stay
readable.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath

from plank.server.cache.mass import compared_mass
from plank.server.cache.robot import Robot, part_file_names, placed_library_parts
from plank.shared.convention import Convention, name_groups, split_parameter
from plank.shared.extraction import CadReading, Drives, NotExtracted, Transform
from plank.shared.paths import stem_of

SHORTEST_NAME = 3  # shorter texts, such as "A", would hide ordinary words


def number_text(value: float) -> str:
    """The one way a number is written in the map: at most 3 decimals, no trailing zeros, no sign."""
    return f"{abs(value):.3f}".rstrip("0").rstrip(".")


def fine_text(value: float) -> str:
    """An entry of a rotation as the cache writes it. Compared with only 3 decimals, a robot's few hundred of
    them would hide a third of all numbers between 0 and 1 everywhere."""
    return f"{abs(value):.6f}"


_WORDS = r"[A-Za-z]+(?: [A-Za-z]+)*"
_LABELLED = re.compile(
    rf"(?:(?P<before>{_WORDS})\s*[:=#]?\s*)?(?P<number>\d+(?:\.\d+)?)(?:\s*(?P<after>{_WORDS}))?"
)
# Words that say only what a number is. Any other word may be somebody's name, also without a capital
_ORDINARY = frozenset(
    "can id ids port channel pwm dio usb analog digital ratio motor encoder sensor gear gears tooth teeth"
    " speed mass weight length width height diameter radius angle limit current voltage max min budget price"
    " cost dollars usd mm cm m in inch inches ft feet kg g lb lbs oz deg degrees rad rpm t dp n nm s ms v"
    " volts a amps".split()
)


def _is_label(words: str) -> bool:
    return all(word in _ORDINARY for word in words.casefold().split("_"))


@lru_cache(50_000)  # the versions of a design have mostly the same numbers
def _forms_of(size: float) -> tuple[frozenset[str], frozenset[str]]:
    """A number as `number_text` writes it, and as the cache shows it.

    The cache writes ratios with 4 decimals and plain numbers with up to 9 digits. Rounding twice can give
    another third decimal: 2.34549 is shown as 2.3455, and that is 2.346.
    """
    numbers, written = set(), set()
    if math.isfinite(size):
        for shown in (f"{size:.3f}", f"{size:.4f}", f"{size:.9g}", f"{size:g}"):
            key = number_text(float(shown))
            if key != "0":
                numbers.add(key)
                if "e" not in shown:
                    written.add(shown.rstrip("0").rstrip(".") if "." in shown else shown)
    return frozenset(numbers), frozenset(written)


@dataclass
class Secrets:
    """The values of one or more designs that must not leave the server."""

    names: set[str] = field(
        default_factory=set
    )  # file names, part numbers, property and text parameter values
    numbers: set[str] = field(default_factory=set)  # as number_text writes them, never "0"
    written: set[str] = field(default_factory=set)  # the same numbers in every form that the cache shows
    fine: set[str] = field(default_factory=set)  # entries of rotations, as fine_text writes them
    context: set[str] = field(
        default_factory=set
    )  # parameter and motor names: a small number beside one is hidden

    def add_name(self, text: str) -> None:
        text = text.strip()
        if len(text) < SHORTEST_NAME or is_number(text):
            return
        if text.isalpha() and text.islower():
            return  # one ordinary word, such as "none" or "arm": hiding it everywhere breaks text
        self.names.add(text)

    def add_label(self, text: str) -> None:
        """What designers call a thing. One word alone, such as "Arm" or "Rigid", is too ordinary to hide."""
        text = text.strip()
        if is_number(text):
            self.add_number(float(text))
        elif " " in text or "_" in text or any(c.isdigit() for c in text):
            self.add_name(text)

    def add_found(self, text: str) -> None:
        """What the model or the backstop found in a document.

        Of "CAN ID 23" and "5.9 in" only the number becomes a placeholder. As one name, the words came back
        in code where a number belongs. Beside them the number is always hidden, also as kArmCanId = 23.
        """
        text = text.strip()
        if is_number(text):
            self.add_number(float(text))
            return
        found = _LABELLED.fullmatch(text)
        labels = (
            [part.replace(" ", "_") for part in (found["before"], found["after"]) if part] if found else []
        )
        if found is None or not all(_is_label(label) for label in labels):
            self.add_name(text)
            return
        self.add_number(float(found["number"]))
        self.context.update(labels)

    def add_number(self, value: float | int | str | NotExtracted | None) -> None:
        if isinstance(value, bool) or value is None or isinstance(value, NotExtracted):
            return
        if isinstance(value, str):
            return
        numbers, written = _forms_of(abs(float(value)))
        self.numbers.update(numbers)
        self.written.update(written)

    def add_numbers(self, values: Iterable[float | int | str | NotExtracted | None]) -> None:
        """Like add_number for each, but every different number only once."""
        # True and False are left out first: True == 1.0 in Python, so in a set it could replace a real 1.0
        no_numbers = (bool, str, NotExtracted, type(None))
        for value in {value for value in values if not isinstance(value, no_numbers)}:
            self.add_number(value)

    def add_places(self, places: Iterable[Transform | NotExtracted]) -> None:
        """Every different number once: a robot has thousands of places, but only a few hundred rotations."""
        read = [place for place in places if not isinstance(place, NotExtracted)]
        self.add_numbers(value for place in read for value in place.translation_mm)
        for value in {value for place in read for row in place.rotation for value in row}:
            if value in (0.0, 1.0, -1.0):
                continue  # the same axes, or turned by a right angle
            text = fine_text(value)
            if text not in ("0.000000", "1.000000"):  # almost so
                self.fine.add(text)
                self.written.add(text.rstrip("0"))

    def update(self, other: "Secrets") -> None:
        self.names |= other.names
        self.numbers |= other.numbers
        self.written |= other.written
        self.fine |= other.fine
        self.context |= other.context


def secrets_of(
    project: str, reading: CadReading, convention: Convention, drives: Drives | None = None
) -> Secrets:
    """Every name and number of one version that the CAD cache can show, for the design's own files."""
    found = Secrets()
    found.add_name(project)
    own = [d for d in reading.documents if reading.in_project(d)]
    _add_what_is_placed(found, reading, convention)
    for file in part_file_names(own).values():  # a part file's name has "-" for characters like [
        found.add_name(stem_of(file))
    if isinstance(compared := compared_mass(Robot(reading, convention)), float):
        found.add_number(compared)
    numbers, expressions = [], set()
    for document in own:
        _add_path(found, document.path, convention)
        found.add_label(document.model_state or "")
        for joint in document.joints:
            found.add_label(joint.name.rsplit(":", 1)[0])
        for parameter in document.parameters:
            found.context.add(parameter.name)
            split = split_parameter(parameter.name, convention)
            if split:
                found.context.add(split[1])  # the NAME in MOTOR_<NAME>_PORT
            if isinstance(parameter.value, str):
                found.add_name(parameter.value)
            else:
                numbers.append(parameter.value)
            expressions.add(parameter.expression)
        if isinstance(document.properties, dict):
            for value in document.properties.values():
                if is_number(value.strip()):
                    found.add_number(float(value))
                else:
                    found.add_name(value)
        mass = document.mass
        numbers.append(mass.mass_kg)
        if isinstance(mass.center_of_mass_mm, tuple):
            numbers += mass.center_of_mass_mm
        inertia = mass.inertia_kg_mm2
        if not isinstance(inertia, NotExtracted):
            numbers += (inertia.xx, inertia.yy, inertia.zz, inertia.xy, inertia.yz, inertia.xz)
        if isinstance(document.axes, list):
            for axis in document.axes:
                numbers += (axis.start_mm, axis.end_mm, *axis.point_mm)
                for cylinder in axis.cylinders:
                    numbers += (cylinder.radius_mm, cylinder.radius_mm * 2)  # people write diameters
                numbers += (flats.across_mm for flats in axis.flats)
    for expression in expressions:
        numbers += _numbers_in(expression)
    found.add_numbers(numbers)
    own_keys, placed_names, places = {d.key for d in own}, set(), []
    for occurrence in reading.occurrences:
        if occurrence.document in own_keys:
            placed_names.update(occurrence.path)
            places.append(occurrence.transform)
    for name in placed_names:
        found.add_name(name.rsplit(":", 1)[0])
    found.add_places([*places, *(occurrence.transform for occurrence in placed_library_parts(reading))])
    if drives is not None:
        _add_drives(found, drives)
    return found


def _add_what_is_placed(found: Secrets, reading: CadReading, convention: Convention) -> None:
    """Names that designers gave to copies of library parts and to parts without a file, and missing files
    that are the design's own. A library part under its own name stays readable."""
    stems = {d.key: stem_of(d.path).casefold() for d in reading.documents}
    own = {d.key for d in reading.documents if reading.in_project(d)}
    documents = {o.path: o.document for o in reading.occurrences}
    missing = [file.name for file in reading.missing_files]
    for name in missing:
        if name_groups(name, convention):
            _add_path(found, name, convention)
    for occurrence in reading.occurrences:
        above = documents.get(occurrence.path[:-1])
        if len(occurrence.path) > 1 and above not in own:
            continue  # inside a library assembly, so nobody here named it
        label = occurrence.path[-1].rsplit(":", 1)[0]
        if isinstance(occurrence.document, NotExtracted):
            if not any(stem_of(name).casefold() == label.casefold() for name in missing):
                found.add_label(label)
        elif occurrence.document not in own and stems[occurrence.document] != label.casefold():
            found.add_label(label)


def _add_path(found: Secrets, path: str, convention: Convention) -> None:
    parts = PurePosixPath(path).parts
    for folder in parts[:-1]:
        found.add_name(folder)
    name = PurePosixPath(path)
    found.add_name(name.name)
    found.add_name(name.stem)
    groups = name_groups(path, convention)
    if groups:
        code = groups.get("project")
        if code:
            found.add_name(code)
        numbers = [groups[g] for g in ("project", "assembly", "part") if groups.get(g)]
        found.add_label(groups.get("description") or "")  # it stands alone in the headings of CAD.md
        for end in range(2, len(numbers) + 1):
            found.add_name("-".join(numbers[:end]))  # 27ABC-300 and 27ABC-300-001


def _add_drives(found: Secrets, drives: Drives) -> None:
    for train in drives.trains:
        found.add_number(train.ratio)
        for step in train.steps:
            found.add_number(step.driving_teeth)
            found.add_number(step.driven_teeth)
    for step in drives.meshes:
        found.add_number(step.driving_teeth)
        found.add_number(step.driven_teeth)
    for motor in drives.motors:
        found.context.add(motor.name)
        found.add_number(motor.ratio)
        found.add_number(motor.ratio_from_gears)
        if isinstance(motor.port, str):
            found.add_name(motor.port)
        else:
            found.add_number(motor.port)


def _numbers_in(expression: str) -> list[float]:
    from plank.server.redaction.text import numbers_in, value_of_number

    return [value_of_number(number) for number in numbers_in(expression)]


def is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True
