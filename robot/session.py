import logging
import threading
import time

from pkg import config, topics
from pkg.codec import MOVES, Command, SensorData, StatusEvent, to_json
from pkg.pubsub import Delivery, Message, PubSub

log = logging.getLogger("robot")

class RobotSession:
    def __init__(self, ps: PubSub, robot, robot_id: str, session_id: str, session_token: str) -> None:
        self.session_id = session_id
        self._ps = ps
        self._robot = robot
        self._robot_id = robot_id
        self._token: str | None = session_token
        self._lock = threading.Lock()

    def start(self) -> None:
        rid = self._robot_id
        self._ps.subscribe(topics.command(rid), self._on_command)
        self._ps.subscribe(topics.status(rid), self._on_status)
        self._ps.watch_liveliness(topics.alive(rid, "user"), self._on_user_liveliness)
        self._ps.declare_liveliness(topics.alive(rid, "robot"))

    def publish_sensor(self) -> None:
        with self._lock:  # commands change the motors under the same lock
            state = self._robot.read_sensor()
        sample = SensorData(state=round(state, 2), ts_ns=time.time_ns())
        self._ps.publish(topics.sensor(self._robot_id), sample.SerializeToString(), Delivery.RELAX)

    def end(self) -> None:
        with self._lock:
            self._token = None
            self._robot.stop()
        self._ps.close()

    def _on_command(self, msg: Message) -> None:
        cmd = Command.FromString(msg.payload)
        log.info("recv %s %s", msg.topic, to_json(cmd))
        with self._lock:
            error = self._apply(cmd)
        if error:
            log.warning("rejected command: %s", error)
        self._publish_status("command_rejected" if error else "command_ack", error or cmd.command)

    def _apply(self, cmd: Command) -> str:
        if self._token is None or cmd.session_token != self._token:
            return "invalid session token"
        if cmd.command == "stop":
            self._robot.stop()
            return ""
        if cmd.command not in MOVES:
            return f"unknown command {cmd.command!r}"
        if not 0.0 <= cmd.speed <= 1.0:
            return f"invalid speed {cmd.speed}"
        # a move delayed by an outage (TCP retransmits) should not run
        if time.time_ns() - cmd.ts_ns > config.MAX_COMMAND_AGE_S * 1e9:
            return "stale command"
        getattr(self._robot, cmd.command)(cmd.speed)
        return ""

    def _on_status(self, msg: Message) -> None:
        log.info("recv %s %s", msg.topic, to_json(StatusEvent.FromString(msg.payload)))

    def _on_user_liveliness(self, alive: bool) -> None:
        # The cloud owns the session's lifetime
        if not alive:
            log.warning("lost the user, stopping robot")
            with self._lock:
                self._robot.stop()

    def _publish_status(self, event_type: str, detail: str) -> None:
        event = StatusEvent(source="robot", type=event_type, detail=detail, ts_ns=time.time_ns())
        self._ps.publish(topics.status(self._robot_id), event.SerializeToString(), Delivery.RELAX)
