"""An example robot program for `python -m plank.sim`: drives the arm to an angle and holds it there.

It reads one line from the simulation every 20 ms and answers with a duty for the motor ARM. A real program
takes the motor's name and ratio from Plank too (examples/frc-java). Only the encoder is used, as on a robot.

    python -m plank.sim run --settings simulation.yaml -- python examples/sim-python/arm_to_angle.py 45 6
"""

import json
import sys

TARGET_DEGREES = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
RATIO = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0  # motor turns per arm turn, from Plank
GAIN = 0.05  # duty for each degree off
SLOW_DOWN = 0.004  # duty for each motor rpm
BUILD_UP = 0.002  # duty added at every message for each degree off, near the target: it holds the weight


hold = 0.0
for line in sys.stdin:
    message = json.loads(line)
    motor = message["motors"]["ARM"]
    angle = motor["position_rot"] / RATIO * 360  # degrees from where the arm started
    off = TARGET_DEGREES - angle
    if abs(off) < 15:
        hold += BUILD_UP * off
    duty = GAIN * off + hold - SLOW_DOWN * motor["velocity_rpm"]
    print(json.dumps({"motors": {"ARM": max(-1.0, min(1.0, duty))}}), flush=True)
