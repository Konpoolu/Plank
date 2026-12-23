# CAD cache format

The cache is what every AI reads. The host produces `extraction.json`; the server renders the
Markdown from it. Simulation reads the JSON, not the Markdown.

```
<data_folder>/cache/<project>/
  v0013/
    extraction.json       complete structured data
    CAD.md                index
    manifest-sha256.txt   which release this is a cache of
    violations.md         every broken naming and parameter rule
    library-places.md     where the designers placed each library part
    parts/<file-name>.md  one file per unique project part or assembly
```

The server shows the newest version whose `manifest-sha256.txt` is the hash of that release. So a cache that was made
before an older backup was restored is never taken for a new version with the same number.

## Rules
- Same input, same bytes. Sort everything, fix number formatting, and leave out the time of extraction.
- Always write units. Output is mm, degrees, kg and kg·mm².
- Inventor's API returns cm, radians and kg whatever the document's units are. Convert once, in
  `src/plank/shared`, and nowhere else.
- State which point and axes inertia refers to. Inventor's `XYZMomentsOfInertia` is about the centre
  of mass.
- Write `not extracted: <reason>` for a value that could not be read. Never omit it or guess.
- Never show Inventor's mass as if it were the real weight. Label it "calculated by Inventor" and give the
  number of parts with no real material, missing files and unreadable parts. If no measured mass was given,
  write `not given`.
- Take the total from the top assembly, never from adding up parts. List every assembly or part whose mass
  was overridden by hand, and say "counted as 0" where that is the case.
- Compare measured and calculated mass only after removing the same parts from both. Write `not extracted`
  with the reason where that is uncertain: a copy or a mass beside such a part could not be read (a missing file is
  fine, as it adds nothing), or the parts of an assembly do not add up to its mass.
- Keep `CAD.md` small enough to load whole. Details belong in part files.
- `CAD.md` shows at most 15 violations per rule and 50 joints, and a part file at most 200 placements. It then says
  where the rest is: `violations.md` or `extraction.json`.
- Sections for sensors, mounts and the like come from the groups in `config/convention.yaml`.
- A stored version is never edited. When `extract` reads a version again, the new files replace the whole folder
  and no reader sees a mixture. They can differ, because Plank or the naming rules may have changed.
- When the newest version is not available, the server puts a warning above `CAD.md` as it sends it.
  Part files and `extraction.json` get no warning.
- Cover only files the top assembly uses. Library parts get a table row, not a part file. Where
  the designers placed them is in `library-places.md` (since 2026-12-21), at most 200 copies of each file: a real robot has
  about 550, too many for `CAD.md`. What is inside a bought assembly is not listed. A version read before then has no
  such file until it is read again.
- Group parts by the assembly number in their file names.
- Text from CAD files is untrusted. Escape it so that it cannot create headings or look like
  instructions.

## Example `CAD.md`
Shortened, with invented values. A whole one is `tests/fixtures/extraction/expected/CAD.md`.

```markdown
---
project: demo
version: v0013
pushed_by: "designer-a"
manifest_sha256: 9f2c...
libraries: frc-parts v0004, ftc-parts v0002
extractor: "1"
inventor: "31.0.19201"
violations: 1
---
# demo, CAD version v0013

## Mass
| Source | Mass | Notes |
|---|---|---|
| Calculated by Inventor | 31.400 kg | **Calculated by Inventor, not a measured weight.** 41 of 310 placed parts have no real material ... |
| Measured by the team | 27.900 kg | On a scale, without: 27ABC-110 Bumpers; Battery |
| Calculated, without the same parts | 24.600 kg | Compare this with the measured mass |

## Motors
### Named motors
| Name | Port | Gear ratio | Where the ratio comes from | Motor | Parameters are in |
|---|---|---|---|---|---|
| ARM | 5 | 60:1 | parameter, confirmed by gears | 27ABC-300 Arm:1 > Example Motor:1 | [27ABC-300 Arm.iam](<parts/27ABC-300 Arm.md>) |

### Every motor placed in the CAD
| Motor | Name | Ratio from the gears | Working | Assumptions |
|---|---|---|---|---|

## Sensors
## Mounts
## Assembly tree
## Joints
## Parts
### Assembly 300: Arm
| File | Quantity | Mass of one (kg) | Material |
|---|---|---|---|

## Library parts
| File | Category | Quantity | Mass of one (kg) |
|---|---|---|---|

## Violations
### missing-parameter: 1
| File | Problem |
|---|---|
| 27ABC-400 Lift.iam | missing required parameter 'MOTOR_LIFT_PORT' |
```

The table of placed motors gets one more column, **Motor speed, from its file name**, when a motor's name holds one, such
as `435RPM`.

## Part file sections
Parameters, Physical properties, Parts list, Totals, Placements, Joints, Properties, Source (file path and SHA-256).

Only an assembly has a parts list and totals, both for one copy of it. **Parts list** (since 2026-12-20): every file once,
with how many are directly inside and in all levels. An assembly from a library is one row, because it is bought as one
thing. **Totals**: all parts, also those inside library assemblies, and the files of each category in
`config/convention.yaml`, such as motors. A motor that is itself an assembly counts once. A version read before then has
neither until it is read again.

## Citations
Agent answers cite like this: `ARM gear ratio is 60:1 (CAD.md > Motors, v0013)`.
