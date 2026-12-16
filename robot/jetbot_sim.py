"""
Mock of https://github.com/NVIDIA-AI-IOT/jetbot/blob/master/jetbot/robot.py
simplified.
"""
import logging

log = logging.getLogger(__name__)

class Motor:
    def __init__(self) -> None:
        self.value = 0.0

class SimulatedRobot:
    def __init__(self, base_reading: float = 25.5) -> None:
        self.left_motor = Motor()
        self.right_motor = Motor()
        self._base_reading = base_reading

    def set_motors(self, left_speed: float, right_speed: float) -> None:
        def _clamp(speed: float) -> float:
            return max(-1.0, min(1.0, float(speed)))
        new = (_clamp(left_speed), _clamp(right_speed))
        old = (self.left_motor.value, self.right_motor.value)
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
        return self._base_reading
