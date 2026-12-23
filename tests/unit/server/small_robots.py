"""Builds small invented robots for the tests of the renderer."""

import hashlib

from plank.server.cache import Release, render
from plank.shared.extraction import (
    Document,
    Extraction,
    Inertia,
    MassProperties,
    Occurrence,
    Parameter,
    Transform,
)
from plank.shared.schema import NotExtracted

ROBOT = "27ABC Robot"
LIBRARY = "FRC Parts Library"
UPRIGHT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
RELEASE = Release(pushed_by="designer-a", libraries=[])


def missing(reason: str) -> NotExtracted:
    return NotExtracted(not_extracted=reason)


def document(path: str, kg=1.0, typed_in=False, material="Steel", **more) -> Document:
    """A path without a library folder is inside the robot's own folder."""
    is_part = path.lower().endswith(".ipt")
    return Document(
        path=path if path.startswith(LIBRARY) else f"{ROBOT}/{path}",
        kind="part" if is_part else "assembly",
        sha256=hashlib.sha256(path.encode()).hexdigest(),
        material=material if is_part else None,
        mass=MassProperties(
            mass_kg=kg,
            overridden=typed_in,
            center_of_mass_mm=(1.0, 2.0, 3.0),
            inertia_kg_mm2=Inertia(xx=1.0, yy=2.0, zz=3.0, xy=0.0, yz=0.0, xz=0.0),
        ),
        **more,
    )


def number(name: str, value: float, unit="ul", kind="none") -> Parameter:
    return Parameter(name=name, expression=f"{value:g} {unit}", unit=unit, kind=kind, value=value)


def text(name: str, value: str) -> Parameter:
    return Parameter(name=name, expression=value, unit="Text", kind="text", value=value)


def placed(path: str, what: Document | NotExtracted, at=(0.0, 0.0, 0.0)) -> Occurrence:
    """`path` is written as "Arm:1 > Plate:1"."""
    return Occurrence(
        path=tuple(path.split(" > ")),
        document=what if isinstance(what, NotExtracted) else what.key,
        transform=Transform(rotation=UPRIGHT, translation_mm=at),
    )


def robot(top: Document, documents=(), occurrences=(), **more) -> Extraction:
    return Extraction(
        top_assembly=top.key,
        documents=[top, *documents],
        occurrences=list(occurrences),
        project="demo",
        version="v0013",
        manifest_sha256="0" * 64,
        extractor_version="0.1.0",
        inventor_build="fake",
        **more,
    )


def cad_md(extraction: Extraction, convention) -> str:
    return render(extraction, RELEASE, convention)["CAD.md"]


def section(markdown: str, title: str) -> str:
    """The part under one ## heading."""
    return markdown.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


def row(markdown: str, start: str) -> list[str]:
    """The cells of the first table row whose first cell starts with `start`."""
    line = next(line for line in markdown.splitlines() if line.startswith(f"| {start}"))
    return line.removeprefix("| ").removesuffix(" |").split(" | ")
