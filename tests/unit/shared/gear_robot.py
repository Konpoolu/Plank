"""Small invented machines for the gear tests. Sizes in mm; every part turns about its own z axis."""

import math
from dataclasses import dataclass, field, replace

from plank.shared.extraction import (
    Axis,
    CadReading,
    Cylinder,
    Document,
    Flats,
    MassProperties,
    Occurrence,
    Parameter,
    Transform,
)
from plank.shared.schema import NotExtracted

UPRIGHT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
ALONG_X = ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0))  # turns a part's z axis into the x axis
TOP = "27ABC Robot/27ABC-000 Robot.iam"
GEARS = "FRC Parts Library/Gears"
MOTORS = "FRC Parts Library/Electronics/Motors"
HEX, OTHER_HEX = 12.7, 9.525
UNKNOWN = NotExtracted(not_extracted="not read")
MASS = MassProperties(mass_kg=UNKNOWN, overridden=UNKNOWN, center_of_mass_mm=UNKNOWN, inertia_kg_mm2=UNKNOWN)


def spacing(teeth: float, pitch: float = 20, off_in: float = 0.003) -> float:
    """Distance between two axes whose gears have this many teeth together, with the usual clearance."""
    return (teeth / (2 * pitch) + off_in) * 25.4


@dataclass(frozen=True)
class Part:
    """One placed part. `at` is the middle of its axis."""

    file: str
    at: tuple[float, float, float] = (0.0, 0.0, 0.0)
    length: float = 12.0
    turn: tuple = UPRIGHT
    cylinders: tuple[tuple[float, bool], ...] = ()  # radius, and True for a hole
    flats: tuple[tuple[float, bool], ...] = ()
    state: str | None = None
    parameters: dict[str, float | Parameter] = field(default_factory=dict)
    copy: int = 1
    under: tuple[str, ...] = ()
    axes: object = None  # overrides the axis made from the sizes above
    missing: bool = False  # Inventor did not find the file

    @property
    def place(self) -> tuple[str, ...]:
        return (*self.under, f"{self.file.rsplit('/', 1)[-1].removesuffix('.ipt')}:{self.copy}")


def gear(name: str, at, *, hex_bore: float | None = HEX, bore=4.0, folder=GEARS, **more) -> Part:
    flats = ((hex_bore, True),) if hex_bore else ()
    return Part(f"{folder}/{name}.ipt", at, cylinders=((bore, True),), flats=flats, **more)


def motor(at, *, name: str = "Example Motor", length: float = 60.0, **more) -> Part:
    """`at` is where its pinion sits: the motor hangs below, and its shaft goes through the pinion."""
    sideways = more.get("turn") == ALONG_X
    down = length / 2 - 6
    middle = (at[0] - down, at[1], at[2]) if sideways else (at[0], at[1], at[2] - down)
    return Part(f"{MOTORS}/{name}.ipt", middle, length, cylinders=((20.0, False),), **more)


def shaft(at, length: float, *, name="27ABC-300-009 Hex Shaft", hex_size: float | None = HEX, **more) -> Part:
    flats = ((hex_size, False),) if hex_size else ()
    radius = hex_size / 2 if hex_size else more.pop("radius", 4.0)
    return Part(f"27ABC Robot/{name}.ipt", at, length, cylinders=((radius, False),), flats=flats, **more)


def bearing(at, **more) -> Part:
    return Part("FRC Parts Library/Bearings/Example Bearing.ipt", at, 8.0, cylinders=((14.0, False),), **more)


def number(name: str, value: float) -> Parameter:
    return Parameter(name=name, expression=f"{value:g} ul", unit="ul", kind="none", value=float(value))


def _document(part: Part) -> Document:
    if part.axes is not None:
        axes = part.axes
    else:
        area = math.tau * part.length
        axes = [
            Axis(
                point_mm=(0.0, 0.0, 0.0),
                direction=(0.0, 0.0, 1.0),
                start_mm=-part.length / 2,
                end_mm=part.length / 2,
                cylinders=[Cylinder(radius_mm=r, area_mm2=area * r, hole=hole) for r, hole in part.cylinders],
                flats=[Flats(across_mm=size, count=6, hole=hole) for size, hole in part.flats],
            )
        ]
    parameters = [p if isinstance(p, Parameter) else number(n, p) for n, p in part.parameters.items()]
    return Document(
        path=part.file,
        model_state=part.state,
        kind="part",
        sha256="0" * 64,
        material="Steel",
        mass=MASS,
        parameters=parameters,
        axes=axes,
    )


def _assembly(path: str, parameters: dict[str, float]) -> Document:
    values = [number(name, value) for name, value in parameters.items()]
    return Document(path=path, kind="assembly", sha256="0" * 64, material=None, mass=MASS, parameters=values)


def moved(parts: list[Part], under: str, quarter_turns: int = 0, shift=(0.0, 0.0, 0.0)) -> list[Part]:
    """Put parts into an assembly, turned about the z axis and shifted."""
    c, s = [(1, 0), (0, 1), (-1, 0), (0, -1)][quarter_turns % 4]
    turn = ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))

    def apply(vector):
        return tuple(sum(a * b for a, b in zip(row, vector)) for row in turn)

    result = []
    for part in parts:
        at = tuple(a + b for a, b in zip(apply(part.at), shift))
        columns = [apply(column) for column in zip(*part.turn)]
        result.append(replace(part, at=at, turn=tuple(zip(*columns)), under=(under, *part.under)))
    return result


def make_reading(*parts: Part, parameters: dict[str, dict[str, float]] | None = None) -> CadReading:
    """`parameters` are those of assemblies, by file name without ending. "27ABC-000 Robot" is the top one."""
    parameters = parameters or {}
    documents = {TOP: _assembly(TOP, parameters.get("27ABC-000 Robot", {}))}
    occurrences = {}
    for part in parts:
        for depth in range(1, len(part.under) + 1):
            place = part.under[:depth]
            name = place[-1].rsplit(":", 1)[0]
            path = f"{MOTORS if 'Motor' in name else '27ABC Robot'}/{name}.iam"
            documents.setdefault(path, _assembly(path, parameters.get(name, {})))
            still = Transform(rotation=UPRIGHT, translation_mm=(0.0, 0.0, 0.0))
            occurrences[place] = Occurrence(path=place, document=path, transform=still)
        document = _document(part)
        if not part.missing:
            documents.setdefault(document.key, document)
        assert part.place not in occurrences, f"{part.place} is used twice: give it another `copy`"
        occurrences[part.place] = Occurrence(
            path=part.place,
            document=UNKNOWN if part.missing else document.key,
            transform=Transform(rotation=part.turn, translation_mm=part.at),
        )
    return CadReading(top_assembly=TOP, documents=[*documents.values()], occurrences=[*occurrences.values()])
