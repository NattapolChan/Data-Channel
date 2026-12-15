import logging
import time
from typing import Callable

from google.protobuf.message import Message as Proto

from pkg import topics
from pkg.codec import Command, ProcessedData, SensorData, StatusEvent, to_json
from pkg.pubsub import Delivery, Message, PubSub

log = logging.getLogger("user")

Receiver = Callable[[str, Proto], None]

def log_received(topic: str, msg: Proto) -> None:
    latency = ""
    if isinstance(msg, (SensorData, ProcessedData)):
        latency = f" latency={(time.time_ns() - msg.ts_ns) / 1e6:.2f}ms"
    log.info("recv %s %s%s", topic, to_json(msg), latency)


class UserSession:
    def __init__(self, ps: PubSub, robot_id: str, session_token: str,
                 on_receive: Receiver = log_received) -> None:
        self._ps = ps
        self._robot_id = robot_id
        self._token = session_token
        self._on_receive = on_receive

    def start(self) -> None:
        rid = self._robot_id
        for topic, msg_type in ((topics.sensor(rid), SensorData),
                                (topics.processed(rid), ProcessedData),
                                (topics.status(rid), StatusEvent)):
            self._ps.subscribe(topic, self._decoder(msg_type))
        self._ps.declare_liveliness(topics.alive(rid, "user"))

    def send_command(self, command: str, speed: float = 0.0) -> None:
        cmd = Command(command=command, speed=speed, session_token=self._token, ts_ns=time.time_ns())
        self._ps.publish(topics.command(self._robot_id), cmd.SerializeToString(), Delivery.RELIABLE)

    def send_data(self, text: str) -> None:
        event = StatusEvent(source="user", type="data", detail=text, ts_ns=time.time_ns())
        self._ps.publish(topics.status(self._robot_id), event.SerializeToString(), Delivery.RELIABLE)

    def _decoder(self, msg_type: type[Proto]) -> Callable[[Message], None]:
        return lambda msg: self._on_receive(msg.topic, msg_type.FromString(msg.payload))
