"""From an extraction and the team's simulation.yaml to a MuJoCo model (docs/simulation.md).

Nothing is guessed: a part without mass, centre of mass, inertia or position stops the build with its name,
unless the team left it out. Names from the CAD never go into the model's XML: bodies are b0, b1 and so on.
"""

import math
import re
from dataclasses import dataclass, field
from xml.sax.saxutils import quoteattr

import mujoco

from plank.shared.extraction import Document, DocumentKind, Extraction, Occurrence
from plank.shared.schema import NotExtracted
from plank.shared.units import degrees_to_radians, kg_mm2_to_kg_m2, mm_to_m
from plank.sim.settings import Joint, JointKind, Motor, SimulationSettings, path_of

GRAVITY = 9.80665  # m/s2, standard gravity
TIMESTEP = 0.001  # s; twenty steps make one 20 ms tick. With 2 ms, strong motors on light slides ran away
# MuJoCo's own limits are soft: a motor pushed a light lift 82 mm past its end and held it there
HARD_LIMIT = 'solreflimit="0.004 1" solimplimit="0.99 0.9999 0.0001"'
MOST_PROBLEMS = 10


class CannotBuild(Exception):
    """The model cannot be built as things are. The message lists what is missing, for people."""


@dataclass(frozen=True)
class DrivenBy:
    """A joint's motor, with the ratio from the CAD."""

    name: str
    motor: Motor
    ratio: float  # motor turns per turn of the last driven part


@dataclass(frozen=True)
class BuiltJoint:
    settings: Joint
    driven_by: DrivenBy | None
    mass_kg: float  # of everything it moves, joints inside it included

    def motor(self) -> tuple[float, float]:
        """The motor model (decision 77): effort = push × duty − damping × joint speed, in N·m or N.

        From torque = count × efficiency × ratio × stall × (duty − motor speed / free speed), with the motor
        turning `ratio` times faster than the last driven part. The speed part goes to MuJoCo as the joint's
        damping, which it works out implicitly: applied step by step, a light lift with a high ratio blew up.
        """
        drive = self.driven_by
        if drive is None:
            return 0.0, 0.0
        motor = drive.motor
        free = motor.free_speed_rpm * 2 * math.pi / 60  # rad/s
        push = motor.count * motor.efficiency * drive.ratio * motor.stall_torque_nm
        damping = push * drive.ratio / free
        if self.settings.kind is JointKind.SLIDE:  # N·m on the last driven part to N on the slide
            per_metre = 2 * math.pi / mm_to_m(self.settings.mm_per_turn)
            return push * per_metre, damping * per_metre**2
        return push, damping

    @property
    def name(self) -> str:
        return self.settings.name

    def to_model(self, value: float) -> float:
        """Degrees or mm, as the team writes them, to MuJoCo's radians or metres."""
        return degrees_to_radians(value) if self.settings.kind is JointKind.HINGE else mm_to_m(value)

    def from_model(self, value: float) -> float:
        return math.degrees(value) if self.settings.kind is JointKind.HINGE else value * 1000

    def output_turns(self, value: float) -> float:
        """Turns of the last driven part for a joint position in MuJoCo's units."""
        if self.settings.kind is JointKind.HINGE:
            return value / (2 * math.pi)
        return value * 1000 / self.settings.mm_per_turn


@dataclass
class Model:
    xml: str
    joints: list[BuiltJoint]
    total_mass_kg: float
    notes: list[str] = field(default_factory=list)  # every assumption, for the report


@dataclass(frozen=True)
class _Body:
    occurrence: Occurrence
    document: Document
    joint: str | None  # the joint that moves it, or None for the base


def build(extraction: Extraction, settings: SimulationSettings) -> Model:
    if (extraction.project, extraction.version) != (settings.project, settings.version):
        raise CannotBuild(
            f"simulation.yaml is for {settings.project} {settings.version}, but this extraction is"
            f" {extraction.project} {extraction.version}."
        )
    documents = {document.key: document for document in extraction.documents}
    problems: list[str] = []
    bodies = _bodies(extraction, settings, documents, problems)
    parents = _joint_parents(settings, extraction, problems)
    scale, notes = _scale(settings, bodies, problems)
    drives = {joint.name: _drive(joint, settings, extraction, problems) for joint in settings.joints}
    masses = _masses(bodies, scale, parents, settings)
    for joint in settings.joints:
        if masses[joint.name] <= 0:
            problems.append(f"joint {joint.name} moves nothing that has mass")
    if problems:
        shown = problems[:MOST_PROBLEMS]
        more = f"\n- and {len(problems) - MOST_PROBLEMS} more" if len(problems) > MOST_PROBLEMS else ""
        raise CannotBuild("The model cannot be built:\n- " + "\n- ".join(shown) + more)
    notes += [
        "No collision shapes: only joint limits stop a mechanism.",
        "No friction and no damping in the joints.",
        "The base is fixed to the world.",
    ]
    for name, drive in drives.items():
        if drive:
            notes.append(
                f"Joint {name}: motor {drive.name}, ratio {drive.ratio:g} from the CAD,"
                f" {drive.motor.count} motor(s), efficiency {drive.motor.efficiency:.0%}."
            )
    joints = [BuiltJoint(joint, drives[joint.name], masses[joint.name]) for joint in settings.joints]
    total = sum(_mass(body) * (scale if _on_scale(body, settings) else 1) for body in bodies)
    xml = _xml(bodies, settings, parents, scale, {joint.name: joint.motor()[1] for joint in joints})
    _check_with_mujoco(xml, bodies)
    return Model(xml, joints, total, notes)


def _check_with_mujoco(xml: str, bodies: list["_Body"]) -> None:
    """MuJoCo refuses some values, such as an inertia that no real body can have. Say which part has it."""
    try:
        mujoco.MjModel.from_xml_string(xml)
    except ValueError as error:
        found = re.search(r"'b([0-9]+)'", str(error))
        where = f" in '{_shown(bodies[int(found[1])].occurrence.path)}'" if found else ""
        first = str(error).splitlines()[0].removeprefix("Error: ")
        raise CannotBuild(f"MuJoCo cannot use a value from the CAD{where}: {first}") from None


# --- Which parts there are, and which joint moves each ---


def _bodies(extraction: Extraction, settings: SimulationSettings, documents, problems) -> list[_Body]:
    left_out = [path_of(text) for text in settings.leave_out]
    paths = {occurrence.path for occurrence in extraction.occurrences}
    holders = {path[:length] for path in paths for length in range(1, len(path))}
    for name in ("leave_out", "not_on_scale"):
        for text in getattr(settings, name):
            if path_of(text) not in paths:
                problems.append(f"{name} names '{text}', which is not in this version")
    one_body: list[tuple[str, ...]] = []  # assemblies with a typed-in mass: their parts do not count
    found, bodies = set(), []
    for occurrence in sorted(extraction.occurrences, key=lambda o: o.path):
        path = occurrence.path
        if any(_inside(path, out) for out in left_out) or any(_inside(path, one) for one in one_body):
            continue
        document = documents.get(occurrence.document) if isinstance(occurrence.document, str) else None
        leaf = path not in holders
        if document is None:
            if leaf:
                reason = (
                    occurrence.document.not_extracted if isinstance(occurrence.document, NotExtracted) else ""
                )
                problems.append(f"'{_shown(path)}' could not be read ({reason}). Leave it out on purpose")
            continue
        if document.kind is DocumentKind.ASSEMBLY:
            if document.mass.overridden is True:
                one_body.append(path)
            elif not leaf:
                continue
        found.add(path)
        _check_body(occurrence, document, problems)
        bodies.append(_Body(occurrence, document, _moved_by(path, settings)))
    for joint in settings.joints:
        for text in joint.moves:
            if not any(_inside(body_path, path_of(text)) for body_path in found):
                problems.append(f"joint {joint.name} moves '{text}', which is not a part in this version")
    return bodies


def _check_body(occurrence: Occurrence, document: Document, problems: list[str]) -> None:
    missing = [
        what
        for what, value in (
            ("position", occurrence.transform),
            ("mass", document.mass.mass_kg),
            ("centre of mass", document.mass.center_of_mass_mm),
            ("inertia", document.mass.inertia_kg_mm2),
        )
        if isinstance(value, NotExtracted)
    ]
    if missing:
        problems.append(f"'{_shown(occurrence.path)}' has no {', no '.join(missing)} in the CAD")


def _moved_by(path: tuple[str, ...], settings: SimulationSettings) -> str | None:
    """The joint with the longest path in `moves` that holds this one."""
    best, length = None, 0
    for joint in settings.joints:
        for text in joint.moves:
            moves = path_of(text)
            if _inside(path, moves) and len(moves) > length:
                best, length = joint.name, len(moves)
    return best


def _joint_parents(settings: SimulationSettings, extraction: Extraction, problems) -> dict[str, str | None]:
    """Each joint hangs from the joint whose moved occurrences hold its own, or from the base."""
    taken: dict[tuple[str, ...], str] = {}
    for joint in settings.joints:
        for text in joint.moves:
            path = path_of(text)
            if path in taken:
                problems.append(f"'{text}' is moved by two joints, {taken[path]} and {joint.name}")
            taken[path] = joint.name
    parents = {}
    for joint in settings.joints:
        holders = {_moved_by(path_of(text)[:-1], settings) for text in joint.moves if len(path_of(text)) > 1}
        holders = {holder for holder in holders if holder != joint.name} or {None}
        if len(holders) > 1:
            problems.append(f"joint {joint.name} moves parts that sit inside different joints")
        parents[joint.name] = next(iter(holders))
    for joint in settings.joints:
        above = []
        while (name := parents[above[-1] if above else joint.name]) and name not in above:
            above.append(name)
        if joint.name in above:
            others = sorted({joint.name, *above})
            problems.append(f"joints {' and '.join(others)} each sit inside the other")
            return dict.fromkeys(parents)  # so that nothing after this follows the circle for ever
    return parents


def _inside(path: tuple[str, ...], outer: tuple[str, ...]) -> bool:
    return path[: len(outer)] == outer


def _shown(path: tuple[str, ...]) -> str:
    return "/".join(path)


# --- Mass, scaling and motors ---


def _mass(body: _Body) -> float:
    return body.document.mass.mass_kg if isinstance(body.document.mass.mass_kg, float) else 0.0


def _on_scale(body: _Body, settings: SimulationSettings) -> bool:
    return not any(_inside(body.occurrence.path, path_of(text)) for text in settings.not_on_scale)


def _scale(settings: SimulationSettings, bodies: list[_Body], problems) -> tuple[float, list[str]]:
    """Decision 28: one factor for every part that was weighed, so that the total is the measured mass."""
    cad = sum(_mass(body) for body in bodies)
    if settings.measured_mass_kg is None:
        return 1.0, [f"Masses are as calculated by Inventor: {cad:.3f} kg in all, not a measured weight."]
    weighed = sum(_mass(body) for body in bodies if _on_scale(body, settings))
    rest = cad - weighed
    if weighed <= 0 or settings.measured_mass_kg <= rest:
        problems.append(
            f"the measured mass, {settings.measured_mass_kg:g} kg, cannot be reached by scaling the parts"
            f" that were on the scale ({weighed:.3f} kg; {rest:.3f} kg was not on it)"
        )
        return 1.0, []
    factor = (settings.measured_mass_kg - rest) / weighed
    return factor, [
        f"Mass and inertia of the parts on the scale multiplied by {factor:.4f}, so that the total is the"
        f" measured {settings.measured_mass_kg:g} kg. Where the missing weight sits is not known."
    ]


def _masses(bodies, scale, parents, settings) -> dict[str, float]:
    own = {joint.name: 0.0 for joint in settings.joints}
    for body in bodies:
        if body.joint:
            own[body.joint] += _mass(body) * (scale if _on_scale(body, settings) else 1)
    total = dict(own)
    for name in own:  # add each joint's mass to every joint above it
        parent = parents.get(name)
        while parent:
            total[parent] += own[name]
            parent = parents.get(parent)
    return total


def _drive(joint: Joint, settings, extraction: Extraction, problems) -> DrivenBy | None:
    if joint.motor is None:
        return None
    named = next((motor for motor in extraction.drives.motors if motor.name == joint.motor), None)
    if named is None:
        problems.append(f"joint {joint.name}: the CAD names no motor {joint.motor}")
        return None
    if isinstance(named.ratio, NotExtracted):
        problems.append(
            f"joint {joint.name}: the CAD has no ratio for motor {joint.motor}: {named.ratio.not_extracted}"
        )
        return None
    return DrivenBy(joint.motor, settings.motors[joint.motor], named.ratio)


# --- The XML ---


def _xml(bodies: list[_Body], settings: SimulationSettings, parents, scale: float, damping) -> str:
    up = _unit(settings.up)
    gravity = " ".join(f"{-GRAVITY * c:.9g}" for c in up)
    inside: dict[str | None, list[str]] = {None: []} | {joint.name: [] for joint in settings.joints}
    for number, body in enumerate(bodies):
        factor = scale if _on_scale(body, settings) else 1
        inside[body.joint].append(_part(f"b{number}", body, factor))
    by_name = {joint.name: joint for joint in settings.joints}

    def joint_body(name: str) -> str:
        joint = by_name[name]
        children = [joint_body(child) for child, parent in parents.items() if parent == name]
        start = f'<body name="joint_{name}">{_joint(joint, damping[name])}'
        return start + "".join(inside[name]) + "".join(children) + "</body>"

    top = [joint_body(name) for name, parent in parents.items() if parent is None]
    return (
        '<mujoco model="plank"><compiler angle="radian" autolimits="true"/>'
        f'<option timestep="{TIMESTEP}" gravity="{gravity}"/>'
        "<worldbody>" + "".join(inside[None]) + "".join(top) + "</worldbody></mujoco>"
    )


def _part(name: str, body: _Body, factor: float) -> str:
    transform, mass = body.occurrence.transform, body.document.mass
    position = " ".join(f"{mm_to_m(c):.9g}" for c in transform.translation_mm)
    centre = " ".join(f"{mm_to_m(c):.9g}" for c in mass.center_of_mass_mm)
    i = mass.inertia_kg_mm2
    # MuJoCo takes xx yy zz xy xz yz; Inventor gives xx yy zz xy yz xz with the same sign (docs/simulation.md)
    inertia = " ".join(f"{kg_mm2_to_kg_m2(c) * factor:.9g}" for c in (i.xx, i.yy, i.zz, i.xy, i.xz, i.yz))
    if mass.mass_kg * factor <= 0:
        return f'<body name={quoteattr(name)} pos="{position}"/>'
    return (
        f'<body name={quoteattr(name)} pos="{position}" xyaxes="{_xyaxes(transform.rotation)}">'
        f'<inertial pos="{centre}" mass="{mass.mass_kg * factor:.9g}" fullinertia="{inertia}"/></body>'
    )


def _xyaxes(rotation) -> str:
    """The part's own x and y axes in the top assembly: the first two columns of the rotation."""
    columns = [[rotation[row][column] for row in range(3)] for column in range(2)]
    return " ".join(f"{c:.12g}" for column in columns for c in column)


def _joint(joint: Joint, damping: float) -> str:
    axis = " ".join(f"{c:.12g}" for c in _unit(joint.axis))
    kind = "hinge" if joint.kind is JointKind.HINGE else "slide"
    anchor = " ".join(f"{mm_to_m(c):.9g}" for c in joint.through_mm)
    limits = ""
    if joint.limits:
        low, high = (
            (degrees_to_radians(v) for v in joint.limits)
            if joint.kind is JointKind.HINGE
            else (mm_to_m(v) for v in joint.limits)
        )
        limits = f' range="{low:.9g} {high:.9g}" {HARD_LIMIT}'
    damped = f' damping="{damping:.9g}"' if damping else ""
    return f'<joint name="{joint.name}" type="{kind}" axis="{axis}" pos="{anchor}"{limits}{damped}/>'


def _unit(vector) -> tuple[float, float, float]:
    length = math.hypot(*vector)
    return tuple(c / length for c in vector)
