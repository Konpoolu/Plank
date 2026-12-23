"""Tries the edits of milestone 6 with the real Inventor, on invented parts only. Not run by pytest.

    python tests/inventor/probe_edits.py FOLDER [rules]

With `rules`, only the block is made and only the iLogic test runs, in an Inventor that did nothing before.

FOLDER must be empty or missing. Run it only with the project lead's yes, while the worker is stopped: it
uses the same Inventor. It starts its own Inventor the way the reader does, with iLogic rules switched off,
makes invented parts in FOLDER, then tries each edit and writes what Inventor did to FOLDER/edits.json.
Every step records its error instead of stopping, because a failure is a result too. No real CAD is opened.
"""

import hashlib
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from invented_robot import CONFIG, JOIN, PART, UPWARDS, Maker  # noqa: E402

from plank.host.inventor.com import ComInventorReader  # noqa: E402
from plank.shared.convention import load_convention  # noqa: E402
from plank.shared.gears import load_gear_words  # noqa: E402

POSITIVE = UPWARDS  # kPositiveExtentDirection


def hashes(folder: Path) -> dict[str, str]:
    return {
        str(file.relative_to(folder)): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in sorted(folder.rglob("*"))
        if file.is_file() and file.suffix != ".json"
    }


def changes(before: dict, after: dict) -> dict:
    return {
        "changed": sorted(k for k in before if k in after and before[k] != after[k]),
        "new": sorted(k for k in after if k not in before),
        "gone": sorted(k for k in before if k not in after),
    }


class Probe:
    def __init__(self, app, folder: Path, ilogic):
        self.app, self.folder, self.result, self.ilogic = app, folder, {}, ilogic
        self.maker = Maker(app, folder)

    def step(self, name, action):
        """Saves what was found after every step, so a step that hangs still leaves the earlier results."""
        self.mark(name, "started")
        try:
            self.result[name] = action()
        except Exception:
            self.result[name] = {"error": traceback.format_exc(limit=3)}
        self.save()

    def mark(self, name, where):
        print(f"{name}: {where}", flush=True)
        self.result.setdefault("progress", []).append(f"{name}: {where}")
        self.save()

    def save(self):
        text = json.dumps(self.result, indent=2, default=str)
        (self.folder / "edits.json").write_text(text, encoding="utf-8")

    def open(self, name):
        return self.app.Documents.Open(str(self.folder / name), False)  # hidden, as the worker opens files

    def edit(self, name, change, save="Save2"):
        """Change one part, save it the given way, and say which files changed on disk."""
        before = hashes(self.folder)
        document = self.open(name)
        try:
            seen = change(document)
            seen["dirty before saving"] = document.Dirty
            if save == "Save2":
                document.Save2(False)  # False: only this document, never its dependents
            seen["dirty after saving"] = document.Dirty
        finally:
            document.Close(True)
        seen["files"] = changes(before, hashes(self.folder))
        return seen

    def set_parameter(self):
        def change(document):
            parameter = document.ComponentDefinition.Parameters.UserParameters.Item("PlateThickness")
            was = (parameter.Expression, parameter.Value)
            parameter.Expression = "0.5 in"
            document.Update()
            return {"before": was, "after": (parameter.Expression, parameter.Value), "units": parameter.Units}

        return self.edit("27ABC-100-001 Block.ipt", change)

    def set_text_parameter(self):
        def change(document):
            parameter = document.ComponentDefinition.Parameters.UserParameters.Item("Finish")
            was = parameter.Expression
            parameter.Expression = '"Red"'
            return {"before": was, "after": parameter.Expression, "value": parameter.Value}

        return self.edit("27ABC-100-001 Block.ipt", change)

    def set_property(self):
        def change(document):
            item = document.PropertySets.Item("Design Tracking Properties").Item("Description")
            was = item.Value
            item.Value = "Changed by the probe"
            return {"before": was, "after": item.Value}

        return self.edit("27ABC-100-001 Block.ipt", change)

    def suppress(self, state: bool):
        def change(document):
            definition = document.ComponentDefinition
            features = definition.Features.ExtrudeFeatures
            feature = features.Item(features.Count)  # the last box
            mass_before = definition.MassProperties.Mass
            feature.Suppressed = state
            document.Update()
            return {
                "feature": feature.Name,
                "suppressed": feature.Suppressed,
                "mass before, kg": mass_before,
                "mass after, kg": definition.MassProperties.Mass,
            }

        return lambda: self.edit("27ABC-100-001 Block.ipt", change)

    def save_copy(self):
        """SaveAs with SaveCopyAs=True: is the original unchanged, and which file does Inventor hold?"""
        before = hashes(self.folder)
        document = self.open("27ABC-100-001 Block.ipt")
        try:
            document.ComponentDefinition.Parameters.UserParameters.Item(
                "PlateThickness"
            ).Expression = "0.75 in"
            document.SaveAs(str(self.folder / "27ABC-100-091 Copy.ipt"), True)
            seen = {"held file after the copy": Path(document.FullFileName).name, "dirty": document.Dirty}
        finally:
            document.Close(True)
        seen["files"] = changes(before, hashes(self.folder))
        return seen

    def new_part(self, name, draw):
        before = hashes(self.folder)
        document = self.app.Documents.Add(PART, "", False)
        definition = document.ComponentDefinition
        sketch = definition.Sketches.Add(definition.WorkPlanes.Item(3))
        draw(definition, sketch)
        seen = {
            "units of length": document.UnitsOfMeasure.LengthUnits,
            "material": definition.Material.Name,
            "volume, cm3": definition.MassProperties.Volume,
        }
        document.SaveAs(str(self.folder / name), False)
        document.Close(True)
        seen["files"] = changes(before, hashes(self.folder))
        return seen

    def extrude(self, definition, sketch, height):
        features = definition.Features.ExtrudeFeatures
        body = features.CreateExtrudeDefinition(sketch.Profiles.AddForSolid(), JOIN)
        body.SetDistanceExtent(height, POSITIVE)
        features.Add(body)

    def cylinder(self, definition, sketch):
        sketch.SketchCircles.AddByCenterRadius(self.app.TransientGeometry.CreatePoint2d(0, 0), 1.0)
        self.extrude(definition, sketch, 3.0)

    def plate_with_holes(self, definition, sketch):
        geometry = self.app.TransientGeometry
        sketch.SketchLines.AddAsTwoPointRectangle(geometry.CreatePoint2d(0, 0), geometry.CreatePoint2d(10, 5))
        self.extrude(definition, sketch, 0.635)
        holes = definition.Sketches.Add(definition.WorkPlanes.Item(3))
        centres = self.app.TransientObjects.CreateObjectCollection()
        for x in (2, 8):
            centres.Add(holes.SketchPoints.Add(geometry.CreatePoint2d(x, 2.5)))
        definition.Features.HoleFeatures.AddDrilledByThroughAllExtent(centres, "0.5 cm", POSITIVE)

    def rule_on_parameter_change(self):
        """A rule that uses a parameter by name runs when that parameter changes, if rules are on."""
        # Asking Inventor for iLogic's object a second time hung twice, so use the one the reader got
        ilogic = self.ilogic
        # Adding the rule to a saved part opened hidden hung. The rules test of invented_robot.py adds
        # its rule to a new part before its first save, which works, so do the same here
        self.mark("rule", "adding it to a new part")
        document = self.app.Documents.Add(PART, "", False)
        document.ComponentDefinition.Parameters.UserParameters.AddByExpression(
            "PlateThickness", "0.25 in", "in"
        )
        ilogic.AddRule(document, "Watch", 'iProperties.Value("Custom", "ran") = PlateThickness.ToString()')
        self.mark("rule", "added")
        document.SaveAs(str(self.folder / "27ABC-100-094 Rule.ipt"), False)
        document.Close(True)

        self.mark("rule", "added and saved")

        def ran(rules_on: bool, expression: str):
            self.mark("rule", f"changing the parameter with rules on={rules_on}")
            ilogic.RulesEnabled = ilogic.RulesOnEventsEnabled = rules_on

            def change(document):
                document.ComponentDefinition.Parameters.UserParameters.Item(
                    "PlateThickness"
                ).Expression = expression
                document.Update()
                custom = document.PropertySets.Item("Inventor User Defined Properties")
                return {"ran": [p.Value for p in custom if p.Name == "ran"]}

            return self.edit("27ABC-100-094 Rule.ipt", change)

        found = {"rules off": ran(False, "0.3 in")}
        found["rules on, to show that the first answer means something"] = ran(True, "0.4 in")
        ilogic.RulesEnabled = ilogic.RulesOnEventsEnabled = False
        return found


def main(folder: Path, only_rules: bool = False) -> None:
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty")
    folder.mkdir(parents=True, exist_ok=True)
    convention = load_convention(CONFIG / "convention.yaml")
    reader = ComInventorReader(convention, load_gear_words(CONFIG / "gears.yaml"), folder / "notes.json")
    try:
        reader._start()  # a new Inventor of its own, silent, with iLogic rules switched off
        probe = Probe(reader._app, folder, reader._rules)
        probe.step("make", lambda: [probe.maker.block("27ABC-100-001 Block.ipt")[0], "made"])
        if only_rules:
            probe.step("rule on a parameter change", probe.rule_on_parameter_change)
            return
        probe.step("set a parameter", probe.set_parameter)
        probe.step("set a text parameter", probe.set_text_parameter)
        probe.step("set a property", probe.set_property)
        probe.step("suppress a feature", probe.suppress(True))
        probe.step("unsuppress it", probe.suppress(False))
        probe.step("save a copy", probe.save_copy)
        probe.step("new cylinder", lambda: probe.new_part("27ABC-100-092 Cylinder.ipt", probe.cylinder))
        probe.step(
            "new plate with holes", lambda: probe.new_part("27ABC-100-093 Plate.ipt", probe.plate_with_holes)
        )
        probe.step("rule on a parameter change", probe.rule_on_parameter_change)
        (folder / "edits.json").write_text(json.dumps(probe.result, indent=2, default=str), encoding="utf-8")
    finally:
        reader.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:] == ["rules"])
