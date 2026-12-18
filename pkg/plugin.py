import importlib
from typing import Callable, Protocol


class Robot(Protocol):
    """What the edge agent drives: the JetBot motor API plus one sensor reading."""

    def forward(self, speed: float) -> None: ...
    def backward(self, speed: float) -> None: ...
    def left(self, speed: float) -> None: ...
    def right(self, speed: float) -> None: ...
    def stop(self) -> None: ...
    def read_sensor(self) -> float: ...


Model = Callable[[float], str]  # the Player's analysis: sensor state -> status


def load(spec: str):
    """Load "package.module:name", so core code never imports a robot or model."""
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)
