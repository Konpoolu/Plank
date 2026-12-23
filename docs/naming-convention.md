# CAD naming convention

The machine-readable version is [`config/convention.yaml`](../config/convention.yaml). Change both
together. Examples here use an invented project, `27ABC`.

These are one team's rules. Each deployment supplies its own, and Plank must not assume them in code.

## File names
This is the scheme the design team already uses.

```
27ABC-200-001 Main Plate.ipt
|     |   |   `-- description
|     |   `------ part number within the assembly
|     `---------- assembly number
`---------------- project: two-digit year, then a three-letter code
```

| Number | Meaning | Example |
|---|---|---|
| `000`, no part number | Top assembly of the robot | `27ABC-000 Robot.iam` |
| `100`, `200`, ... `1000` | Subsystem, in a folder of the same name | `27ABC-200 Intake.iam` |
| `110`, `210`, ... | Sub-assembly of that subsystem | `27ABC-210 Intake Rollers.iam` |
| `-000` | Usually the multibody part that others derive from | `27ABC-200-000 Intake Multibody.ipt` |
| `-001` and up | Individual parts | `27ABC-200-001 Main Plate.ipt` |

- Every `.ipt` needs a part number. An `.iam` may have one.
- A number identifies one file. A mirrored or revised part needs its own number.
- File names must be unique across the project and library, because the team's Inventor project file
  has unique file names turned on.
- Subsystem numbers are per robot. Read the name from the file; do not assume that 200 is an intake.

**Which revision is current?** Old and new versions of a subsystem can sit side by side (`V2`,
`REV2`). Names do not decide it: the current one is whatever the top assembly uses. Other files are
stored but not extracted or checked.

## Parts libraries
Purchased and standard parts come from shared folders beside the robot's folder, mainly
`FRC Parts Library`. A robot can use more than one, so `libraries` in the configuration is a list. Their files follow their own names and are never checked against this scheme. Handling is
described in section 3 of [PLAN.md](PLAN.md).

## User parameters (draft)
File names cannot carry ports and ratios, so designers add these as Inventor **user parameters**.
This part is still a proposal (Q5 in [DECISIONS.md](DECISIONS.md)). `<NAME>` is the mechanism in
capitals. Put each parameter in the part or assembly it describes, and define it once.

**Repeated modules are the exception.** Copies of one file share its parameters, so a swerve module placed four
times cannot hold four ports. Put those ports in the assembly that places the modules, with a name for each
copy: `MOTOR_FRONT_LEFT_DRIVE_PORT`, `MOTOR_FRONT_RIGHT_DRIVE_PORT` and so on.

| Parameter | Unit | Required | Meaning |
|---|---|---|---|
| `MOTOR_<NAME>_PORT` | none (`ul`) or text | every motor | FRC: CAN ID, a whole number. FTC: the name in the robot configuration |
| `MOTOR_<NAME>_RATIO` | none (`ul`) | motors with their own gearbox, and motors whose ratio cannot be worked out from gears | Motor turns per output turn; 60 means 60:1. From the motor itself to the output, so it includes the motor's own gearbox |
| `SENSOR_<NAME>_PORT` | none (`ul`) or text | every sensor | Same as for motors |
| `MOUNT_<NAME>_X`, `_Y`, `_Z` | length | every mount | Position from the top assembly's origin |
| `WHEEL_<NAME>_DIAMETER` | length | every wheel | Outside diameter |
| `LIMIT_<NAME>_MIN`, `_MAX` | angle or length | every moving joint | Allowed travel |

Two optional parameters belong in the top assembly:

| Parameter | Unit | Meaning |
|---|---|---|
| `MEASURED_MASS` | mass | What the real machine weighs on a scale |
| `MEASURED_MASS_EXCLUDES` | text | Parts or assemblies not on the scale, separated by `;`, for example `27ABC-110 Bumpers; Battery`. Write `none` if everything was |

Use the parameters above for parts in the project, not the library. A gear ratio belongs to the robot, so never add
it to a shared library motor.

On 2026-12-16 one real robot had one of these parameters, a ratio, and none had a port. The team has done little of its wiring
in CAD, so Plank answers most questions about ports and CAN IDs of its robots with "not in cache".

## Facts in file names
Designers usually put a gear's size in its file name (`24T Pulley`). Plank reads the tooth count and
labels it "from file name". A name alone does not show which gears drive each other. Plank works that
out from matching DP and centre distance, as described in [gear-ratios.md](gear-ratios.md). For this,
a custom gear's name needs its teeth and DP, for example `27ABC-500-018 Hood 10T Gear 20DP.ipt`.

## What gets reported
Reports are warnings and do not stop a push, except a missing file: an ordinary push stops for that (see
[file-manager.md](file-manager.md)). Before a push, the file manager checks the file names only. The rest is checked by
the Windows host (milestone 3).

- File name that does not match, or has the wrong project code
- Part with no part number
- File that is in use but missing, in a version that was pushed without the check
- Part whose material is still `Generic` (`placeholder_materials` in the configuration), because its mass is
  then unreliable. Skipped if the mass was typed in by hand
- Two files in use with the same number
- `LIMIT_<NAME>_MIN` larger than `LIMIT_<NAME>_MAX`, or one a length and the other an angle
- Two files with the same file name
- More library motors or sensors placed than have parameters
- Group parameter that is not in capitals
- Parameter group with a member missing, the wrong unit type, or an empty port
- `MEASURED_MASS` without `MEASURED_MASS_EXCLUDES`, or an excluded name that is not in the CAD
- Ratio parameter that disagrees with the gears (milestone 3)
- Same parameter defined twice with different values, or two motors or sensors sharing a port
- Name listed under `expected` in the configuration that does not exist
