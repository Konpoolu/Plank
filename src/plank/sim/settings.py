"""`simulation.yaml`: what the CAD does not say, given by the team (docs/simulation.md)."""

import math
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import Field, field_validator, model_validator

from plank.shared.schema import ProjectId, Schema, VersionId

Positive = Annotated[float, Field(gt=0)]
Direction = tuple[float, float, float]


def path_of(text: str) -> tuple[str, ...]:
    """'27ABC-300 Arm:1/Example Motor:1' as the names of an occurrence's path, from the top assembly down."""
    names = tuple(name.strip() for name in text.split("/"))
    if not all(names):
        raise ValueError(f"'{text}' is not a path of occurrences, such as 27ABC-300 Arm:1/Example Motor:1")
    return names


class JointKind(StrEnum):
    HINGE = "hinge"
    SLIDE = "slide"


class Joint(Schema):
    name: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,40}$")]
    kind: JointKind
    moves: Annotated[list[str], Field(min_length=1)]
    axis: Direction
    through_mm: tuple[float, float, float] = (0, 0, 0)  # only a hinge needs it
    limits: tuple[float, float] | None = None  # degrees for a hinge, mm for a slide
    start: float = 0
    motor: str | None = None  # a motor's name in the CAD, as in MOTOR_ARM_PORT
    mm_per_turn: Positive | None = None  # a slide with a motor: travel for one turn of the last driven part

    @field_validator("axis")
    @classmethod
    def _not_zero(cls, axis: Direction) -> Direction:
        if math.hypot(*axis) < 1e-9:
            raise ValueError("an axis needs a direction; [0, 0, 0] has none")
        return axis

    @model_validator(mode="after")
    def _fits(self):
        for text in self.moves:
            path_of(text)
        if self.limits and not self.limits[0] < self.limits[1]:
            raise ValueError(f"joint {self.name}: the lower limit must come first")
        if self.limits and not self.limits[0] <= self.start <= self.limits[1]:
            raise ValueError(f"joint {self.name}: it must start inside its limits")
        if self.kind is JointKind.SLIDE and self.motor and self.mm_per_turn is None:
            raise ValueError(f"joint {self.name}: a slide with a motor needs mm_per_turn")
        return self


class Motor(Schema):
    stall_torque_nm: Positive
    free_speed_rpm: Positive
    count: Annotated[int, Field(ge=1, le=8)] = 1
    efficiency: Annotated[float, Field(gt=0, le=1)] = 1.0  # said in every report


class SimulationSettings(Schema):
    project: ProjectId
    version: VersionId
    up: Direction
    measured_mass_kg: Positive | None = None
    not_on_scale: list[str] = []
    leave_out: list[str] = []
    joints: list[Joint] = []
    motors: dict[str, Motor] = {}

    @model_validator(mode="after")
    def _fits(self):
        if math.hypot(*self.up) < 1e-9:
            raise ValueError("up needs a direction; [0, 0, 0] has none")
        for text in self.not_on_scale + self.leave_out:
            path_of(text)
        names = [joint.name for joint in self.joints]
        if len(set(names)) != len(names):
            raise ValueError("two joints have the same name")
        if "t" in names:
            raise ValueError("a joint cannot be named t, because 't' is the column for the time in run.csv")
        motors = [joint.motor for joint in self.joints if joint.motor]
        for motor in sorted({motor for motor in motors if motors.count(motor) > 1}):
            raise ValueError(f"motor {motor} moves two joints, and each would get all of its torque")
        for joint in self.joints:
            if joint.motor and joint.motor not in self.motors:
                raise ValueError(f"joint {joint.name} uses motor {joint.motor}, which is not under motors")
        return self


def load_settings(file: Path) -> SimulationSettings:
    try:
        written = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ValueError(f"{file} is not a YAML file that can be read: {error}") from None
    return SimulationSettings.model_validate(written or {})
