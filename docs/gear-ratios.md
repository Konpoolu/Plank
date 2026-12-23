# Working out gear ratios from CAD

Designers do not mark which gears drive each other, but the CAD shows it. Two spur gears mesh when they
have the same diametral pitch (DP) and their centres are the right distance apart. Plank applies that
rule in ordinary code. No AI model takes part.

**Where it is:** `src/plank/shared/gears.py` (which motor a name means), `gear_trains.py` (following the power) and
`gear_math.py` (geometry). Only the Windows host runs it. The words it looks for in
file names, and the names of the motor and belt parameters, are in `config/gears.yaml`.

**Tried on two real robots** (2026-12-15): of 28 motors, 9 got a ratio and 19 a reason why not. The four swerve drives gave
the ratio that their maker states. No other ratio has been compared with a physical robot.

## Reading a gear
From a name such as `10T Steel Spur Gear (20DP, 12T CD, Falcon Bore)`:

| Value | Example | Used for |
|---|---|---|
| Teeth | 10 | The ratio |
| Pitch: DP, or module for metric gears | 20 | Both gears must match. DP = 25.4 / module |
| Centre-distance teeth ("CD") | 12 | Spacing only. Equals the real tooth count when not given |

**Do not mix up teeth and CD teeth.** This pinion has 10 teeth but is made to sit where a 12-tooth gear
would. Using 12 in the ratio gives a wrong answer that looks reasonable.

A double gear, `50T-27T Double Gear (20DP)`, has two sets of teeth on one part. Keep both counts and
test each one. The two always turn together.

Skip suppressed parts: library assemblies contain switched-off alternatives.

The gear's axis is the one with the largest total area of round faces. (Counting faces picked a bolt hole on bevel
gears.) Its centre and width come from its position in the assembly.

## Spur gears: the mesh test
Two gears mesh when all of these are true:
1. Same pitch
2. Parallel axes
3. They overlap along the axis
4. Centre distance = (CD teeth A + CD teeth B) / (2 x DP) inches, within the tolerance.
   For metric gears: (teeth A + teeth B) x module / 2 mm

Example: a 10T (12T CD) pinion and a 60T gear at 20 DP mesh at (12 + 60) / 40 = 1.800 in. The
reduction is 60 / 10 = 6:1.

The tolerance is 0.005 in. One tooth changes the distance by 0.025 in at 20 DP and 0.0156 in at 32 DP, so
this allows a small added clearance without confusing neighbouring sizes. On the real robots, all 37 FRC
meshes were 0.003 in wide, and the closest wrong match that overlapped was 0.053 in off.

## Bevel and mitre gears
These turn the drive through a right angle, so centre distance does not apply. Two of them mesh when:
1. Same pitch
2. Axes at a right angle that meet, within 0.005 in
3. The meeting point is no further from each gear than the other gear's pitch radius (teeth / DP / 2)
4. Exactly one partner passes. If several do, report "not worked out"

On real robots this paired all 18 FTC mitre gears and all 4 swerve drive bevel pairs correctly.

## Belts
The team uses HTD 5 mm and GT3. A custom belt gives a ratio only if all of these agree:
1. Its parameters `pulley_1_teeth`, `pulley_2_teeth` and `pitch` (the distance between two teeth, a length)
2. Its shape: its two largest round ends are where the pulleys sit, and each has the radius teeth x pitch / (2 x pi)
3. Exactly one pulley inside each end, whose name gives the same number of teeth

The belt does not say which pulley drives, so follow the chain from the motor. The belt's own file name is not used. If it
contradicts the parameter `belt_teeth`, that is reported. Library belts have no such parameters, so their drives need
the `RATIO` parameter.

## From meshes to a ratio
1. Start at the pinion that shares an axis with a library motor. Some motors include a gearbox and
   are named by output speed (`435RPM`), by ratio (`20:1`, or `20 to 1` in a file name) or in words (`planetary`). Say
   that the ratio starts at the gearbox output. `20-1` is not recognised, because part numbers look like that.
2. Follow each mesh. Multiply by driven teeth / driving teeth.
3. Gears that share an axis and a shaft turn together, so continue from the next gear on that shaft. A hex shaft in hex
   holes is certain. Round bores on one round shaft without a bearing are taken to be fixed to it, and `CAD.md` states
   that as an assumption.
4. Stop when nothing else is driven. Then look around the whole train for anything that could carry the power further:
   other parts on the same axis, belts, gears that almost mesh, teeth cut into a shaft, parts that could not be read. If
   there is any, the ratio is "not worked out". A part or assembly that could not be read counts if it is in
   the drive's own assembly, on its axis, near its gears or without a position. Only bearings do not count.
5. A small gear at the end without a shaft, driven by a larger one, looks the same as the pinion of a second motor that
   Plank cannot see. That is "not worked out" too.

A ratio always names the last driven part, because the CAD cannot show a gear that is not drawn.

Show the working: `10T -> 60T, 18T -> 54T = 18:1`.

## When it cannot tell
Report "not worked out" with the reason. Never guess.
- A gear whose name gives no teeth or no pitch
- A shaft, bearing or unknown part whose name gives teeth, beside the last gear or on its axis. A gear with a "bearing
  bore" is an ordinary gear
- Two gears on one axis that may not be fixed together, such as one running on a bearing
- A train that splits, or a gear that fits two partners
- Chains, planetary gearboxes, racks and library belt drives. Use the parameter.

## Which motor a name means
A name such as `ARM` in `MOTOR_ARM_PORT` is never guessed from words. Its parameters describe a motor only if exactly one
motor is in the assembly that holds them, and that assembly is placed once. Otherwise `CAD.md` says that it cannot tell,
and lists every placed motor with its own ratio.

## Which value is used
| Parameter `MOTOR_<NAME>_RATIO` | Worked out from gears | `CAD.md` shows |
|---|---|---|
| Yes | Same, within 0.5% | The value, marked "confirmed by gears" |
| Yes | Different | The parameter, plus a violation showing both |
| Yes | Not worked out | The parameter |
| Yes, for a motor with its own gearbox | Smaller, or the same | The parameter, with the ratio of the gears beside it |
| No | Yes | The value, marked "worked out from gears", with the working |
| No | No | `not extracted`, with the reason |
| Unusable, or different values in two places | Anything | `not extracted`: somebody meant to set it, so the gears do not replace it |

The parameter is the whole ratio from motor to output, with the motor's own gearbox. The gears start at the output of that
gearbox, so for such a motor they can never confirm the parameter. They still contradict one that is smaller than their
own ratio, which is impossible. If both are the same, somebody may have forgotten the gearbox, so `CAD.md` shows both.

## Tests
- The example above, and a two-stage train
- A CD pinion, checking that the ratio uses real teeth
- Gears at the right distance with different DP, and at the right distance without overlapping
- Centre distance that is one tooth off
- A double gear, a metric pair and a mitre pair
- A module laid out like a swerve drive, with invented tooth counts
- Every part of three machines spoiled in eight ways: the right ratio or none, never a wrong one
- Gears and motors that cannot be read, in another assembly than the drive
