"""Open one robot in Inventor, read-only, and write what can be read to a JSON file.

Use it on copies , never on original CAD:
    python probe_robot.py WORKSPACE TOP_ASSEMBLY OUTPUT.json [EXTRA_PART.ipt ...]

WORKSPACE holds the .ipj file, the robot folders and the parts libraries. EXTRA_PART files, such as
belt generators, only have their parameters listed. Needs Windows, Inventor and pywin32.
"""

import collections
import itertools
import json
import math
import re
import sys
import time
import traceback
from pathlib import Path

import win32com.client

ASSEMBLY = 12291  # kAssemblyDocumentObject
CYLINDER = 5891  # kCylinderSurface
CM_PER_INCH = 2.54

TEETH = re.compile(r"(?<![\d.])(\d{1,3})\s?(?:t|tooth)\b(?!\s*cd)", re.I)
CD_TEETH = re.compile(r"(\d{1,3})\s?t\s*cd\b", re.I)
PITCH = re.compile(r"(\d{1,2})\s?dp\b", re.I)
MODULE = re.compile(r"(\d+(?:\.\d+)?)\s?mod\b", re.I)  # metric gears: module in mm = 25.4 / DP


def walk(occurrences, path=()):
    """Yield (path, occurrence) for every active part. Skips suppressed branches."""
    for i in range(1, occurrences.Count + 1):
        try:
            occ = occurrences.Item(i)
            if occ.Suppressed:
                continue
            name = occ.Name
            children = occ.SubOccurrences if occ.DefinitionDocumentType == ASSEMBLY else None
        except Exception as error:
            yield path + (f"<unreadable: {error}>",), None
            continue
        if children is None:
            yield path + (name,), occ
        else:
            yield from walk(children, path + (name,))


def axis_of(definition):
    """Return (point, direction, [(low, high)]) of the axis most cylindrical faces share, in cm."""
    votes = collections.defaultdict(list)
    for body in definition.SurfaceBodies:
        for face in body.Faces:
            if face.SurfaceType != CYLINDER:
                continue
            g = face.Geometry
            d = (g.AxisVector.X, g.AxisVector.Y, g.AxisVector.Z)
            p = (g.BasePoint.X, g.BasePoint.Y, g.BasePoint.Z)
            if next((c for c in d if abs(c) > 1e-6), 1) < 0:
                d = tuple(-c for c in d)
            along = sum(a * b for a, b in zip(p, d))
            foot = tuple(a - along * b for a, b in zip(p, d))
            votes[tuple(round(v, 3) for v in d + foot)].append((foot, d))
    if not votes:
        return None
    faces = max(votes.values(), key=len)
    foot, d = faces[0]
    box = definition.RangeBox
    corners = itertools.product(*[(getattr(box.MinPoint, a), getattr(box.MaxPoint, a)) for a in "XYZ"])
    spans = [sum(a * b for a, b in zip(c, d)) for c in corners]
    return foot, d, (min(spans), max(spans)), len(faces)


def place(occ, axis):
    """Move an axis from part coordinates to top-assembly coordinates."""
    m = occ.Transformation
    cell = [[m.Cell(r, c) for c in range(1, 5)] for r in range(1, 4)]
    foot, d, span, _ = axis
    turn = lambda v: tuple(sum(cell[r][c] * v[c] for c in range(3)) for r in range(3))
    point = tuple(a + cell[r][3] for r, a in enumerate(turn(foot)))
    direction = turn(d)
    shift = sum(a * b for a, b in zip(point, direction))
    return point, direction, (span[0] + shift, span[1] + shift)


def user_parameters(definition):
    out = {}
    for p in definition.Parameters.UserParameters:
        out[p.Name] = f"{p.Expression} [{p.Units}] = {p.Value}"
    return out


def mesh_candidates(gears):
    """Compare every pair of parallel gears with equal pitch to the ideal centre distance."""
    rows = []
    for a, b in itertools.combinations(gears, 2):
        if a["dp"] != b["dp"]:
            continue
        dot = sum(x * y for x, y in zip(a["direction"], b["direction"]))
        if abs(dot) < 0.9999:
            continue
        gap = tuple(y - x for x, y in zip(a["point"], b["point"]))
        along = sum(x * y for x, y in zip(gap, a["direction"]))
        distance = math.sqrt(max(sum(v * v for v in gap) - along * along, 0)) / CM_PER_INCH
        low, high = sorted(v * math.copysign(1, dot) for v in b["span"])
        overlap = (min(a["span"][1], high) - max(a["span"][0], low)) / CM_PER_INCH
        for ta, tb in itertools.product(a["teeth"], b["teeth"]):
            for label, ca, cb in (("cd", a["cd"] or ta, b["cd"] or tb), ("real", ta, tb)):
                if label == "real" and (ca, cb) == (a["cd"] or ta, b["cd"] or tb):
                    continue
                error = distance - (ca + cb) / (2 * a["dp"])
                if abs(error) < 0.06:
                    rows.append(
                        {
                            "a": a["name"],
                            "b": b["name"],
                            "teeth": [ta, tb],
                            "dp": a["dp"],
                            "uses": label,
                            "distance_in": round(distance, 4),
                            "error_in": round(error, 5),
                            "overlap_in": round(overlap, 3),
                        }
                    )
    return sorted(rows, key=lambda r: abs(r["error_in"]))


def read_robot(doc):
    gears, unread, axes, drive = [], [], {}, {}
    counts, missing, motors = collections.Counter(), collections.Counter(), collections.Counter()
    for path, occ in walk(doc.ComponentDefinition.Occurrences):
        where = " > ".join(path)
        if occ is None:
            counts["unreadable"] += 1
            continue
        counts["active_parts"] += 1
        try:
            ref = occ.ReferencedDocumentDescriptor
            key = ref.FullDocumentName
            if ref.ReferenceMissing:
                missing[key] += 1
                continue
        except Exception:
            # A part made inside the assembly, or a broken one, has no descriptor
            counts["no_descriptor"] += 1
            continue
        name = re.split(r"[\\/]", key)[-1]
        low = key.lower()
        # Motors can be assemblies, so use the first library motor found on the way down
        if "\\electronics\\motors" in low:
            motors[f"{path[-2] if len(path) > 1 and 'assembly' in low else name}"] += 1
        if re.search(r"belt|pulley|pully|sprocket|chain", name, re.I) and key not in drive:
            try:
                drive[key] = {"file": name, "count": 0, "parameters": user_parameters(occ.Definition)}
            except Exception as error:
                drive[key] = {"file": name, "count": 0, "error": str(error)[:150]}
        if key in drive:
            drive[key]["count"] += 1
        if not re.search(r"gear|pinion", name, re.I) or re.search(
            r"pulley|box|plate|spacer|shaft|cover", name, re.I
        ):
            continue
        state = key.split("<")[1].rstrip(">") if "<" in key else ""
        label = state if TEETH.search(state) else re.sub(r"\.ip[tm]$", "", name.split("<")[0])
        teeth = [int(t) for t in TEETH.findall(label)]
        dp, module, cd = PITCH.search(label), MODULE.search(label), CD_TEETH.search(label)
        pitch = int(dp.group(1)) if dp else 25.4 / float(module.group(1)) if module else None
        if not teeth or not pitch:
            unread.append([where, name])
            continue
        try:
            if key not in axes:
                axes[key] = axis_of(occ.Definition)
            point, direction, span = place(occ, axes[key])
        except Exception as error:
            unread.append([where, name, str(error)[:150]])
            continue
        gears.append(
            {
                "name": f"{label} @ {where}",
                "teeth": teeth,
                "dp": pitch,
                "cd": int(cd.group(1)) if cd else None,
                "bevel": bool(re.search(r"bevel|mit(?:er|re)|milter", label, re.I)),
                "point": point,
                "direction": direction,
                "span": span,
                "axis_faces": axes[key][3],
            }
        )
    return {
        "counts": dict(counts),
        "missing_in_use": missing.most_common(),
        "motors": motors.most_common(),
        "gears": gears,
        "gears_without_teeth_or_dp": unread,
        "meshes": mesh_candidates([g for g in gears if not g["bevel"]]),
        "belts_and_pulleys": list(drive.values()),
    }


def main(workspace, top, output, *extras):
    workspace = Path(workspace).resolve()
    report = {"top": Path(top).name}
    app = win32com.client.DispatchEx("Inventor.Application")
    previous = None
    try:
        app.SilentOperation = True
        projects = app.DesignProjectManager
        previous = projects.ActiveDesignProject.FullFileName
        project = str(next(workspace.glob("*.ipj")))
        known = [p for p in projects.DesignProjects if p.FullFileName.lower() == project.lower()]
        (known[0] if known else projects.DesignProjects.AddExisting(project)).Activate()
        start = time.time()
        doc = app.Documents.Open(str(Path(top).resolve()), False)
        report["open_seconds"] = round(time.time() - start, 1)
        report.update(read_robot(doc))
        mass = doc.ComponentDefinition.MassProperties
        report["mass_kg"] = mass.Mass
        report["changed_by_reading"] = bool(doc.Dirty)
        doc.Close(True)
        report["extras"] = {}
        for extra in extras:
            try:
                part = app.Documents.Open(str(Path(extra).resolve()), False)
                report["extras"][Path(extra).name] = user_parameters(part.ComponentDefinition)
                part.Close(True)
            except Exception as error:
                report["extras"][Path(extra).name] = {"error": str(error)[:200]}
        report["total_seconds"] = round(time.time() - start, 1)
    except Exception:
        report["fatal"] = traceback.format_exc()
    finally:
        try:
            app.Documents.CloseAll()
            for p in app.DesignProjectManager.DesignProjects:
                if previous and p.FullFileName.lower() == previous.lower():
                    p.Activate()
                    report["project_restored"] = True
        finally:
            app.Quit()
            Path(output).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
