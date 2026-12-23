# Inventor test results

Names and values of the real robots are left out. First test: 2026-12-14, the project lead's PC, Inventor 2027 (31.0), Python 3.14, pywin32, COM only. A copy of a
real robot and the main parts library was opened from a folder that did not match the paths saved in its
files. Eight values have since been checked by hand (see below).

## It works
| Check | Result |
|---|---|
| Start Inventor from code | 18 s the first time, 6 s after |
| Open the full robot (about 1,250 parts placed) | 11 s the first time, 3 to 6 s after |
| Files loaded from the test folder | All of them |
| Pop-ups with `SilentOperation` on | None |
| Open, read mass and inertia, close, 5 times | Identical values every time |
| Files changed by opening | None; closed without saving |
| Mass, centre of mass, inertia, positions, parameters, materials | All readable |

The whole read took under a minute.

## Traps
1. **Suppressed parts.** Library assemblies hold alternatives that are switched off. `AllLeafOccurrences`
   counted almost twice as many motors as walking the tree and skipping `Suppressed` occurrences. Always walk and skip.
2. **"Missing" is usually harmless.** `ReferenceMissing` is also true for files that exist but are only
   used by suppressed parts. Report a file only if an active occurrence uses it. Here 26 were flagged,
   and 2 were missing and in use.
3. **More than one library.** Those 2 files came from a second library folder.
4. **No joints.** The robot has 1,450 constraints and 0 joints.
5. **Degrees of freedom are noisy.** `GetDegreesOfFreedom()` works, but most results are bolts that can
   spin and parts nobody constrained.
6. **Same file listed more than once.** `AllReferencedDocuments` lists a file once per model state in use.
   Use `FullDocumentName` (`file.ipt<State>`) as the key, not `FullFileName`.
7. **Generic material.** Many project parts have no real material, so their mass is wrong.
8. **The active project is a saved setting.** Record it, activate ours, and restore it afterwards.
9. **Mass overrides.** Anyone can type a mass over the calculated one, and it replaces everything inside that
   assembly. In one real robot several assemblies were
   overridden, one of them to 0, and adding up every part gave far more than Inventor's total. Take the total from the top
   assembly, never from a sum, and read `MassProperties.MassOverridden`.

## Second test: gears, belts and more robots
2026-12-15, copies of the team's CAD, using
[`tests/inventor/probe_robot.py`](../tests/inventor/probe_robot.py). Two FRC robots and one FTC robot.

| Check | Result |
|---|---|
| Robots opened and read | 3 of 3, with 904 to 2,033 active parts |
| Open, read, close, 20 times in a row (two robots in turn) | All worked, with identical values |
| Time per cycle | About 8 s at the start, 10 to 13 s by the end |
| Inventor's memory | 854 MB to 1,078 MB over the 20 cycles |

### Gear spacing
**The mesh test works, and 0.005 in is a good tolerance.**
- FRC: all 37 meshes found in the two robots were exactly 0.003 in wider than the ideal distance.
- FTC: the one spur mesh was exactly ideal.
- The closest wrong match that overlapped was 0.053 in off. One pair did have the right distance but was
  16 in apart along the axis, so the overlap check is needed.
- The "CD" rule is right: 10T (12T CD) with 36T is spaced as 12 + 36.
- Worked by hand from the gears found, one bought swerve module gave the ratio that its seller lists, so the method
  is right once the bevel pair is included by hand.

What the method still needs:
- **Metric gears.** FTC names give `0.8 MOD`, not DP. Ideal distance = (teeth A + teeth B) x MOD / 2 mm.
- **Bevel and mitre gears.** Swerve drives and the FTC drivetrain use them. Their axes cross at a right
  angle. Without a rule for them, no swerve drive ratio can be finished.
- **The axis of a gear** is the one shared by most of its cylindrical faces.

### Belts (HTD 5 mm and GT3)
- Custom belts store `pulley_1_teeth`, `pulley_2_teeth`, `belt_teeth`, `pitch` and `center_distance`.
- Custom pulleys from the generator store `teeth_count` and `teeth_style`, such as `5mm HTD`. The other
  style has `gt2_pitch` = 3 mm; the team calls it GT3.
- Every custom belt in these robots is 5 mm pitch. No GT3 belt has been tested.
- Library pulleys only give the count in the name: `18t x 9mm HTD 5mm VexPro 500 Hex Pulley`.

### Motors
- FRC and FTC libraries use different folders: `Electronics/Motors` and `Electronics/Motors & Servos`.
- goBILDA motors are named by output speed, such as `435RPM 18.7 kg.cm`. Their own gearbox is already
  included in that speed.

## Third test: the file manager's check before a push
2026-12-15, copies of the same three robots, with `src/plank/client/inventor`.

| Check | Result |
|---|---|
| Time to start Inventor, read which files are used, and close | 40 s the first time, then about 23 s |
| Robots with files missing | 2 of 3 |
| Files changed by about 6 runs | None |
| Stopped half way | Its Inventor ended, and the designer's active project was put back |

Surprises:
- **Inventor does not lock the files it has open.** Another program can replace them, and Inventor's next save
  overwrites the new contents. `app.Documents` lists every loaded file, also those inside an open assembly.
- Starting Inventor right after another one was stopped failed once with "Server execution failed". It worked a moment
  later, so the reader tries three times.
- `DesignProjects.Add(36353, name, folder)` makes a project file whose workspace is the folder it is in. Without one,
  Inventor reported about 190 missing files for a robot that had them all.
- A second, hidden Inventor can open a design that another Inventor has open.

## Fourth test: real robots in the extraction format
2026-12-15, copies of the newest FRC robot and of both top assemblies of an FTC robot, with an experimental reader.

| Check | FRC robot | FTC robot, newer | FTC robot, older |
|---|---|---|---|
| Different files / placed parts and assemblies | 255 / 1,230 | 210 / 1,083 | 192 / 1,004 |
| Could not be read | 0 | 0 | 0 |

- **The format refused only one thing:** 234 parameters that are true or false. It now has a kind for them.
- **The swerve drive ratio was worked out without help** for all four modules, bevel pair included.
- **The axis of a gear** is the one with the largest total area of round faces. Counting faces, as the first script
  did, picked a bolt hole on the large bevel gear and missed. By area, all 4 swerve pairs and all 9 mitre
  pairs of the FTC robot meet exactly, each gear with one partner.
- **A pinion shares its axis with the motor exactly,** and overlaps it along the axis by 15 to 19 mm. Other gears
  lie on the same line up to 437 mm away, so the same line alone is not enough.
- **Gears on one hex shaft** can be recognised by shape: the bores and the shaft have the same size across flats.
- **Belts:** the two largest axes of a custom belt are its pulley centres. Their spacing was equal to the belt's
  `center_distance` on all 18 belts.
- **Inertia** is in kg·cm², and xy, yz and xz are entries of the inertia matrix as they stand: minus the integral of
  x·y dm. Checked with an invented steel block against a calculation by hand, to 6 decimals.
- **Unreadable placements in older robots** were probably missing assemblies. In an invented example, one raises an
  error when its contents are asked for. A missing part reports a mass of 0 without any error, so always look at
  `ReferenceMissing` first. A component without a file has no descriptor.
- **Units seen in robots:** `in`, `mm`, `deg`, `ul`, `lbmass`, `Text`, `Boolean`.
- **Time for the FRC robot:** start 5 to 21 s, open 8 s, walk 6 s, mass 11 s, material and parameters 5 s, all faces of
  all parts 70 s.

Not tested: joints in a real robot, because none of these has any.

## Fifth test: from a push to CAD.md
2026-12-15, after 19:00, on one laptop (Ryzen 7 8845HS, 14 GB of memory for Windows) that was also running tests. Server,
designer and worker were all on it, so nothing went over a network. The same two robots, pushed with the file manager together
with both parts libraries. Nobody did anything between the push and `CAD.md`. Pushed once, read twice.

| | FRC robot | FTC robot, newer |
|---|---|---|
| First reading, in all | not noted | 183 s, 44 s of it downloading 4.6 GB with both libraries |
| Second reading, in all | 68 s | 71 s |
| of it in Inventor | 63 s | 66 s |

- **The same bytes:** every file of both caches was identical after the second reading, each with a fresh Inventor. The
  second one took the shapes of the parts from the worker's own store.
- **The same values as the reader alone:** all files, positions, masses, parameters and shapes agree with readings made an
  hour earlier without a server.
- **A hex bore was lost by rounding:** the first side of a hexagon came out at 359.9999 degrees and was dropped, so the
  swerve ratio was "not worked out". It is fixed and has a test. Nothing wrong was shown, only nothing.

## Sixth test: things that go wrong
2026-12-15, 19:40 to 20:05, on the same laptop, with the finished code of milestone 3 and the newer FTC robot.

| What was done | What happened |
|---|---|
| Inventor ended in the middle of a reading | The worker started another one and finished by itself 42 s later, in the same attempt |
| The worker ended in the middle of a reading, and started again after 2 minutes | It first ended the Inventor that was left over, then read the version in a second attempt |
| A version pushed whose top assembly was not a CAD file | It failed after two attempts in 42 s. `CAD.md` stayed the last good version, with a warning at its top |

After each of the first two, all files of the cache were identical to those of an undisturbed reading. No Inventor was left
running. Not tried: an Inventor that hangs with a message open. The time limit for that was tested with a pretend Inventor
only.

**With an invented robot that Inventor builds itself** (`python -m pytest -m inventor`, 14 tests, 115 s), all passed:
- Mass, centre of mass and inertia agree with a calculation by hand, and positions, parameters of each kind, a joint and
  a hex shaft with what was built.
- A missing, a suppressed and a virtual part are each told apart.
- An iLogic rule that writes into its file on opening runs with Inventor's normal settings, and only if the file is opened
  visibly. With the reader's settings it did not run.
- A part with the BOM structure "Reference" does not count in the mass of its assembly.

## Seventh test: the live server
2026-12-15, 21:05, with the code of pull request 19. The server is the Linux laptop, the worker ran on the Windows laptop, both
on the home network. The newer FTC robot had been pushed before; nothing else was done than queueing it.

| Step | Time |
|---|---|
| Downloading 1,364 files, 960 MB, with the parts library | 29.1 s |
| Reading in Inventor | 60.4 s |
| Sending the result | 0.4 s |
| The whole job | 90.1 s |

One wheel comes from a library that was never pushed to this server. `CAD.md` names the missing file. One ratio that was
worked out in the fifth test became "not worked out", because the missing part could have changed it.

**Then a push that nobody helped along** (21:35): the missing library was pushed, linked to the robot, and the robot was pushed
with the check in Inventor, which found every file. The worker, running as a scheduled task, took the job by itself and
was done after 125.3 s: 86.6 s for downloading the 3.8 GB of the new library once, 37.7 s in Inventor. No file was missing any
more, and the ratio was worked out again.

The database was first updated on a copy with one invented account, and an undo was tried the same way. Both worked.

## Eighth test: edits (milestone 6)
2026-12-19, about 23:35, Inventor 2027 on the project lead's laptop, with the worker stopped and the laptop's model
unloaded. `tests/inventor/probe_edits.py` made an invented part (`27ABC-100-001 Block.ipt`, from `invented_robot.py`) in
an empty folder and changed it with the reader's settings: silent, iLogic rules off, every file opened hidden. Each
change was saved with `Save2(False)`.

| Step | What happened |
|---|---|
| Set `PlateThickness` from `0.25 in` to `Expression = "0.5 in"` | `Value` went from 0.635 to 1.27 (cm). Only the part changed on disk |
| Set the text parameter `Finish` with `Expression = '"Red"'` | `Value` became `Red`. Only the part changed |
| Set `Description` in "Design Tracking Properties" | Read back as set. Only the part changed |
| Suppress the last extrusion, then unsuppress it | `Suppressed` read back each time; mass 0.019 kg, 0.015 kg, then 0.019 kg again |
| `SaveAs(new name, True)` after a change | The original's hash stayed the same. Inventor still holds the original, and it stays changed in memory (`Dirty`) |
| New cylinder and new plate | Saved under their new names. Default template: length units 11268, material `Generic` |
| Holes with `HoleFeatures.AddDrilledByThroughAllExtent` on the plate | **No error, but no hole either**: the plate's volume stayed 10 x 5 x 0.635 cm = 31.75 cm3 |
| A rule that uses a parameter, to see whether it runs on a change with rules off | **Not found out.** `AddRule` hung in three runs: on a saved part opened hidden, and on a new part before its first save. Asking Inventor for iLogic's object a second time also hung. Each time the probe was stopped after several minutes |

Every save moved the previous file into `OldVersions` beside it (`27ABC-100-001 Block.0001.ipt` and so on), keeping one,
as Autodesk's help says. `Dirty` was true after each change and false after each save.

## Checked by hand
2026-12-15, by the project lead, on the newest FRC robot. Seven values were compared with Inventor's own window and all agree: the
total mass, the mass of a plate, its Ixx, its Ixy with the minus sign, a parameter written without a unit in a field for
inches, the position of an assembly, and the gap between two plates. The project lead also confirmed the swerve drive ratio.

The calculated mass was not compared with a weighed robot: that robot no longer exists. CAD usually leaves out wiring and
screws, and parts with the `Generic` material have a wrong mass, so expect a real machine to weigh more.

## API used
- Start: `win32com.client.DispatchEx("Inventor.Application")`, then `SilentOperation = True`
- Project: `DesignProjectManager.DesignProjects.AddExisting(path).Activate()`
- Open and close: `Documents.Open(path, False)`, `Close(True)` to skip saving
- Missing files: `doc.ReferencedDocumentDescriptors`, then `.ReferenceMissing`
- Mass: `ComponentDefinition.MassProperties.Mass`, `.CenterOfMass`, `.XYZMomentsOfInertia()`
- Position: `occurrence.Transformation.Cell(row, column)`, lengths in cm
- Parameters: `ComponentDefinition.Parameters.UserParameters`, then `.Name`, `.Expression`, `.Units`.
  Text parameters have the unit `Text`
- Edits: `UserParameters.Item(name).Expression = "0.5 in"`, `Document.Update()`,
  `PropertySets.Item("Design Tracking Properties").Item(name).Value = text`, `PartFeature.Suppressed`, `Save2(False)`

## Not tested
MCP, long unattended runs, an Inventor that hangs, expired sign-in, reboots and GT3 belts.

## 2026-12-21: a value that breaks a part gives no error
Tried with an invented plate, 40 x 40 x 10 mm, whose corners a parameter rounds (`tests/inventor/invented_robot.py broken`):
- Setting the corner to 50 mm, or the thickness to 0, was accepted. `Update()` gave no error and `RequiresUpdate` was
  false. The part lost its rounding, or everything, and gave another mass without a word: 0 kg for the last.
- Only `HealthStatus` of the feature shows it: 11783, `kCannotComputeHealth`, instead of 11778. A unit of the wrong kind
  does give an error.
- So an edit that breaks something is now refused, and a pushed part with a failed feature gets the violation
  `broken-feature`. Reading it for all of a real robot's own parts took 1.7 of 83 seconds, and none had one.
- Not checked: failed constraints of a pushed assembly, and whether an edited part still fits the assemblies that use it.

## 2026-12-21: rules that use a parameter
The question left open by the eighth test. An invented part got the rule `Double = Width * 2`; `AddRule` did not hang.
- With rules off, as the worker has them, changing `Width` left `Double` as it was, also in the saved file opened hidden.
  With rules on, it changed. So a pushed rule does not run during an edit, but its values go stale without an error.
- `Rules(document)` gives a file's rules with rules off, or nothing when it has none. The worker now refuses to change a
  parameter whose name stands in one of them. A rule in an assembly that uses a part's parameter is not noticed.
