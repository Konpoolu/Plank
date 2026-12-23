"""Makes a small invented robot with the real Inventor, and tries out automatic rules.

    python invented_robot.py make|rules|reference|broken FOLDER

test_inventor_real.py runs this in a process of its own with a time limit, because Inventor can hang. It
starts Inventor the same way as the reader, so it never touches one that was already open, and
FOLDER/notes.json always says which one is ours. What only Inventor knows goes to FOLDER/ACTION.json.
"""

import json
import sys
import time
from pathlib import Path

from plank.host.inventor.com import ILOGIC, ComInventorReader
from plank.host.inventor.processes import running_inventors
from plank.shared.convention import load_convention
from plank.shared.gears import load_gear_words

CONFIG = Path(__file__).parents[2] / "config"
PART, ASSEMBLY = 12290, 12291
JOIN, UPWARDS = 20481, 20993  # kJoinOperation, kPositiveExtentDirection
ROTATIONAL, CENTRE = 102402, 57868  # kRotationalJointType, kCenterPointIntent
REFERENCE = 51972  # kReferenceBOMStructure

# The block: three boxes that touch but do not overlap, so that no product of inertia is 0. Corners in cm
BOXES = [((0, 0, 0), (6, 2, 1)), ((0, 2, 0), (1, 5, 1)), ((0, 0, 1), (1, 1, 5))]
ACROSS, BORE, LENGTH = 1.27, 0.3, 8.0  # cm: a hex shaft with a round hole of this radius through it
PARAMETERS = {  # name: (expression, unit)
    "PlateThickness": ("0.25 in", "in"),
    "ArmAngle": ("90 deg", "deg"),
    "Payload": ("2 kg", "kg"),
    "Teeth": ("18 ul", "ul"),
}


class Maker:
    def __init__(self, app, folder: Path):
        self.app = app
        self.folder = folder
        self.geometry = app.TransientGeometry

    def at(self, x=0.0, y=0.0, z=0.0):
        matrix = self.geometry.CreateMatrix()
        matrix.SetTranslation(self.geometry.CreateVector(x, y, z))
        return matrix

    def pull_up(self, definition, sketch, height):
        features = definition.Features.ExtrudeFeatures
        body = features.CreateExtrudeDefinition(sketch.Profiles.AddForSolid(), JOIN)
        body.SetDistanceExtent(height, UPWARDS)
        features.Add(body)

    def save(self, document, name) -> str:
        file = str(self.folder / name)
        document.SaveAs(file, False)
        document.Close(True)
        return file

    def block(self, name) -> tuple[str, float]:
        """Its file, and the density of its material in g/cm3."""
        document = self.app.Documents.Add(PART, "", False)
        definition = document.ComponentDefinition
        for low, high in BOXES:
            plane = definition.WorkPlanes.AddByPlaneAndOffset(definition.WorkPlanes.Item(3), low[2])
            sketch = definition.Sketches.Add(plane)
            corners = [
                sketch.ModelToSketchSpace(self.geometry.CreatePoint(x, y, low[2])) for x, y, _ in (low, high)
            ]
            sketch.SketchLines.AddAsTwoPointRectangle(*corners)
            self.pull_up(definition, sketch, high[2] - low[2])
        own = definition.Parameters.UserParameters
        for parameter, (expression, unit) in PARAMETERS.items():
            own.AddByExpression(parameter, expression, unit)
        own.AddByValue("Finish", "Black", "Text")
        own.AddByValue("Painted", True, "Boolean")
        document.PropertySets.Item("Design Tracking Properties").Item("Part Number").Value = "27ABC-100-001"
        density = definition.Material.Density
        return self.save(document, name), density

    def shaft(self, name) -> str:
        document = self.app.Documents.Add(PART, "", False)
        definition = document.ComponentDefinition
        sketch = definition.Sketches.Add(definition.WorkPlanes.Item(3))
        half, reach = ACROSS / 2, ACROSS / 3**0.5  # to a flat side, and to a corner
        corners = [
            (reach, 0),
            (reach / 2, half),
            (-reach / 2, half),
            (-reach, 0),
            (-reach / 2, -half),
            (reach / 2, -half),
        ]
        points = [sketch.ModelToSketchSpace(self.geometry.CreatePoint(x, y, 0)) for x, y in corners]
        lines = sketch.SketchLines
        first = line = lines.AddByTwoPoints(points[0], points[1])
        for point in points[2:]:
            line = lines.AddByTwoPoints(line.EndSketchPoint, point)
        lines.AddByTwoPoints(line.EndSketchPoint, first.StartSketchPoint)
        centre = sketch.ModelToSketchSpace(self.geometry.CreatePoint(0, 0, 0))
        sketch.SketchCircles.AddByCenterRadius(centre, BORE)
        self.pull_up(definition, sketch, LENGTH)
        return self.save(document, name)


def make(app, folder: Path) -> dict:
    """27ABC-000: blocks, a hex shaft, an arm, a hinge, and everything that can be wrong with a placement."""
    robot = folder / "27ABC Robot"
    robot.mkdir()
    maker = Maker(app, robot)
    block, density = maker.block("27ABC-100-001 Block.ipt")
    shaft = maker.shaft("27ABC-100-002 Shaft.ipt")
    lost, _ = maker.block("27ABC-100-003 Lost.ipt")

    def assembly(name, *files):
        document = app.Documents.Add(ASSEMBLY, "", False)
        for file, place in files:
            document.ComponentDefinition.Occurrences.Add(file, place)
        return maker.save(document, name)

    arm = assembly("27ABC-200 Arm.iam", (block, maker.at(x=5)))
    lost_arm = assembly("27ABC-300 Lost Arm.iam", (block, maker.at()))

    top = app.Documents.Add(ASSEMBLY, "", False)
    definition = top.ComponentDefinition
    placed = definition.Occurrences
    still = placed.Add(block, maker.at())
    placed.Add(block, maker.at(x=20, y=-3, z=1.5)).Name = "Moved"
    placed.Add(block, maker.at(y=40)).Name = "Switched off"
    placed.Add(shaft, maker.at(z=30)).Name = "Shaft"
    placed.Add(arm, maker.at(x=10)).Name = "Arm"
    placed.Add(lost, maker.at()).Name = "Lost"
    placed.Add(lost_arm, maker.at()).Name = "Lost Arm"
    placed.AddVirtual("Glue", maker.at()).Name = "Glue"
    hinged = placed.Add(block, maker.at(x=30))
    hinged.Name = "Hinged"
    still.Name = "Still"
    sides = [
        definition.CreateGeometryIntent(one.SurfaceBodies.Item(1).Faces.Item(1), CENTRE)
        for one in (hinged, still)
    ]
    joints = definition.Joints
    joints.Add(joints.CreateAssemblyJointDefinition(ROTATIONAL, *sides)).Name = "Hinge"
    next(one for one in placed if one.Name == "Switched off").Suppress(False)
    maker.save(top, "27ABC-000 Robot.iam")
    app.Documents.CloseAll()
    Path(lost).unlink()
    Path(lost_arm).unlink()
    return {"density": density}


def broken(app, folder: Path) -> dict:
    """27ABC-000 with two plates whose corners a parameter rounds. In one it is too large to be possible."""
    robot = folder / "27ABC Robot"
    robot.mkdir()
    maker = Maker(app, robot)

    def plate(name, corner) -> tuple[str, float]:
        document = app.Documents.Add(PART, "", False)
        definition = document.ComponentDefinition
        own = definition.Parameters.UserParameters.AddByExpression("Corner", "5 mm", "mm")
        sketch = definition.Sketches.Add(definition.WorkPlanes.Item(3))
        ends = [app.TransientGeometry.CreatePoint2d(at, at) for at in (0, 4)]
        sketch.SketchLines.AddAsTwoPointRectangle(*ends)
        maker.pull_up(definition, sketch, 1)
        upright = app.TransientObjects.CreateEdgeCollection()
        for edge in definition.SurfaceBodies.Item(1).Edges:
            if abs(edge.StartVertex.Point.Z - edge.StopVertex.Point.Z) > 0.5:
                upright.Add(edge)
        definition.Features.FilletFeatures.AddSimple(upright, "Corner")
        own.Expression = corner
        document.Update()
        mass = definition.MassProperties.Mass
        return maker.save(document, name), mass

    good, mass = plate("27ABC-100-001 Good.ipt", "5 mm")
    bad, wrong_mass = plate("27ABC-100-002 Bad.ipt", "50 mm")
    top = app.Documents.Add(ASSEMBLY, "", False)
    for number, file in enumerate((good, bad)):
        top.ComponentDefinition.Occurrences.Add(file, maker.at(x=10 * number))
    maker.save(top, "27ABC-000 Robot.iam")
    return {"mass": mass, "wrong mass": wrong_mass}


def reference(app, folder: Path) -> dict:
    """Does a part whose BOM structure is "Reference" count in the mass of its assembly?"""
    maker = Maker(app, folder)
    block, _ = maker.block("27ABC-100-009 Block.ipt")
    document = app.Documents.Add(ASSEMBLY, "", False)
    definition = document.ComponentDefinition
    definition.Occurrences.Add(block, maker.at())
    one = definition.MassProperties.Mass
    second = definition.Occurrences.Add(block, maker.at(x=20))
    both = definition.MassProperties.Mass
    second.BOMStructure = REFERENCE
    document.Update()
    result = {"one": one, "both": both, "second as reference": definition.MassProperties.Mass}
    document.Close(True)
    return result


def rules(app, folder: Path) -> dict:
    """Open a file whose rule writes the time into it. Inventor runs it only if the file is visible."""
    import win32com.client

    ilogic = win32com.client.dynamic.Dispatch(app.ApplicationAddIns.ItemById(ILOGIC).Automation)
    part = app.Documents.Add(PART, "", False)
    ilogic.AddRule(part, "Hello", 'iProperties.Value("Custom", "ran") = Now.Ticks.ToString()')
    events = part.PropertySets.Add("_iLogicEventsRules", "{2C540830-0723-455E-A8E2-891722EB4C3E}")
    events.Add("Hello", "AfterDocOpen", 400)
    file = Maker(app, folder).save(part, "27ABC-100-008 Rule.ipt")

    def runs_on_opening() -> bool:
        ticks = []
        for visible in (False, True):
            document = app.Documents.Open(file, visible)
            time.sleep(1)
            ticks.append([p.Value for p in document.PropertySets.Item("Inventor User Defined Properties")])
            document.Close(True)
        return ticks[0] != ticks[1]

    result = {"as the reader leaves it": runs_on_opening()}
    ilogic.RulesEnabled = ilogic.RulesOnEventsEnabled = True  # shows that the first answer means something
    result["switched on"] = runs_on_opening()

    ilogic.RulesEnabled = ilogic.RulesOnEventsEnabled = False
    robot = folder / "27ABC Robot"
    robot.mkdir()
    part = app.Documents.Add(PART, "", False)
    own = part.ComponentDefinition.Parameters.UserParameters
    for name in ("Width", "Double", "Free"):
        own.AddByExpression(name, "10 mm", "mm")
    ilogic.AddRule(part, "Follow", "Double = Width * 2")

    def runs_on_a_change(value: str) -> bool:
        before = own.Item("Double").Value
        own.Item("Width").Expression = value
        part.Update()
        return own.Item("Double").Value != before

    result["on a change, as the reader leaves it"] = runs_on_a_change("20 mm")
    ilogic.RulesEnabled = ilogic.RulesOnEventsEnabled = True
    result["on a change, switched on"] = runs_on_a_change("30 mm")
    Maker(app, robot).save(part, "27ABC-100-010 Ruled.ipt")
    return result


def main(action: str, folder: Path) -> None:
    others = running_inventors()
    convention = load_convention(CONFIG / "convention.yaml")
    gear_words = load_gear_words(CONFIG / "gears.yaml")
    reader = ComInventorReader(convention, gear_words, folder / "notes.json")
    try:
        reader._start()
        assert reader._notes.inventor not in others
        result = {"make": make, "broken": broken, "rules": rules, "reference": reference}[action](
            reader._app, folder
        )
        (folder / f"{action}.json").write_text(json.dumps(result), encoding="utf-8")
    finally:
        reader.close()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
