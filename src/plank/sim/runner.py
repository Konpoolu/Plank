"""Steps the model, turns duties into motor torques, and reads what the motors' encoders would give."""

from dataclasses import dataclass

import mujoco

from plank.sim.builder import Model

TICK = 0.02  # s: the team's program answers every 20 ms, like an FRC robot's loop


@dataclass(frozen=True)
class Reading:
    position_rot: float  # motor rotations, as a motor controller's encoder counts them
    velocity_rpm: float


# For each of these MuJoCo sets everything back to the start, the time too
RAN_AWAY = (
    mujoco.mjtWarning.mjWARN_BADQPOS,
    mujoco.mjtWarning.mjWARN_BADQVEL,
    mujoco.mjtWarning.mjWARN_BADQACC,
)


FAR_PAST_LIMIT = 100  # mm or degrees. Fast mechanisms go up to 30 past a limit before it stops them


class Unstable(Exception):
    """MuJoCo's numbers ran away. It would start again by itself and go on, so the run is stopped instead."""


class Simulation:
    def __init__(self, model: Model):
        self.model = model
        self.mj = mujoco.MjModel.from_xml_string(model.xml)
        self.data = mujoco.MjData(self.mj)
        self._joints = [(joint, self.mj.joint(joint.name)) for joint in model.joints]
        self._limits = {joint.name: joint.settings.limits for joint in model.joints}
        for joint, found in self._joints:
            self.data.qpos[found.qposadr[0]] = joint.to_model(joint.settings.start)
        mujoco.mj_forward(self.mj, self.data)
        self.steps = round(TICK / self.mj.opt.timestep)

    @property
    def time(self) -> float:
        return self.data.time

    def tick(self, duties: dict[str, float]) -> None:
        """20 ms with these duties, from -1 to 1, by motor name. A motor that is not named gets 0."""
        began = self.data.time
        for joint, found in self._joints:
            if joint.driven_by:
                duty = max(-1.0, min(1.0, duties.get(joint.driven_by.name, 0.0)))
                # The motor's push; its braking with speed is the joint's damping (BuiltJoint.motor)
                self.data.qfrc_applied[found.dofadr[0]] = joint.motor()[0] * duty
        for _ in range(self.steps):
            mujoco.mj_step(self.mj, self.data)
            if any(self.data.warning[kind].number for kind in RAN_AWAY):
                raise Unstable(f"The simulation became unstable after {began:.3f} s, so it was stopped.")
        for name, value in self.joints().items():
            limits = self._limits[name]
            if limits and not limits[0] - FAR_PAST_LIMIT <= value <= limits[1] + FAR_PAST_LIMIT:
                raise Unstable(
                    f"Joint {name} went far past its limits after {began:.3f} s, which no real one can,"
                    " so the simulation was stopped."
                )

    def joints(self) -> dict[str, float]:
        """Each joint's position in degrees or mm."""
        return {
            joint.name: joint.from_model(self.data.qpos[found.qposadr[0]]) for joint, found in self._joints
        }

    def motors(self) -> dict[str, Reading]:
        read = {}
        for joint, found in self._joints:
            if drive := joint.driven_by:
                turns = joint.output_turns(self.data.qpos[found.qposadr[0]]) - joint.output_turns(
                    joint.to_model(joint.settings.start)
                )  # an encoder starts at 0
                speed = joint.output_turns(self._speed(found))
                read[drive.name] = Reading(turns * drive.ratio, speed * drive.ratio * 60)
        return read

    def _speed(self, found) -> float:
        return self.data.qvel[found.dofadr[0]]
