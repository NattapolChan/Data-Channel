import logging
import threading
import time
from typing import Callable

from google.protobuf.message import Message as Proto

from pkg import topics
from pkg.codec import Command, ProcessedData, SensorData, StatusEvent, to_json
from pkg.pubsub import Delivery, Message, PubSub

log = logging.getLogger("user")

def log_received(topic: str, msg: Proto) -> None:
    latency = ""
    if isinstance(msg, (SensorData, ProcessedData)):
        latency = f" latency={(time.time_ns() - msg.ts_ns) / 1e6:.2f}ms"
    log.info("recv %s %s%s", topic, to_json(msg), latency)


class UserSession:
    def __init__(self, ps: PubSub, robot_id: str, session_token: str) -> None:
        self._ps = ps
        self._robot_id = robot_id
        self._token = session_token
        self._peers_alive = {role: threading.Event() for role in ("robot", "player")}
        self.ended = threading.Event()

    def start(self) -> None:
        rid = self._robot_id
        for topic, msg_type in ((topics.sensor(rid), SensorData),
                                (topics.processed(rid), ProcessedData),
                                (topics.status(rid), StatusEvent)):
            self._ps.subscribe(topic, self._decoder(msg_type))
        for role, alive_event in self._peers_alive.items():
            self._ps.watch_liveliness(topics.alive(rid, role), self._liveliness_handler(role, alive_event))
        self._ps.declare_liveliness(topics.alive(rid, "user"))

    def wait_ready(self, timeout: float) -> bool:
        # each node declares its subscribers before its token, so seeing the token means
        # commands sent from now on reach it
        deadline = time.monotonic() + timeout
        return all(e.wait(max(0.0, deadline - time.monotonic())) for e in self._peers_alive.values())

    def send_command(self, command: str, speed: float = 0.0) -> None:
        cmd = Command(command=command, speed=speed, session_token=self._token, ts_ns=time.time_ns())
        self._ps.publish(topics.command(self._robot_id), cmd.SerializeToString(), Delivery.RELIABLE)

    def send_data(self, text: str) -> None:
        self._publish_status("data", text)

    def _publish_status(self, event_type: str, detail: str) -> None:
        event = StatusEvent(source="user", type=event_type, detail=detail, ts_ns=time.time_ns())
        self._ps.publish(topics.status(self._robot_id), event.SerializeToString(), Delivery.RELIABLE)

    def _liveliness_handler(self, role: str, alive_event: threading.Event) -> Callable[[bool], None]:
        def on_change(alive: bool) -> None:
            if alive:
                alive_event.set()
            else:
                alive_event.clear()
                if role == "player" and not self.ended.is_set():  # set first when the user leaves
                    log.warning("session ended: the cloud stopped the player (run `list` for the robot's status)")
                    self.ended.set()
                else:
                    log.warning("%s left the mesh", role)
        return on_change

    def _decoder(self, msg_type: type[Proto]) -> Callable[[Message], None]:
        return lambda msg: log_received(msg.topic, msg_type.FromString(msg.payload))
