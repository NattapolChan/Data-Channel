"""
Example robot and model, not part of the data channel.

TerrainRobot mocks the JetBot API (https://github.com/NVIDIA-AI-IOT/jetbot/blob/master/jetbot/robot.py)
on a straight track: forward/backward move it, and its sensor reads the terrain height under it.
classify is the Player's stand-in model: steep terrain is a warning.
"""
import logging
import math
import time
from typing import Callable

from examples import config

log = logging.getLogger(__name__)


def terrain_height(x_m: float) -> float:
    return config.TERRAIN_BASE + config.TERRAIN_AMPLITUDE * math.sin(x_m)


def classify(state: float) -> str:
    return "warning" if state > config.WARN_THRESHOLD else "normal"


class Motor:
    def __init__(self) -> None:
        self.value = 0.0


class TerrainRobot:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.left_motor = Motor()
        self.right_motor = Motor()
        self._clock = clock
        self._x = 0.0
        self._moved_at = clock()

    def set_motors(self, left_speed: float, right_speed: float) -> None:
        def _clamp(speed: float) -> float:
            return max(-1.0, min(1.0, float(speed)))
        self._move()
        new = (_clamp(left_speed), _clamp(right_speed))
        old = self.motors
        self.left_motor.value, self.right_motor.value = new
        if old != new:
            log.info("motor speed changed: (%.2f, %.2f) -> (%.2f, %.2f)", *old, *new)

    def forward(self, speed: float = 1.0) -> None:
        self.set_motors(speed, speed)

    def backward(self, speed: float = 1.0) -> None:
        self.set_motors(-speed, -speed)

    def left(self, speed: float = 1.0) -> None:
        self.set_motors(-speed, speed)

    def right(self, speed: float = 1.0) -> None:
        self.set_motors(speed, -speed)

    def stop(self) -> None:
        self.set_motors(0.0, 0.0)

    @property
    def motors(self) -> tuple[float, float]:
        return self.left_motor.value, self.right_motor.value

    def read_sensor(self) -> float:
        self._move()
        return terrain_height(self._x)

    def _move(self) -> None:
        # only the average wheel speed moves it along the track; turning in place does not
        now = self._clock()
        dt, self._moved_at = now - self._moved_at, now
        self._x += sum(self.motors) / 2 * config.ROBOT_MAX_SPEED_MPS * dt
