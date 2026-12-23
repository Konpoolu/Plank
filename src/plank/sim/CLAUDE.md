# sim

Rigid-body simulation in MuJoCo, built from `extraction.json`.

Plan and decisions: docs/simulation.md. Run: `python -m plank.sim run --settings simulation.yaml -- PROGRAM`.
- `settings.py`: `simulation.yaml`, what the team declares (joints, motors, up, measured mass)
- `builder.py`: extraction and settings to MuJoCo's XML. Stops and names anything missing
- `runner.py`: steps the model in 20 ms ticks, motor torques, encoder readings
- `program.py`: the team's program in a process of its own, one JSON line each way. Keep the protocol small:
  `examples/sim-java/PlankSim.java` parses it in Java 8 and must change with it
- MuJoCo 4.2 facts, tested: `fullinertia` is `xx yy zz xy xz yz` as matrix entries (Inventor's sign, other
  order); invalid inertia is refused when the XML is compiled, so `build` compiles it to name the part

Rules:
- MuJoCo uses no built-in units; we use metres, kilograms, seconds and radians. Convert through
  `plank.shared.units`.
- Inertia from Inventor is about the centre of mass. Do not shift it twice.
- If mass, inertia or a joint is missing, stop and name it. Do not substitute a default silently.
- Run the team's program in a separate process with a time limit.
- Check new behaviour against a case that can be calculated by hand.
