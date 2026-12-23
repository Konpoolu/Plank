"""What is read from Inventor: the contract between host, server and simulation.

Units are always mm, degrees, kg and kg*mm2. A value that could not be read is a NotExtracted with the
reason. docs/cad-cache-format.md explains how this becomes CAD.md.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from plank.shared.paths import RelativePath
from plank.shared.schema import Many, Names, NotExtracted, ProjectId, Schema, Sha256, VersionId
from plank.shared.units import UnitKind

Vector = tuple[float, float, float]
Mass = Annotated[float, Field(ge=0)]
Count = Annotated[int, Field(ge=1)]
MOST_AXES = 4  # a plate can have hundreds, and only the largest matter


class Parameter(Schema):
    """An Inventor user parameter."""

    name: str
    expression: str  # as the designer typed it
    unit: str  # Inventor's name for the unit, such as "in"
    kind: UnitKind
    value: StrictBool | float | str | NotExtracted  # in Plank's units, so not necessarily in `unit`

    @model_validator(mode="after")
    def _check(self):
        if isinstance(self.value, NotExtracted):
            return self
        if self.kind is UnitKind.OTHER:
            raise ValueError(f"{self.name}: a unit Plank cannot convert must be NotExtracted")
        wanted = {UnitKind.TEXT: str, UnitKind.BOOLEAN: bool}.get(self.kind, float)
        if type(self.value) is not wanted:
            raise ValueError(f"{self.name}: the value does not fit the kind '{self.kind}'")
        return self


class Inertia(Schema):
    """About the centre of mass, along the document's own axes, in kg*mm2.

    The order Inventor returns is xx, yy, zz, xy, yz, xz. The last three are entries of the inertia matrix
    as they stand: xy is minus the integral of x*y dm, so do not change the sign again. Both were checked
    against a hand calculation (docs/inventor-test-results.md).
    """

    xx: float
    yy: float
    zz: float
    xy: float
    yz: float
    xz: float


class MassProperties(Schema):
    mass_kg: Mass | NotExtracted  # as calculated by Inventor, not a measured weight
    overridden: bool | NotExtracted  # someone typed the mass in by hand
    center_of_mass_mm: Vector | NotExtracted  # in the document's own coordinates
    inertia_kg_mm2: Inertia | NotExtracted


class Cylinder(Schema):
    """Round faces with one radius around an axis."""

    radius_mm: Annotated[float, Field(gt=0)]
    area_mm2: Annotated[float, Field(gt=0)]
    hole: bool  # True for a bore, False for an outside


class Flats(Schema):
    """Flat faces at one distance around an axis, such as the six sides of a hex shaft or of its bore."""

    across_mm: Annotated[float, Field(gt=0)]  # twice the distance from the axis to one face
    count: Count
    hole: bool


class Axis(Schema):
    """A line that round faces of a part share, in the part's own coordinates."""

    point_mm: Vector
    direction: Vector  # length 1
    start_mm: float  # where the whole part begins and ends along the direction, measured from point_mm
    end_mm: float
    cylinders: Many[Cylinder] = []
    flats: Many[Flats] = []


class JointReading(Schema):
    """An Inventor joint. Each side is the path of an occurrence below this assembly."""

    name: str
    type: str  # Inventor's name for it
    occurrence_a: Names | None  # None when that side is fixed to the assembly itself
    occurrence_b: Names | None


class DocumentKind(StrEnum):
    PART = "part"
    ASSEMBLY = "assembly"


class Document(Schema):
    """One file that the top assembly uses, in one model state."""

    path: RelativePath  # from the workspace, so it starts with the project or library folder
    model_state: str | None = None  # None when the file has only one
    kind: DocumentKind
    sha256: Sha256
    material: str | NotExtracted | None  # None for an assembly
    mass: MassProperties
    parameters: Many[Parameter] = []
    # Chosen iProperties, such as "Part Number". Never people's names. NotExtracted comes first here, because
    # its JSON is also a valid dict, and the reason would come back as a property
    properties: NotExtracted | dict[str, str] = {}
    joints: Many[JointReading] = []
    # Largest round area first: that is the axis a gear, motor or shaft turns about. Counting faces instead
    # gave the wrong axis for bevel gears. At most MOST_AXES; None for an assembly
    axes: Many[Axis] | NotExtracted | None = None
    needs_update: bool = False  # saved without its last update, so its values may be older than its design

    @property
    def key(self) -> str:
        """Unique name. A file used in two model states gives two documents."""
        return f"{self.path}<{self.model_state}>" if self.model_state else self.path

    @property
    def file_name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @model_validator(mode="after")
    def _check(self):
        names = [p.name for p in self.parameters]
        if len(names) != len(set(names)):
            raise ValueError(f"{self.path}: a parameter is listed twice")
        self.parameters.sort(key=lambda p: p.name)
        self.joints.sort(key=lambda j: j.name)
        return self


class Transform(Schema):
    """Position in the top assembly: point_top = rotation x point_own + translation."""

    rotation: tuple[Vector, Vector, Vector]  # rows
    translation_mm: Vector


class Occurrence(Schema):
    """One placed copy of a document. Suppressed copies are left out."""

    path: Annotated[Names, Field(min_length=1)]  # names from the top assembly down
    document: str | NotExtracted  # Document.key. A virtual component and a missing file have none
    transform: Transform | NotExtracted


class MissingFile(Schema):
    """A file that an active occurrence uses but Inventor could not find."""

    name: str  # file name only: the saved path belongs to someone else's PC
    placements: Count


class Violation(Schema):
    """One broken naming or parameter rule. A warning: it never blocks a version."""

    rule: str  # short fixed name, such as "missing-parameter"
    file: str | None  # workspace path, or None when no single file is at fault
    message: str


class CadReading(Schema):
    """Everything one read of a top assembly gives."""

    top_assembly: str  # Document.key
    documents: Many[Document]
    occurrences: Many[Occurrence]
    missing_files: Many[MissingFile] = []

    @property
    def project_folder(self) -> str:
        """Files in this workspace folder belong to the project. All others come from libraries."""
        return self.top_assembly.split("/")[0]

    def in_project(self, document: Document) -> bool:
        return document.path.split("/")[0] == self.project_folder

    @model_validator(mode="after")
    def _check_reading(self):
        keys = {d.key for d in self.documents}
        if len(keys) != len(self.documents):
            raise ValueError("a document is listed twice")
        if self.top_assembly not in keys:
            raise ValueError(f"top assembly '{self.top_assembly}' is not in the documents")
        if len({o.path for o in self.occurrences}) != len(self.occurrences):
            raise ValueError("an occurrence is listed twice")
        for occurrence in self.occurrences:
            if isinstance(occurrence.document, str) and occurrence.document not in keys:
                where = " > ".join(occurrence.path)
                raise ValueError(f"'{where}' uses unknown document '{occurrence.document}'")
        # Sorted, so that the order Inventor lists things in never changes the output
        self.documents.sort(key=lambda d: d.key)
        self.occurrences.sort(key=lambda o: o.path)
        self.missing_files.sort(key=lambda f: (f.name, f.placements))
        return self


# --- Worked out from a reading by plank.shared.gears, never read from Inventor ------------------------

Place = Annotated[Names, Field(min_length=1)]  # Occurrence.path


class StepKind(StrEnum):
    GEARS = "gears"  # parallel axes
    CROSSED_GEARS = "crossed gears"  # axes at a right angle
    BELT = "belt"


class DriveStep(Schema):
    """One part turning the next. The order follows the power, away from the motor."""

    kind: StepKind
    driving: Place
    driven: Place
    driving_teeth: Count  # real teeth, never the centre-distance ones
    driven_teeth: Count


class DriveTrain(Schema):
    """What one placed motor turns. Every motor has one, also when nothing could be worked out."""

    motor: Place
    has_gearbox: bool  # sold with its own gearbox: the ratio starts at the gearbox output
    steps: Many[DriveStep]  # kept as far as they are certain, also when the ratio is NotExtracted
    ratio: Annotated[float, Field(gt=0)] | NotExtracted  # motor turns per turn of the last driven part
    assumptions: Many[str] = []  # shown beside the ratio, such as which parts were taken to share a shaft


class RatioSource(StrEnum):
    PARAMETER = "parameter"  # the gears could not confirm it
    CONFIRMED = "parameter, confirmed by gears"
    DISAGREES = "parameter, but the gears disagree"
    GEARS = "worked out from gears"


class NamedMotor(Schema):
    """A NAME from parameters such as MOTOR_<NAME>_PORT, matched with a placed motor."""

    name: str
    file: RelativePath  # where its parameters are
    port: float | str | NotExtracted
    motor: Place | NotExtracted  # NotExtracted when more than one motor could be meant
    ratio: Annotated[float, Field(gt=0)] | NotExtracted
    ratio_source: RatioSource | None  # None when there is no ratio
    ratio_from_gears: Annotated[float, Field(gt=0)] | NotExtracted


class Drives(Schema):
    trains: Many[DriveTrain] = []
    motors: Many[NamedMotor] = []
    meshes: Many[DriveStep] = []  # every pair found, also those no motor reaches; its order means nothing

    @model_validator(mode="after")
    def _sort(self):
        self.trains.sort(key=lambda t: t.motor)
        self.motors.sort(key=lambda m: m.name)
        self.meshes.sort(key=lambda m: (m.driving, m.driven, m.driving_teeth, m.driven_teeth))
        return self


class Extraction(CadReading):
    """The complete `extraction.json` for one version."""

    schema_version: Literal[1] = 1
    project: ProjectId
    version: VersionId
    manifest_sha256: Sha256
    extractor_version: str
    inventor_build: str
    drives: Drives = Drives()
    violations: Many[Violation] = []
