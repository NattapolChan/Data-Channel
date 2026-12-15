from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Callable, List

@dataclass(frozen=True)
class Message:
    topic: str
    payload: bytes

Handler = Callable[[Message], None]
Undeclare = Callable[[], None]

class Delivery(Enum):
    RELAX = "relax"      # for telemetry: allow drop under congestion
    RELIABLE = "reliable"  # commands/status: block until queued, never drop

class PubSub(ABC):

    @abstractmethod
    def start(self, listen_endpoint: str, connect_peers: List[str]) -> int: ...

    @abstractmethod
    def publish(self, topic: str, payload: bytes, delivery: Delivery = Delivery.RELAX) -> None: ...

    @abstractmethod
    def subscribe(self, topic: str, handler: Handler) -> Undeclare: ...

    @abstractmethod
    def declare_liveliness(self, key: str) -> Undeclare: ...

    @abstractmethod
    def watch_liveliness(self, key: str, on_change: Callable[[bool], None]) -> Undeclare: ...

    @abstractmethod
    def peers(self) -> List[str]: ...

    @abstractmethod
    def close(self) -> None: ...
