"""Measures a block of known size before every job.

Inventor has a setting for the sign of xy, yz and xz in an inertia (UseNegativeIntegralForInertialProperties).
People can change it, and a wrong sign looks like a right one. So look at what this Inventor really answers
for a wedge that can be worked out by hand, instead of trusting the setting.
"""

import math

from plank.host.inventor.calls import PART
from plank.host.inventor.reader import InventorError
from plank.host.inventor.reading import inertia
from plank.shared.extraction import Inertia

# A wedge: a right-angled triangle, pulled up
LONG, WIDE, HIGH = 6.0, 3.0, 1.0  # cm
JOIN, UPWARDS = 20481, 20993  # kJoinOperation, kPositiveExtentDirection


def inertia_sign(app) -> int:
    """1 if this Inventor gives entries of the inertia matrix, -1 if it gives the plain integrals."""
    document = app.Documents.Add(PART, "", False)
    try:
        properties = _wedge(app, document.ComponentDefinition)
        return sign_from(properties.Mass, inertia(properties._oleobj_, 1))
    finally:
        document.Close(True)  # never saved


def sign_from(mass_kg: float, measured: Inertia) -> int:
    """Compare with the textbook values of a wedge around its own centre. The matrix entry is m*a*b/36."""
    xx = 100 * mass_kg * (WIDE**2 / 18 + HIGH**2 / 12)  # 100: kg*cm2 to kg*mm2
    xy = 100 * mass_kg * LONG * WIDE / 36
    if mass_kg > 0 and math.isclose(measured.xx, xx, rel_tol=0.001):
        for sign in (1, -1):
            if math.isclose(measured.xy, sign * xy, rel_tol=0.001):
                return sign
    raise InventorError(
        "Inventor measured a test block wrongly, so its other values cannot be trusted either. Open Inventor"
        " on the host PC and see whether it shows a message."
    )


def _wedge(app, definition):
    geometry = app.TransientGeometry
    sketch = definition.Sketches.Add(definition.WorkPlanes.Item(3))  # the XY plane
    corners = [(0, 0), (LONG, 0), (0, WIDE)]
    points = [sketch.ModelToSketchSpace(geometry.CreatePoint(x, y, 0)) for x, y in corners]
    lines = sketch.SketchLines
    first = lines.AddByTwoPoints(points[0], points[1])
    second = lines.AddByTwoPoints(first.EndSketchPoint, points[2])
    lines.AddByTwoPoints(second.EndSketchPoint, first.StartSketchPoint)
    features = definition.Features.ExtrudeFeatures
    wedge = features.CreateExtrudeDefinition(sketch.Profiles.AddForSolid(), JOIN)
    wedge.SetDistanceExtent(HIGH, UPWARDS)
    features.Add(wedge)
    return definition.MassProperties
