from collections import defaultdict
from typing import Callable, Dict, List

from pkg.pubsub.interface import Delivery, Handler, Message, PubSub


class InMemoryBus:
    def __init__(self) -> None:
        self.nodes: List["InMemoryPubSub"] = []
        self._tokens: Dict[str, int] = defaultdict(int)
        self._watchers: Dict[str, List[Callable[[bool], None]]] = defaultdict(list)

    def set_token(self, key: str, delta: int) -> None:
        was_alive = self._tokens[key] > 0
        self._tokens[key] += delta
        if was_alive != (self._tokens[key] > 0):
            for watcher in list(self._watchers[key]):
                watcher(not was_alive)

    def watch(self, key: str, on_change: Callable[[bool], None]) -> None:
        self._watchers[key].append(on_change)
        if self._tokens[key] > 0:
            on_change(True)


class InMemoryPubSub(PubSub):
    def __init__(self, bus: InMemoryBus, name: str) -> None:
        self._bus = bus
        self.name = name
        self.published: List[tuple[str, bytes, Delivery]] = []
        self._subs: Dict[str, List[Handler]] = defaultdict(list)
        self._tokens: List[str] = []

    def start(self, listen_endpoint: str, connect_peers: List[str]) -> int:
        self._bus.nodes.append(self)
        return 0

    def publish(self, topic: str, payload: bytes, delivery: Delivery = Delivery.RELAX) -> None:
        self.published.append((topic, payload, delivery))
        for node in self._bus.nodes:
            if node is not self:
                for handler in list(node._subs[topic]):
                    handler(Message(topic, payload))

    def subscribe(self, topic: str, handler: Handler) -> None:
        self._subs[topic].append(handler)

    def declare_liveliness(self, key: str) -> None:
        self._tokens.append(key)
        self._bus.set_token(key, +1)

    def watch_liveliness(self, key: str, on_change: Callable[[bool], None]) -> None:
        self._bus.watch(key, on_change)

    def peers(self) -> List[str]:
        return [n.name for n in self._bus.nodes if n is not self]

    def close(self) -> None:
        self._bus.nodes.remove(self)
        while self._tokens:
            self._bus.set_token(self._tokens.pop(), -1)
        self._subs.clear()
