"""Turns an assembly that is open in Inventor into a CadReading.

The tested facts behind each step are in docs/inventor-test-results.md.
"""

import hashlib
import re
from collections import Counter
from pathlib import Path

from plank.host.inventor.calls import (
    ANYTHINGS,
    ASSEMBLY,
    INTEGERS,
    NUMBER,
    NUMBERS,
    PART,
    TEXTS,
    Attempts,
    ask,
    ask_several,
    each,
)
from plank.host.inventor.reader import InventorError
from plank.host.inventor.shape_cache import ShapeCache
from plank.host.inventor.shapes import FlatFace, RoundFace, axes_of
from plank.host.inventor.tidy import tidy, tidy_vector
from plank.shared import units
from plank.shared.extraction import (
    Axis,
    CadReading,
    Document,
    DocumentKind,
    Inertia,
    JointReading,
    MassProperties,
    MissingFile,
    Occurrence,
    Parameter,
    Transform,
)
from plank.shared.schema import NotExtracted
from plank.shared.units import UnitKind

PLANE, CYLINDER = 5890, 5891  # kPlaneSurface, kCylinderSurface
VIRTUAL_COMPONENT = 100675072  # kVirtualComponentDefinitionObject
UP_TO_DATE = 11778  # kUpToDateHealth
# Inventor reports no error for these: the part simply lacks the feature, and its mass is wrong
# kDriverLostHealth, kInErrorHealth, kCannotComputeHealth, kInconsistentHealth, kInvalidLimitsHealth
BROKEN = {11780, 11781, 11783, 11786, 11789}
JOINT_TYPES = {
    102401: "rigid",
    102402: "rotational",
    102403: "slider",
    102404: "cylindrical",
    102405: "planar",
    102406: "ball",
}

SUMMARY = "{F29F85E0-4FF9-1068-AB91-08002B27B3D9}"
DESIGN = "{32853F0F-3444-11D1-9E93-0060B03C1CA6}"
CUSTOM = "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}"
KEPT_PROPERTIES = {
    SUMMARY: {"Revision Number"},
    DESIGN: {"Part Number", "Description", "Stock Number", "Vendor"},
}
# The other properties hold mostly names and dates. A custom one is kept unless it is named like these
ABOUT_PEOPLE = re.compile(
    r"author|designer|drawn|engineer|checked|approved|manager|user|saved|e-?mail|date", re.IGNORECASE
)


def read_assembly(
    document, workspace: Path, shapes: ShapeCache, inertia_sign: int
) -> tuple[CadReading, dict[str, int]]:
    """`document` is the open top assembly. `inertia_sign` is explained in self_test.py.

    Also gives the design's own parts with features that Inventor cannot compute, and how many.
    """
    reader = _Reader(workspace.resolve(), shapes, inertia_sign)
    return reader.read(document), reader.broken


class _Reader:
    def __init__(self, workspace: Path, shapes: ShapeCache, inertia_sign: int):
        self.workspace = workspace
        self.shapes = shapes
        self.inertia_sign = inertia_sign
        self.attempts = Attempts()
        self.hashes: dict[str, str] = {}  # path in the workspace -> sha256
        self.documents: dict[str, Document | NotExtracted] = {}  # by Inventor's full name
        self.occurrences: list[Occurrence] = []
        self.missing: Counter[str] = Counter()
        self.design = ""  # the folder of the top assembly
        self.broken: dict[str, int] = {}

    def read(self, top) -> CadReading:
        name = ask(top, "Document.FullDocumentName")
        self.design = self._in_workspace(_split(name)[0]).split("/", 1)[0]
        self.documents[name] = self._document(top, name)
        if isinstance(self.documents[name], NotExtracted):
            raise InventorError(f"The top assembly could not be read. {self.documents[name].not_extracted}")
        definition = ask(top, "AssemblyDocument.ComponentDefinition")
        self._walk(ask(definition, "AssemblyComponentDefinition.Occurrences"), ())
        self.attempts.check()
        return CadReading(
            top_assembly=self.documents[name].key,
            documents=[d for d in self.documents.values() if isinstance(d, Document)],
            occurrences=self.occurrences,
            missing_files=[MissingFile(name=name, placements=count) for name, count in self.missing.items()],
        )

    # --- Placed parts and assemblies ---

    def _walk(self, occurrences, above: tuple[str, ...]) -> None:
        """Every active one, at every depth. Suppressed ones are switched off: they are not in the machine."""
        for occurrence in each(occurrences):
            # Without these two nothing can be said about it, so a failure here must not pass quietly
            if ask(occurrence, "ComponentOccurrence.Suppressed"):
                continue
            path = (*above, ask(occurrence, "ComponentOccurrence.Name"))
            where = " > ".join(path)
            document = self.attempts.read("a placed part's file", where, lambda o=occurrence: self._used(o))
            transform = self.attempts.read("a position", where, lambda o=occurrence: _transform(o))
            self.occurrences.append(
                Occurrence(
                    path=path,
                    document=document.key if isinstance(document, Document) else document,
                    transform=transform,
                )
            )
            if isinstance(document, Document) and document.kind is DocumentKind.ASSEMBLY:
                self._walk(ask(occurrence, "ComponentOccurrence.SubOccurrences"), path)

    def _used(self, occurrence) -> Document | NotExtracted:
        """The document of one placed copy, read the first time that it is met."""
        reference = ask(occurrence, "ComponentOccurrence.ReferencedDocumentDescriptor")
        if reference is None:
            definition = ask(occurrence, "ComponentOccurrence.Definition")
            virtual = ask(definition, "ComponentDefinition.Type") == VIRTUAL_COMPONENT
            reason = "it is a virtual component" if virtual else "Inventor names no file for it"
            return NotExtracted(not_extracted=f"{reason}, so it has no file")
        name = ask(reference, "DocumentDescriptor.FullDocumentName")
        # First of all, because a missing part answers other questions too, for example with a mass of 0
        if ask(reference, "DocumentDescriptor.ReferenceMissing"):
            file = re.split(r"[\\/]", _split(name)[0])[-1]
            self.missing[file] += 1
            return NotExtracted(not_extracted=f"the file '{file}' is missing")
        if name not in self.documents:
            document = ask(reference, "DocumentDescriptor.ReferencedDocument")
            self.documents[name] = (
                NotExtracted(not_extracted="Inventor did not load its file")
                if document is None
                else self._document(document, name)
            )
        return self.documents[name]

    # --- Files ---

    def _document(self, document, name: str) -> Document | NotExtracted:
        file, state = _split(name)
        path = self._in_workspace(file)
        return self.attempts.read("a file's contents", path, lambda: self._contents(document, path, state))

    def _in_workspace(self, file: str) -> str:
        try:
            return Path(file).resolve().relative_to(self.workspace).as_posix()
        except ValueError:
            raise InventorError(outside(file, self.workspace)) from None

    def _contents(self, document, path: str, state: str | None) -> Document:
        kind = ask(document, "Document.DocumentType")
        if kind not in (PART, ASSEMBLY):
            raise ValueError(f"it is neither a part nor an assembly, but type {kind}")
        if path not in self.hashes:
            with (self.workspace / path).open("rb") as file:
                self.hashes[path] = hashlib.file_digest(file, "sha256").hexdigest()
        where = f"{path}<{state}>" if state else path
        is_part = kind == PART
        owner = "PartComponentDefinition" if is_part else "AssemblyComponentDefinition"
        definition = ask(document, f"{'Part' if is_part else 'Assembly'}Document.ComponentDefinition")
        if is_part and path.startswith(f"{self.design}/"):
            self._note_broken(definition, path, where)
        material = self.attempts.read("a material", where, lambda: _material(definition)) if is_part else None
        return Document(
            path=path,
            model_state=state,
            kind=DocumentKind.PART if is_part else DocumentKind.ASSEMBLY,
            sha256=self.hashes[path],
            material=material,
            mass=self._mass(definition, owner, where),
            parameters=self._parameters(definition, owner, where),
            properties=self.attempts.read("properties", where, lambda: _properties(document)),
            joints=[] if is_part else self._joints(definition, where),
            axes=self._axes(definition, path, state, where) if is_part else None,
            needs_update=bool(ask(document, "Document.RequiresUpdate")),
        )

    def _note_broken(self, definition, path: str, where: str) -> None:
        found = self.attempts.read("the features of a part", where, lambda: _broken_features(definition))
        if found and not isinstance(found, NotExtracted):
            self.broken[path] = max(found, self.broken.get(path, 0))  # one file in several model states

    def _mass(self, definition, owner: str, where: str) -> MassProperties:
        read = self.attempts.read
        properties = read("mass properties", where, lambda: ask(definition, f"{owner}.MassProperties"))
        if isinstance(properties, NotExtracted):
            return MassProperties(
                mass_kg=properties,
                overridden=properties,
                center_of_mass_mm=properties,
                inertia_kg_mm2=properties,
            )
        return MassProperties(
            mass_kg=read("a mass", where, lambda: _mass(properties)),
            overridden=read("who set it", where, lambda: ask(properties, "MassProperties.MassOverridden")),
            center_of_mass_mm=read("a centre of mass", where, lambda: _center_of_mass(properties)),
            inertia_kg_mm2=read("an inertia", where, lambda: inertia(properties, self.inertia_sign)),
        )

    def _parameters(self, definition, owner: str, where: str) -> list[Parameter]:
        """Those that a designer added. Inventor's own dimensions are in another list."""
        everything = ask(definition, f"{owner}.Parameters")
        found = []
        for parameter in each(ask(everything, "Parameters.UserParameters")):
            name = ask(parameter, "UserParameter.Name")
            unit = ask(parameter, "UserParameter.Units")
            value = self.attempts.read(
                "a parameter", f"{where}: {name}", lambda p=parameter, u=unit: _value(p, u)
            )
            found.append(
                Parameter(
                    name=name,
                    expression=ask(parameter, "UserParameter.Expression"),
                    unit=unit,
                    kind=units.kind_of(unit),
                    value=value,
                )
            )
        return found

    def _joints(self, definition, where: str) -> list[JointReading]:
        found = []
        for joint in each(ask(definition, "AssemblyComponentDefinition.Joints")):
            if ask(joint, "AssemblyJoint.Suppressed"):
                continue
            name = ask(joint, "AssemblyJoint.Name")
            read = self.attempts.read("a joint", f"{where}: {name}", lambda j=joint, n=name: _joint(j, n))
            if isinstance(read, NotExtracted):
                reason = f"not extracted: {read.not_extracted}"
                read = JointReading(name=name, type=reason, occurrence_a=None, occurrence_b=None)
            found.append(read)
        return found

    def _axes(self, definition, path: str, state: str | None, where: str) -> list[Axis] | NotExtracted:
        known = self.shapes.get(self.hashes[path], state)
        if known is not None:
            return known
        axes = self.attempts.read("the shape of a part", where, lambda: _axes(definition))
        if not isinstance(axes, NotExtracted):
            self.shapes.put(self.hashes[path], state, axes)
        return axes


def outside(file: str, workspace: Path) -> str:
    return (
        f"Inventor used '{file}', which is outside this version's folder {workspace}. The result would not be"
        " the version that was pushed."
    )


# --- Single values. These fail freely: the caller turns that into NotExtracted ---


def _split(full_name: str) -> tuple[str, str | None]:
    """Inventor writes the model state after the path: C:\\CAD\\Gear.ipt<14T>. Windows forbids < in a name."""
    file, _, state = full_name.partition("<")
    return file, state.removesuffix(">") or None


def _transform(occurrence) -> Transform:
    matrix = ask(occurrence, "ComponentOccurrence.Transformation")
    cells = ask_several(matrix, "Matrix.GetMatrixData", NUMBERS)
    if len(cells) == 1:  # one array can come alone or wrapped, depending on pywin32
        cells = cells[0]
    rows = [cells[start : start + 4] for start in (0, 4, 8)]
    return Transform(
        rotation=tuple(tidy_vector(row[:3]) for row in rows),
        translation_mm=tidy_vector(units.length_from_inventor(row[3]) for row in rows),
    )


def _broken_features(definition) -> int:
    features = each(ask(definition, "PartComponentDefinition.Features"))
    return sum(ask(feature, "PartFeature.HealthStatus") in BROKEN for feature in features)


def _material(definition) -> str:
    return ask(ask(definition, "PartComponentDefinition.Material"), "Material.Name")


def _mass(properties) -> float:
    mass = tidy(ask(properties, "MassProperties.Mass"))
    if mass < 0:
        raise ValueError(f"it gave a mass below 0 ({mass:g} kg)")
    return mass


def _center_of_mass(properties):
    point = ask(properties, "MassProperties.CenterOfMass")
    return tidy_vector(units.length_from_inventor(ask(point, f"Point.{letter}")) for letter in "XYZ")


def inertia(properties, sign: int) -> Inertia:
    """`sign` makes xy, yz and xz entries of the inertia matrix, whatever this Inventor is set to."""
    values = ask_several(properties, "MassProperties.XYZMomentsOfInertia", *[NUMBER] * 6)
    xx, yy, zz, xy, yz, xz = (units.inertia_from_inventor(value) for value in values)
    return Inertia(
        xx=tidy(xx), yy=tidy(yy), zz=tidy(zz), xy=tidy(xy * sign), yz=tidy(yz * sign), xz=tidy(xz * sign)
    )


def _value(parameter, unit: str) -> bool | float | str:
    kind = units.kind_of(unit)
    if kind is UnitKind.OTHER:
        raise ValueError(f"Plank does not know the unit '{unit}'")
    if ask(parameter, "UserParameter.HealthStatus") != UP_TO_DATE:
        raise ValueError("Inventor marks it as out of date or wrong")
    value = ask(parameter, "UserParameter.Value")
    if kind in (UnitKind.TEXT, UnitKind.BOOLEAN):
        return value
    return tidy(units.number_from_inventor(float(value), kind))


def _properties(document) -> dict[str, str]:
    """Part number and the like. Never people's names or dates, which say nothing about the machine."""
    chosen, custom = {}, {}
    for collection in each(ask(document, "Document.PropertySets")):
        kind = ask(collection, "PropertySet.InternalName").upper()
        if kind != CUSTOM and kind not in KEPT_PROPERTIES:
            continue
        _, names, values = ask_several(collection, "PropertySet.GetPropertyInfo", INTEGERS, TEXTS, ANYTHINGS)
        for name, value in zip(names, values):
            text = _as_text(value)
            if not name or not text:  # a file without custom properties gives one without a name
                continue
            if kind == CUSTOM and not ABOUT_PEOPLE.search(name):
                custom[name] = text
            elif name in KEPT_PROPERTIES.get(kind, ()):
                chosen[name] = text
    return custom | chosen


def _as_text(value) -> str | None:
    if isinstance(value, bool | int | str):
        return str(value).strip()
    if isinstance(value, float):
        return f"{tidy(value):.12g}"
    return None  # a date, a picture or nothing


def _joint(joint, name: str) -> JointReading:
    kind = ask(ask(joint, "AssemblyJoint.Definition"), "AssemblyJointDefinition.JointType")
    kind = JOINT_TYPES.get(kind, f"unknown ({kind})")
    if ask(joint, "AssemblyJoint.HealthStatus") != UP_TO_DATE:
        kind += ", but Inventor marks it as out of date or wrong"
    one, two = (ask(joint, f"AssemblyJoint.Occurrence{side}") for side in ("One", "Two"))
    return JointReading(name=name, type=kind, occurrence_a=_path_of(one), occurrence_b=_path_of(two))


def _path_of(occurrence) -> tuple[str, ...] | None:
    if occurrence is None:
        return None
    above = each(ask(occurrence, "ComponentOccurrence.OccurrencePath"))
    return tuple(ask(one, "ComponentOccurrence.Name") for one in above)


def _axes(definition) -> list[Axis]:
    """Ask for every face once. This is the slow part: one part can have thousands."""
    rounds, flats = [], []
    for body in each(ask(definition, "PartComponentDefinition.SurfaceBodies")):
        for face in each(ask(body, "SurfaceBody.Faces")):
            kind = ask(face, "Face.SurfaceType")
            if kind == CYLINDER:
                rounds.append(_round_face(face))
            elif kind == PLANE:
                flats.append(_flat_face(face))
    if not rounds:
        return []
    box = ask_several(ask(definition, "PartComponentDefinition.RangeBox"), "Box.GetBoxData", NUMBERS, NUMBERS)
    return axes_of(rounds, flats, tuple(_mm(corner) for corner in box))


def _round_face(face) -> RoundFace:
    geometry = ask(face, "Face.Geometry")
    point, direction, radius = ask_several(geometry, "Cylinder.GetCylinderData", NUMBERS, NUMBERS, NUMBER)
    area = ask(ask(face, "Face.Evaluator"), "SurfaceEvaluator.Area")
    return RoundFace(
        point=_mm(point),
        direction=direction,
        radius=units.length_from_inventor(radius),
        area=units.length_from_inventor(units.length_from_inventor(area)),  # cm2 to mm2
        # Tested on about 70 parts: reversed is an outside, not reversed is a hole
        hole=not ask(face, "Face.IsParamReversed"),
    )


def _flat_face(face) -> FlatFace:
    point, normal = ask_several(ask(face, "Face.Geometry"), "Plane.GetPlaneData", NUMBERS, NUMBERS)
    turn = -1 if ask(face, "Face.IsParamReversed") else 1
    return FlatFace(point=_mm(point), outward=tuple(turn * part for part in normal))


def _mm(point):
    return tuple(units.length_from_inventor(value) for value in point)
