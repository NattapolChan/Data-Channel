from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, List

@dataclass
class Message:
    topic: str
    payload: bytes
    timestamp_ns: int

class PubSub(ABC):
    @abstractmethod
    def start(self, listen_endpoint: str, connect_peers: List[str]) -> None: ...

    @abstractmethod
    def add_peer(self, endpoint: str) -> None: ...

    @abstractmethod
    def publish(self, topic: str, payload: bytes) -> None: ...

    @abstractmethod
    def subscribe(self, topic: str, handler: Callable[[Message], None]) -> Callable[[], None]: ...

    @abstractmethod
    def close(self) -> None: ...
