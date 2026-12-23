"""Finds which gears in a placed machine drive each other and follows the power from every motor.

Used through `gears.work_out_drives`. A wrong ratio that looks right is worse than none, so a train gets a
ratio only if nothing on its way or around its end could pass the power on in a way Plank does not see.
Every such doubt is one small function under "Step 5". The rules are in docs/gear-ratios.md.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations

from plank.shared import gear_math as geometry
from plank.shared.convention import Convention
from plank.shared.extraction import (
    Axis,
    CadReading,
    Document,
    DocumentKind,
    DriveStep,
    DriveTrain,
    Occurrence,
    Place,
    StepKind,
    Vector,
)
from plank.shared.gear_math import Line
from plank.shared.gears import GearWords, Role, role_of, whole_number
from plank.shared.paths import stem_of
from plank.shared.schema import NotExtracted
from plank.shared.units import MM_PER_INCH, UnitKind, module_to_diametral_pitch

TOOTHED = (Role.GEAR, Role.CROSSED_GEAR, Role.PULLEY)

FLAT_SIDES = 4  # a shaft with fewer flats, such as a D shaft, is not recognised by its shape
ROUND_FIT_MM = 0.5  # a round bore this close to the shaft's size sits on the shaft itself
MESH_OVERLAP_MM = 1.0  # less may be only a hub beside the other gear. Real meshes overlapped by 5 mm or more
PINION_OVERLAP_MM = 1.0  # a pinion covers part of the motor's shaft. Real ones covered 15 to 19 mm
PULLEY_OFFSET_MM = 3.0  # belts are drawn at their ideal spacing. Real pulleys sat up to 2.45 mm from that
BELT_THICKNESS_MM = 0.5  # how far a belt's pitch circle may lie outside its round faces

# How far to look for something that could pass the power on. Too far costs ratios, too near makes wrong ones
NEAR_MISS_IN = 0.05  # two teeth at 20 DP. The closest harmless pair on real robots was 0.053 in off
NEAR_MOTOR_MM = 12.7  # a motor this close to a gear may be driving it
CUT_TEETH_MM = (2.0, 19.0)  # radius of teeth cut into a shaft: at most 30T at 20 DP
SMALLEST_TIP_MM = 5.5  # smaller round faces that are not whole are screw heads
GAP_ON_AXIS_MM = 50.8  # a real robot has a pulley 5 mm from its gear, with no shaft drawn
UNKNOWN_GEAR_MM = 76.2  # a gear whose name gives no teeth may have any radius up to this


@dataclass(frozen=True, eq=False)
class Piece:
    """One placed part, with what matters for ratios. Equal only to itself: two copies are two pieces."""

    place: Place
    document: Document
    role: Role | None
    lines: tuple[Line, ...]  # the first is the axis the part turns about
    round_faces: tuple[tuple[float, float], ...]  # smallest and largest radius around each of `lines`
    outside_flats: tuple[float, ...]  # across the flats, such as those of a hex shaft
    hole_flats: tuple[float, ...]
    outsides: tuple[tuple[float, float], ...]  # radius and area
    bores: tuple[float, ...]  # radius
    teeth: tuple[int, ...] = ()  # real ones. A double gear has two
    spacing_teeth: int | None = None  # "CD" teeth: where the gear sits, never its ratio
    pitch: float | None = None  # DP
    fault: str | None = None  # why it cannot be used, although it seems to have teeth
    named: bool = True  # False when only a tooth count in its name suggests that it has teeth
    line: Line = field(init=False)  # the first of `lines`. Not a property, because it is asked for so often

    def __post_init__(self):
        object.__setattr__(self, "line", self.lines[0])  # the usual way in a frozen dataclass

    @property
    def name(self) -> str:
        return f"'{self.place[-1]}'"

    @property
    def toothed(self) -> bool:
        return self.role in TOOTHED

    def spacing(self, teeth: int) -> int:
        return self.spacing_teeth or teeth

    def rims(self) -> list[float]:
        """Pitch radius of each of its gears, in mm."""
        return [geometry.pitch_radius(self.spacing(t), self.pitch) for t in self.teeth] if self.pitch else []


Group = tuple[Piece, ...]  # parts that turn together


@dataclass(frozen=True)
class Lost:
    """A part that may matter, but whose position, shape or file is unknown."""

    place: Place
    role: Role | None
    origin: Vector | None
    reason: str


@dataclass(frozen=True, eq=False)
class Mesh:
    """Two parts that drive each other. Which one drives depends on where the motor is."""

    kind: StepKind
    a: Piece
    b: Piece
    teeth_a: int
    teeth_b: int

    def other(self, piece: Piece) -> Piece:
        return self.b if piece is self.a else self.a

    def teeth_of(self, piece: Piece) -> int:
        return self.teeth_a if piece is self.a else self.teeth_b

    def step(self, driving: Piece) -> DriveStep:
        driven = self.other(driving)
        return DriveStep(
            kind=self.kind,
            driving=driving.place,
            driven=driven.place,
            driving_teeth=self.teeth_of(driving),
            driven_teeth=self.teeth_of(driven),
        )


@dataclass(frozen=True, eq=False)
class Motor:
    place: Place
    has_gearbox: bool
    line: Line | None  # None if its axis is unknown

    @property
    def name(self) -> str:
        return f"'{self.place[-1]}'"


@dataclass
class Route:
    """Where the power of one motor goes, before asking whether that can be trusted."""

    pinion: Piece
    last: Piece
    groups: list[Group]  # in order, from the one with the pinion
    helpers: list[Group] = field(default_factory=list)  # pinions of other motors that drive the same gear
    steps: list[DriveStep] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    stopped: str | None = None


# --- Reading names ------------------------------------------------------------------------------------


def _label(document: Document) -> str:
    return f"{stem_of(document.path)} {document.model_state or ''}"


def _pitches(facts: dict[str, list[float]]) -> list[float]:
    modules = [module_to_diametral_pitch(value) for value in facts.get("module_mm", []) if value > 0]
    return [value for value in facts.get("diametral_pitch", []) if value > 0] + modules


def _gear_facts(document: Document, role: Role, convention: Convention) -> dict:
    """Teeth, spacing teeth and pitch, or the fault. A model state that names teeth wins over the file."""
    of_file = convention.facts_in_name(stem_of(document.path))
    of_state = convention.facts_in_name(document.model_state or "")
    facts = of_state if "teeth" in of_state else of_file
    teeth = tuple(sorted({int(value) for value in facts.get("teeth", [])}))
    spacing = sorted({int(value) for value in facts.get("center_distance_teeth", [])})
    # A file name may give the pitch for all its model states. Two different answers are a contradiction
    pitches = _pitches(of_state) + _pitches(of_file)

    if not teeth or 0 in teeth:
        return {"fault": "its name does not give its number of teeth"}
    if len(teeth) > 2:
        return {"fault": "its name gives more than two numbers of teeth"}
    if len(spacing) > 1 or 0 in spacing or (spacing and len(teeth) > 1):
        return {"fault": "its name does not say clearly which teeth set its centre distance"}
    if not pitches and role is not Role.PULLEY:
        return {"fault": "its name does not give its pitch"}
    if any(not geometry.same_pitch(pitch, pitches[0]) for pitch in pitches):
        return {"fault": "its name gives two different pitches"}
    return {
        "teeth": teeth,
        "spacing_teeth": spacing[0] if spacing else None,
        "pitch": pitches[0] if pitches else None,
    }


# --- The machine --------------------------------------------------------------------------------------


def _under(place: Place, assembly: Place) -> bool:
    return place[: len(assembly)] == assembly


def _listed(pieces: Iterable[Piece]) -> str:
    return " and ".join(sorted(p.name for p in pieces))


def _join(groups: dict[Piece, list[Piece]], a: Piece, b: Piece):
    """From now on these two, and all that turns with them, are one group."""
    if groups[a] is not groups[b]:
        moved = groups[b]
        groups[a].extend(moved)
        for piece in moved:
            groups[piece] = groups[a]


class Machine:
    """Everything in one reading that could turn, and how it is connected."""

    def __init__(self, reading: CadReading, convention: Convention, words: GearWords):
        self.convention, self.words = convention, words
        self._roles: dict[str, Role | None] = {}  # by Document.key, as are the facts
        self._facts: dict[str, tuple[Role | None, dict]] = {}
        self.documents = {d.key: d for d in reading.documents}
        self.same_line = convention.gears.center_distance_tolerance_in * MM_PER_INCH
        self.pieces: list[Piece] = []
        self.lost: list[Lost] = []
        self.motors: list[Motor] = []
        self._read(reading.occurrences)  # sorted, so every later step has a fixed order
        self.toothed = [p for p in self.pieces if p.toothed]
        self.bearings = [p for p in self.pieces if p.role is Role.BEARING]
        self.belts = [p for p in self.pieces if p.role is Role.BELT]

        self.neighbours = self._find_neighbours()
        self.unclear: dict[Piece, str] = {}  # gears with more than one possible partner
        self.used_belts: set[Piece] = set()
        self.meshes = [*self._spur_meshes(), *self._crossed_meshes(), *self._belt_drives()]
        self.meshes_of: dict[Piece, list[Mesh]] = defaultdict(list)
        for mesh in self.meshes:
            self.meshes_of[mesh.a].append(mesh)
            self.meshes_of[mesh.b].append(mesh)

        self.certain = {p: [p] for p in self.pieces}  # held together by their shape
        self.together = {p: [p] for p in self.pieces}  # also gears taken to be fixed to a round shaft
        self._join_by_shape()
        self._join_by_round_shaft()
        self.groups: dict[Piece, Group] = {}
        for piece in self.pieces:
            if piece not in self.groups:
                group = tuple(sorted(self.together[piece], key=lambda p: p.place))
                self.groups.update(dict.fromkeys(group, group))

        self.starts = {motor: self._pinion(motor) for motor in self.motors}
        self.routes = {m: self._follow(m, p) for m, p in self.starts.items() if isinstance(p, Piece)}
        self.driven = {piece for route in self.routes.values() for group in route.groups for piece in group}

    def train(self, motor: Motor) -> DriveTrain:
        """The answer for one motor. Certain steps are kept, also when there is no ratio."""
        start, steps, assumptions = self.starts[motor], [], []
        if isinstance(start, Piece):
            route = self.routes[motor]
            steps, assumptions = route.steps, route.assumptions
            problem = route.stopped or next(self._doubts(motor, route), None)
            if problem:
                problem = f"the power could only be followed to {route.last.name}: {problem}"
        else:
            problem = start
        ratio = math.prod((Fraction(s.driven_teeth, s.driving_teeth) for s in steps), start=Fraction(1))
        return DriveTrain(
            motor=motor.place,
            has_gearbox=motor.has_gearbox,
            steps=steps,
            ratio=NotExtracted(not_extracted=problem) if problem else float(ratio),
            assumptions=assumptions,
        )

    # --- Step 1: what is there

    def _read(self, occurrences: list[Occurrence]):
        motors: list[tuple[Place, Document]] = []
        for occurrence in occurrences:  # an assembly comes before what is inside it
            if isinstance(occurrence.document, NotExtracted):
                # Only its name is left. The ending keeps the dot in "0.8 MOD" from looking like one
                name = f"{occurrence.path[-1].rsplit(':', 1)[0]}.ipt"
                role = role_of(name, None, self.convention, self.words)
                role = Role.GEAR if self._only_name_has_teeth(name, role) else role
                self._lose(occurrence, role, occurrence.document.not_extracted)
                continue
            document = self.documents[occurrence.document]
            key = occurrence.document
            if key not in self._roles:  # each file is placed many times
                self._roles[key] = role_of(document.path, document.model_state, self.convention, self.words)
            role = self._roles[key]
            if role is Role.MOTOR and not any(_under(occurrence.path, place) for place, _ in motors):
                motors.append((occurrence.path, document))
            # Assemblies may repeat the tooth count of a part inside them, so only parts count
            if document.kind is DocumentKind.PART:
                self._read_part(occurrence, document, role)
        for place, document in motors:
            gearbox = bool(self.words.motor_with_gearbox.search(_label(document)))
            self.motors.append(Motor(place, gearbox, self._motor_line(place)))

    def _lose(self, occurrence: Occurrence, role: Role | None, reason: str):
        transform = occurrence.transform
        origin = None if isinstance(transform, NotExtracted) else transform.translation_mm
        self.lost.append(Lost(occurrence.path, role, origin, reason))

    def _facts_of(self, document: Document, role: Role | None) -> tuple[Role | None, dict]:
        """What its name and its shape say, wherever it is placed. A tooth count can make it a gear."""
        facts = {}
        if role in TOOTHED:
            facts = _gear_facts(document, role, self.convention)
        elif self._only_name_has_teeth(_label(document), role):
            role = Role.GEAR
            facts = {"named": False, "fault": "Plank does not know what it is, although its name gives teeth"}
        if isinstance(document.axes, list) and document.axes:
            facts |= self._shape(document.axes)
        return role, facts

    def _read_part(self, occurrence: Occurrence, document: Document, role: Role | None):
        if occurrence.document not in self._facts:
            self._facts[occurrence.document] = self._facts_of(document, role)
        role, facts = self._facts[occurrence.document]
        axes = document.axes if isinstance(document.axes, list) else []
        transform = occurrence.transform
        lines = []
        if not isinstance(transform, NotExtracted):
            lines = [geometry.place_axis(axis, transform) for axis in axes]
        if lines and None not in lines:
            self.pieces.append(Piece(occurrence.path, document, role, tuple(lines), **facts))
        elif role or isinstance(transform, NotExtracted) or isinstance(document.axes, NotExtracted) or lines:
            self._lose(occurrence, role, "its axis or its position is unknown")

    def _only_name_has_teeth(self, name: str, role: Role | None) -> bool:
        """Such as a pinion cut into a shaft, or a toothed part that the settings do not list."""
        return role in (None, Role.SHAFT, Role.BEARING) and "teeth" in self.convention.facts_in_name(name)

    @staticmethod
    def _shape(axes: list[Axis]) -> dict:
        main = axes[0]
        flats = [flat for flat in main.flats if flat.count >= FLAT_SIDES]
        radii = [[c.radius_mm for c in axis.cylinders] or [0.0] for axis in axes]
        return {
            "round_faces": tuple((min(r), max(r)) for r in radii),
            "outside_flats": tuple(f.across_mm for f in flats if not f.hole),
            "hole_flats": tuple(f.across_mm for f in flats if f.hole),
            "outsides": tuple((c.radius_mm, c.area_mm2) for c in main.cylinders if not c.hole),
            "bores": tuple(c.radius_mm for c in main.cylinders if c.hole),
        }

    def _motor_line(self, place: Place) -> Line | None:
        """A motor can be an assembly. Then its axis is the one with the most round area inside it."""
        inside = [p for p in self.pieces if p.role is Role.MOTOR and _under(p.place, place)]
        on_one_axis = [geometry.on_axis(piece.line, inside, self.same_line) for piece in inside]
        if not on_one_axis:
            return None
        best = max(on_one_axis, key=lambda pieces: sum(area for p in pieces for _, area in p.outsides))
        return geometry.span(best[0].line, [p.line for p in best])

    # --- Step 2: which parts drive each other

    def _find_neighbours(self) -> dict[Piece, list[Piece]]:
        """For every spur gear, the ones beside it that are near enough to mesh or almost mesh."""
        gears = [p for p in self.toothed if p.role is Role.GEAR and p.named]
        size = {gear: self._size(gear) for gear in gears}
        neighbours = {gear: [] for gear in gears}
        for a, b in combinations(gears, 2):
            reach = size[a] + size[b] + NEAR_MISS_IN * MM_PER_INCH
            if geometry.within(a.line, b.line, reach) and self._beside(a, b):
                if geometry.apart(a.line, b.line) <= reach:
                    neighbours[a].append(b)
                    neighbours[b].append(a)
        return neighbours

    @staticmethod
    def _size(gear: Piece) -> float:
        """The radius at which it meshes, or at most could. Teeth are often not drawn as round faces."""
        return max(gear.rims() or [UNKNOWN_GEAR_MM, *(radius for radius, _ in gear.outsides)])

    def _spur_meshes(self) -> Iterator[Mesh]:
        pairs = ((a, b) for a, near in self.neighbours.items() for b in near if a.place < b.place)
        for a, b in pairs:
            if a.fault or b.fault or not geometry.same_pitch(a.pitch, b.pitch):
                continue
            distance = geometry.apart(a.line, b.line)
            fits = [
                (ta, tb)
                for ta in a.teeth
                for tb in b.teeth
                if abs(distance - geometry.pitch_radius(a.spacing(ta) + b.spacing(tb), a.pitch))
                <= self.same_line + geometry.ROUNDING_MM
            ]
            if geometry.overlap(a.line, b.line) < MESH_OVERLAP_MM:
                continue  # _near_misses reports it
            if len(fits) == 1:
                yield Mesh(StepKind.GEARS, a, b, *fits[0])
            elif fits:
                self.unclear[a] = f"more than one pair of teeth on {a.name} and {b.name} fits"
                self.unclear[b] = self.unclear[a]

    def _crossed_meshes(self) -> Iterator[Mesh]:
        gears = [p for p in self.toothed if p.role is Role.CROSSED_GEAR and not p.fault and len(p.teeth) == 1]
        gap = self.convention.gears.right_angle_axis_gap_in * MM_PER_INCH
        partners: dict[Piece, list[Piece]] = {gear: [] for gear in gears}
        for a, b in combinations(gears, 2):
            if geometry.same_pitch(a.pitch, b.pitch):
                radius_a, radius_b = (geometry.pitch_radius(g.teeth[0], g.pitch) for g in (a, b))
                if geometry.axes_meet(a.line, b.line, gap, radius_b, radius_a):
                    partners[a].append(b)
                    partners[b].append(a)
        for gear, found in partners.items():
            if len(found) > 1:
                self.unclear[gear] = f"{gear.name} could mesh with {_listed(found)}"
            elif found and len(partners[found[0]]) == 1 and gear.place < found[0].place:
                yield Mesh(StepKind.CROSSED_GEARS, gear, found[0], gear.teeth[0], found[0].teeth[0])

    def _belt_drives(self) -> Iterator[Mesh]:
        """Belts with the team's parameters. Their two largest axes are the centres of their pulleys."""
        joined = set()
        for belt in (b for b in self.belts if len(b.lines) > 1):
            ends = [self._pulley_at(line) for line in belt.lines[:2]]
            if None in ends or ends[0] is ends[1] or not self._belt_agrees(belt, ends):
                continue
            self.used_belts.add(belt)
            if frozenset(ends) not in joined:  # two belts side by side on one pair are one drive
                joined.add(frozenset(ends))
                yield Mesh(StepKind.BELT, *ends, ends[0].teeth[0], ends[1].teeth[0])

    def _pulley_at(self, end: Line) -> Piece | None:
        """The one pulley inside this end of a belt. None if there is none, or more than one."""
        found = [
            p
            for p in geometry.on_axis(end, self.toothed, PULLEY_OFFSET_MM)
            if p.role is Role.PULLEY
            and geometry.overlap(end, p.line) >= min(end.half, p.line.half)  # in the same plane
        ]
        return found[0] if len(found) == 1 and len(found[0].teeth) == 1 else None

    def _belt_agrees(self, belt: Piece, ends: list[Piece]) -> bool:
        """The belt's parameters, its shape and the pulleys' names must all give the same two tooth counts."""
        counts = [whole_number(belt.document, name) for name in self.words.belt_parameters.pulley_teeth]
        name = self.words.belt_parameters.tooth_pitch
        pitch = next((p for p in belt.document.parameters if p.name == name), None)
        if pitch is None or pitch.kind is not UnitKind.LENGTH or isinstance(pitch.value, NotExtracted):
            return False
        if None in counts or sorted(counts) != sorted(p.teeth[0] for p in ends):
            return False
        for pulley, (smallest, largest) in zip(ends, belt.round_faces):
            radius = pulley.teeth[0] * pitch.value / math.tau
            if not smallest - BELT_THICKNESS_MM <= radius <= largest + BELT_THICKNESS_MM:
                return False
        return True

    # --- Step 3: what turns together

    def _join_by_shape(self):
        """A hex shaft turns everything whose hex hole fits it. That is certain, whatever the names are."""
        holes = [p for p in self.pieces if p.hole_flats]
        sizes = {p.hole_flats for p in holes}  # a robot has only a few
        fitting: dict[tuple[float, ...], list[Piece]] = {}  # outside of a shaft -> the parts it fits in
        for shaft in (p for p in self.pieces if p.outside_flats):
            outside = shaft.outside_flats
            if outside not in fitting:
                fits = {size for size in sizes if geometry.flats_fit(outside, size)}
                fitting[outside] = [p for p in holes if p.hole_flats in fits]
            for part in geometry.on_axis(shaft.line, fitting[outside], self.same_line):
                if part is not shaft and geometry.overlap(shaft.line, part.line) > geometry.TOUCHING_MM:
                    _join(self.certain, shaft, part)
                    _join(self.together, shaft, part)

    def _join_by_round_shaft(self):
        """Round bores on one round shaft are taken to be fixed to it, unless a bearing is inside."""
        for shaft in (p for p in self.pieces if p.role is Role.SHAFT and not p.outside_flats):
            for gear in geometry.on_axis(shaft.line, self.toothed, self.same_line):
                if (
                    not gear.hole_flats
                    and geometry.passes_through(shaft.line, gear.line)
                    and any(abs(bore - r) <= ROUND_FIT_MM for bore in gear.bores for r, _ in shaft.outsides)
                    and not self._has_bearing(gear)
                    and not self._unread_bearing_near(gear)
                ):
                    _join(self.together, shaft, gear)

    def _has_bearing(self, gear: Piece) -> bool:
        return any(
            geometry.overlap(gear.line, bearing.line) > geometry.TOUCHING_MM
            for bearing in geometry.on_axis(gear.line, self.bearings, self.same_line)
        )

    def _unread_bearing_near(self, gear: Piece) -> bool:
        """A bearing in the same assembly whose position is unknown could be inside this gear."""
        return any(part.role is Role.BEARING and part.place[:-1] == gear.place[:-1] for part in self.lost)

    # --- Step 4: follow the power

    def _pinion(self, motor: Motor) -> Piece | str:
        """The gear or pulley on the motor's own shaft, or why that is not known."""
        if motor.line is None:
            return "the motor's axis could not be read"
        found = [
            p
            for p in geometry.on_axis(motor.line, self.toothed, self.same_line)
            if geometry.overlap(motor.line, p.line) >= PINION_OVERLAP_MM
        ]
        if not found:
            return "no gear or pulley was found on the motor's shaft"
        if len(found) > 1:
            return f"more than one part could be on the motor's shaft: {_listed(found)}"
        pinion = found[0]
        if pinion.fault:
            return f"{pinion.name} is on the motor's shaft, but {pinion.fault}"
        if self._has_bearing(pinion):
            return f"{pinion.name} is on the motor's axis, but it may turn freely on a bearing"
        return pinion

    def _follow(self, motor: Motor, pinion: Piece) -> Route:
        starts = [(m, p) for m, p in self.starts.items() if isinstance(p, Piece) and m is not motor]
        others = {self.groups[p]: m for m, p in starts}
        route = Route(pinion=pinion, last=pinion, groups=[self.groups[pinion]])
        entered_by = None
        while not route.stopped:
            group = route.groups[-1]
            exits = [(p, mesh) for p in group for mesh in self.meshes_of[p] if mesh is not entered_by]
            if len(route.groups) == 2:
                exits = self._without_helpers(route, exits, others)
            if not exits:
                break
            piece, mesh = exits[0]
            target = mesh.other(piece)
            if len(exits) > 1:
                route.stopped = f"it splits there, towards {_listed(m.other(p) for p, m in exits)}"
            elif self.groups[target] in route.groups:
                route.stopped = f"{target.name} leads back to where the power came from"
            elif self.groups[target] in others:
                rival = others[self.groups[target]]
                route.stopped = f"another motor, {rival.name}, joins at {target.name}, so the end is unclear"
            else:
                if self.certain[piece] is not self.certain[route.last]:
                    pair = _listed((route.last, piece))
                    route.assumptions.append(f"gears {pair} are taken to be fixed to the same shaft")
                route.steps.append(mesh.step(piece))
                route.groups.append(self.groups[target])
                route.last, entered_by = target, mesh
        return route

    def _without_helpers(self, route: Route, exits: list, others: dict[Group, Motor]) -> list:
        """Several motors often drive one gear. The pinion of another motor is then no way out."""
        left = []
        for piece, mesh in exits:
            group = self.groups[mesh.other(piece)]
            leads_to = {self.groups[m.other(p)] for p in group for m in self.meshes_of[p]}
            if group in others and leads_to == {route.groups[-1]}:
                route.helpers.append(group)
            else:
                left.append((piece, mesh))
        return left

    # --- Step 5: could the power go on in a way Plank does not see?

    def _doubts(self, motor: Motor, route: Route) -> Iterator[str]:
        """Every reason not to trust the end of this route. Only the first is shown, so this stops there."""
        groups = [*route.groups, *route.helpers]
        known = {piece for group in groups for piece in group}
        for group in groups:
            gears = [p for p in group if p.toothed]
            at_end = group is route.groups[-1]
            around = [p for p in self._near_on_axis(group) if not self._turns_freely(p, group, at_end)]
            yield from self._doubts_about_teeth(gears)
            for part in around:
                if part.toothed and part not in known:
                    yield f"{part.name} is on the same axis and may turn with it"
            yield from self._doubts_about_cut_teeth([*group, *around])
            yield from self._doubts_about_belts([*group, *around], at_end)
            yield from self._doubts_about_motors(motor, gears)
        yield from self._doubts_about_lost_parts(motor, known)
        yield from self._doubts_about_last(route, known)

    def _doubts_about_teeth(self, gears: list[Piece]) -> Iterator[str]:
        for gear in gears:
            if gear.fault:
                yield f"{gear.name} turns with it, but {gear.fault}"
            if gear in self.unclear:
                yield self.unclear[gear]
            yield from self._near_misses(gear)
            for teeth in gear.teeth:
                if all(mesh.teeth_of(gear) != teeth for mesh in self.meshes_of[gear]):
                    if gear.role is Role.PULLEY:
                        yield f"{gear.name} turns with it, and where its belt or chain goes is not certain"
                    else:
                        yield f"nothing was found that the {teeth}T of {gear.name} meshes with"

    def _near_misses(self, gear: Piece) -> Iterator[str]:
        """Gears that almost mesh, and gears of unknown size that may."""
        if gear.fault:
            return
        partners = {mesh.other(gear) for mesh in self.meshes_of[gear]}
        for other in self.neighbours.get(gear, []):
            distance = geometry.apart(gear.line, other.line)
            if other.fault and distance > self.same_line:
                yield f"{other.name} may mesh with {gear.name}, but {other.fault}"
            if other in partners:
                continue
            for rim in gear.rims():
                for other_rim in other.rims():
                    off = abs(distance - rim - other_rim) / MM_PER_INCH
                    inside = abs(distance - abs(rim - other_rim)) / MM_PER_INCH
                    if off <= NEAR_MISS_IN:
                        yield f"{gear.name} almost meshes with {other.name}: {off:.3f} in off or other pitch"
                    elif inside <= NEAR_MISS_IN and distance > self.same_line:
                        yield f"{gear.name} may run inside {other.name}, like in a ring gear"

    @staticmethod
    def _beside(a: Piece, b: Piece) -> bool:
        return geometry.parallel(a.line, b.line) and geometry.overlap(a.line, b.line) > geometry.ROUNDING_MM

    def _near_on_axis(self, group: Group) -> list[Piece]:
        """Other parts on the group's axis that could be fastened to it, directly or through each other.

        Designers leave out shafts and spacers, so parts with a small gap between them count too.
        """
        waiting = [
            p
            for p in geometry.on_axis(group[0].line, self.pieces, PULLEY_OFFSET_MM)  # also placed carelessly
            if p not in group and p.role not in (Role.BEARING, Role.MOTOR)
        ]
        reached, found = list(group), []
        while reached:
            piece = reached.pop()
            near = [p for p in waiting if geometry.overlap(piece.line, p.line) >= -GAP_ON_AXIS_MM]
            waiting = [p for p in waiting if p not in near]
            reached += near
            found += near
        return sorted(found, key=lambda p: p.place)

    def _turns_freely(self, part: Piece, group: Group, at_end: bool) -> bool:
        """Is it certain enough that this part does not turn with the group on the same axis?

        On the way, a bearing inside it is enough, because the power is known to go on through the gears.
        At the end it could be the next step, so there the group's own shaft must pass through it.
        """
        if not part.toothed:
            return False
        if not at_end and self._has_bearing(part):
            return True
        for shaft in (p for p in group if not p.toothed and p.role is not Role.BEARING):
            if not geometry.passes_through(shaft.line, part.line):
                continue
            if self._has_bearing(part):
                return True
            # A round hole that a hex shaft fits through is free too, unless a hub beside it holds it
            loose = any(bore >= flats / 2 for bore in part.bores for flats in shaft.outside_flats)
            hub = any(
                geometry.overlap(p.line, part.line) >= -geometry.TOUCHING_MM
                for p in group
                if p is not shaft and p.role is not Role.BEARING
            )
            if loose and not part.hole_flats and not hub:
                return True
        return False

    def _doubts_about_cut_teeth(self, on_axis: list[Piece]) -> Iterator[str]:
        """Teeth cut into a shaft whose name does not say so: an undriven gear at its edge shows them."""
        shafts = [p for p in on_axis if not p.toothed and p.role is not Role.BEARING]
        for gear in self.toothed:
            if gear.role is not Role.GEAR or gear.fault or gear in self.driven:
                continue
            reach = max(gear.rims()) + CUT_TEETH_MM[1]
            for shaft in shafts:
                if not geometry.within(shaft.line, gear.line, reach) or not self._beside(shaft, gear):
                    continue
                distance = geometry.apart(shaft.line, gear.line)
                if any(CUT_TEETH_MM[0] <= distance - rim <= CUT_TEETH_MM[1] for rim in gear.rims()):
                    yield f"{shaft.name} may have teeth that drive {gear.name}"

    @staticmethod
    def _looks_toothed(part: Piece) -> bool:
        """The tips of teeth cover only part of their circle. A tube or a roller covers all of it."""
        if part.role in (Role.BEARING, Role.MOTOR, Role.BELT) or not part.outsides:
            return False
        radius, area = max(part.outsides)
        return radius >= SMALLEST_TIP_MM and area < 0.5 * math.tau * radius * 2 * part.line.half

    def _doubts_about_belts(self, on_axis: list[Piece], at_end: bool) -> Iterator[str]:
        """A belt around anything on this shaft, such as a roller whose name gives no teeth.

        On the way, a belt that is wider or narrower than the part is around something else on that axis.
        """
        parts = [p for p in on_axis if p.role not in (Role.BEARING, Role.BELT)]
        for belt in (b for b in self.belts if b not in self.used_belts):
            for line, (inner, outer) in zip(belt.lines[:2], belt.round_faces):
                for part in geometry.on_axis(line, parts, PULLEY_OFFSET_MM):
                    size = max((radius for radius, _ in part.outsides), default=0.0)
                    fits = inner - PULLEY_OFFSET_MM <= size <= outer + PULLEY_OFFSET_MM
                    if (
                        (at_end or fits)
                        # At the end, the shaft between them may be missing from the CAD
                        and geometry.overlap(line, part.line) > (-GAP_ON_AXIS_MM if at_end else 0)
                    ):
                        yield f"{belt.name} runs around the same axis, and what it drives is not certain"

    def _doubts_about_motors(self, motor: Motor, gears: list[Piece]) -> Iterator[str]:
        """What looks driven may be the pinion of a motor that Plank could not place."""
        for other in self.motors:
            if other is motor or other.line is None or isinstance(self.starts[other], Piece):
                continue
            for gear in gears:
                if (
                    geometry.collinear(other.line, gear.line, self.same_line)
                    and geometry.overlap(other.line, gear.line) >= -NEAR_MOTOR_MM
                ):
                    yield f"{gear.name} may be on the shaft of another motor, {other.name}"

    def _doubts_about_lost_parts(self, motor: Motor, known: set[Piece]) -> Iterator[str]:
        """Unreadable parts and assemblies that could belong to this drive, by where they are.

        Their names say little, so only a clear bearing is let off: it never passes the power on.
        """
        gears = [p for p in known if p.toothed]
        homes = {p.place[:-1] for p in gears} | {motor.place[:-1]}
        shared = min(homes, key=len)  # the smallest assembly that holds the whole drive
        while not all(_under(home, shared) for home in homes):
            shared = shared[:-1]
        # A drive in the top assembly does not make everything in the robot part of it
        own = {shared} if shared else homes - {()}
        for part in self.lost:
            inside = part.place[:-1] in homes or any(_under(part.place, home) for home in own)
            if part.role is not Role.BEARING and (inside or self._could_touch(part, gears)):
                yield f"'{part.place[-1]}' may belong to this drive, but it could not be read: {part.reason}"

    def _could_touch(self, part: Lost, gears: list[Piece]) -> bool:
        """Is it on the axis of one of these gears, or near enough to mesh? Without a position, it may be."""
        return part.origin is None or any(
            gear.line.across(part.origin) <= PULLEY_OFFSET_MM
            or math.dist(gear.line.middle, part.origin) <= self._size(gear) + UNKNOWN_GEAR_MM
            for gear in gears
        )

    def _doubts_about_last(self, route: Route, known: set[Piece]) -> Iterator[str]:
        """The last driven gear is where a partial ratio would look finished, so look harder there."""
        last = route.last
        same_part = last.document.path == route.pinion.document.path
        if len(route.steps) > 1 and same_part and len(route.groups[-1]) == 1:
            yield f"{last.name} is the same part as the motor's pinion, so it may be another motor's"
        if len(route.steps) > 1 and len(route.groups[-1]) == 1 and not self._has_bearing(last):
            # The only sign of a second motor that Plank does not recognise or could not read
            step = route.steps[-1]
            if step.kind is StepKind.GEARS and step.driven_teeth < step.driving_teeth:
                yield f"{last.name} is a small gear without a shaft, so it may be another motor's pinion"
        for gear in (p for p in self.toothed if p.role is Role.CROSSED_GEAR and p not in self.driven):
            if geometry.axes_meet(last.line, gear.line, PULLEY_OFFSET_MM, UNKNOWN_GEAR_MM, UNKNOWN_GEAR_MM):
                yield f"{gear.name} points at the axis of {last.name}, but nothing that drives it was found"
        if last.role is not Role.GEAR:
            return
        for part in self.pieces:
            if part in known or not self._beside(last, part):
                continue
            if not part.named:
                reach = max(last.rims()) + self._size(part) + NEAR_MISS_IN * MM_PER_INCH
                if self.same_line < geometry.apart(last.line, part.line) <= reach:
                    yield f"{part.name} may mesh with {last.name}, but {part.fault}"
                continue
            if part.toothed or not self._looks_toothed(part):
                continue
            tip = max(radius for radius, _ in part.outsides)
            distance = geometry.apart(last.line, part.line)
            if any(abs(distance - rim - tip) <= 1.5 * MM_PER_INCH / last.pitch for rim in last.rims()):
                yield f"{part.name} may have teeth that mesh with {last.name}"
