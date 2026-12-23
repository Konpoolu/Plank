# Simulation (milestone 7)

**Done when:** a test mechanism moves as hand calculation predicts, and the team's program drives the real assembly
(docs/PLAN.md). Built on 2026-12-20.

## What it does
`python -m plank.sim run` builds a MuJoCo model of one version of a design from its `extraction.json`, starts the
team's program as a process of its own, and steps the two together. Every 20 ms of simulated time it sends the program
what the motors' encoders would read, and the program answers with a duty cycle for each motor. At the end it writes
a CSV of every step and a short report, which names every assumption that was used.

Install it with `install\Install Plank simulation.cmd`, whose command is `plank-sim run`, or with
`python -m pip install ".[sim]"`. It runs on the programmer's PC, never on the server, because it runs the team's program, which is code (decision 75).

## The settings file: `simulation.yaml`
The CAD has no joints that mean anything (PLAN.md), so the team declares them. The file sits in the robot program's
repository, beside the code that uses the same motor names (decision 74).

```yaml
project: demo                   # the design in Plank
version: v0001                  # pinned, so a new push does not change a test by itself
up: [0, 0, 1]                   # which way is up in the top assembly's coordinates. Required: teams differ
measured_mass_kg: 6.0           # optional (decision 28)
not_on_scale: []                # occurrences that were not weighed; they keep their CAD mass
leave_out: ["27ABC-400 Lift:1"] # occurrences not simulated at all, with everything inside them
joints:
  - name: arm
    kind: hinge                 # or slide
    moves: ["27ABC-300 Arm:1"]  # occurrences, by their path; everything inside them moves too
    axis: [0, 1, 0]             # direction in the top assembly's coordinates; positive turns right-handed
    through_mm: [0, 0, 300]     # a point on the axis (hinge), in the top assembly's coordinates
    limits: [-10, 120]          # optional: degrees for a hinge, mm for a slide
    start: 0                    # optional: where it starts, in the same units
    motor: ARM                  # a motor's name in the CAD (MOTOR_ARM_PORT): its ratio comes from the CAD
    mm_per_turn: null           # a slide only: how far it moves for one turn of the last driven part
motors:                         # from each motor's data sheet. Plank has no table of motors (decision 77)
  ARM: {stall_torque_nm: 2.6, free_speed_rpm: 5676, count: 1, efficiency: 1.0}
```

Rules, so that nothing is filled in by guessing (src/plank/sim/CLAUDE.md):
- Every part that is simulated needs its mass, centre of mass, inertia and position from the CAD. If one is missing, the
  builder stops and names it. Leave it out on purpose with `leave_out`.
- An assembly whose mass was typed in by hand is one body: its parts no longer add up to it.
- A joint's motor must have a ratio in the CAD. Otherwise the builder stops and says why the CAD has none.
- Joints may sit inside other joints (a wrist on an arm). A path in `moves` may not belong to two joints at one level. A motor
  moves one joint only, and `leave_out` and `not_on_scale` may name only what is in the version.
- Everything that no joint moves is the base, fixed to the world (decision 76).

## The program's side: one line of JSON each way
The program reads one line from its input and writes one line to its output, every 20 ms of simulated time. The
simulation waits for each answer, so a run gives the same result every time, however fast the PC is (decision 78).

```
to the program:   {"t": 0.02, "motors": {"ARM": {"position_rot": 0.13, "velocity_rpm": 410.0}}, "joints": {"arm": 0.8}}
from the program: {"motors": {"ARM": 0.5}}
```
- Positions and speeds are those of the motor, as its controller's encoder gives them: rotations, and rpm. `joints` gives
  each joint's position in degrees or mm, for tests.
- A duty is from -1 to 1. A motor the program does not name gets 0. A name that moves no joint here is ignored and
  listed in the report, because it may be misspelled.
- The program gets `--time-limit` seconds of real time for the whole run (default 120). If it hangs, writes something
  that is not such a line, or ends early, the run stops and says so. Its errors are kept in the report.
- `examples/sim-python/arm_to_angle.py` is an example in Python. `examples/sim-java/PlankSim.java` is the same
  protocol for Java, in Java 8 with no libraries, so that an FRC or FTC project can copy it; `ArmToAngle.java` uses it.
  Wiring it into a team's motor classes, so that their own robot program runs in the simulation, is not done yet.

## How the model is built (`src/plank/sim/builder.py`)
- Lengths go from mm to m, inertia from kg·mm² to kg·m², with `plank.shared.units`.
- Each part occurrence is a MuJoCo body placed where the CAD puts it, with its own mass, centre of mass and inertia.
  MuJoCo adds up the bodies of one joint. Inventor gives inertia about the centre of mass in the part's own axes, which
  is what MuJoCo's `fullinertia` takes. MuJoCo wants the six numbers as `xx yy zz xy xz yz`, Inventor gives
  `xx yy zz xy yz xz`, and both use the same sign. Checked by experiment with MuJoCo 4.2.0 on 2026-12-20.
- A joint's body hangs from the body of the joint it sits in, or from the base.
- No collision shapes: joint limits stop a mechanism (decision 76). MuJoCo's own limits are soft: a motor held a light
  lift 82 mm past its end. Plank's are stiffer (`HARD_LIMIT`) and the steps are 1 ms: a fast mechanism goes a few
  mm past and comes back. A joint more than 100 mm or degrees past its limit stops the run (2026-12-21).
- A motor is a torque on its joint, worked out at every step from the duty and the motor's speed (decision 77):
  `torque = count × efficiency × ratio × stall_torque × (duty − motor_speed / free_speed)`, with
  `motor_speed = ratio × joint_speed`. A slide turns this into a force with `mm_per_turn`. The part that grows with
  speed is given to MuJoCo as the joint's damping, which it works out implicitly. Applied as a force at every step, it
  made a light lift with a high ratio blow up (found in the tests on 2026-12-20). If MuJoCo still reports numbers
  running away, the run stops and says so: MuJoCo itself would quietly start again and go on.
- The motor's own rotor inertia is left out.
- No friction and no damping, unless a later version adds them. The report says so.

## Decisions (confirmed by the project lead on 2026-12-20)
74. Joints are declared in `simulation.yaml`, kept in the robot program's repository (was Q14). User parameters would
    need eight or more numbers for each joint, and only designers can change them. Documents beside the CAD would need
    a new server route, because programmers may not download CAD files.
75. The simulation runs on the programmer's PC, as `python -m plank.sim`. The server never runs a team's program.
76. Mechanisms only, on a base fixed to the world. No collision shapes and no drive base on a floor. This cuts part of
    PLAN.md ("parts get simple collision shapes"), with the project lead's yes.
77. Motors: a straight-line torque and speed model from numbers that the team copies from the data sheet.
78. The program talks one JSON line each way every 20 ms, in step with the simulation.
79. MuJoCo is an optional extra, `.[sim]`, so the server and the Windows host do not install it.

## Tests that show it is done
- A compound pendulum swings with the period that `2π√(I/(m·g·d))` gives for a small swing.
- An arm with a motor and no gravity on it speeds up as `ω(t) = ω_free/ratio × (1 − e^(−t/τ))` predicts, with
  `τ = J·ω_free / (ratio² × stall_torque)`.
- A lift held still by its motor needs the duty that the force of gravity on it gives.
- With a measured mass, the total is the measured one and parts not on the scale keep their mass.
- The example programs, in Python and in Java, drive the invented robot's arm (tests/fixtures/extraction) to an angle
  and hold it.
- A program that hangs or writes nonsense is stopped, and the report says why.

## Not done in this milestone
- Running a team's own WPILib or FTC program: `PlankSim.java` exists, but nobody has wired it into their motor code.
- Collision, wheels and a drive base on the floor; friction and backlash.
- A page in the portal.
- Running against the team's real robot. Its CAD has no `simulation.yaml` yet, and someone must measure the joints.
