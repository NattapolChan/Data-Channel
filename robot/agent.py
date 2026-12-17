import argparse
import logging
import queue
import signal
import sys
import threading
import time
import uuid

import grpc

from pkg import config
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession

log = logging.getLogger("robot")

CHANNEL_OPTIONS = [
    ("grpc.keepalive_time_ms", config.GRPC_KEEPALIVE_TIME_MS),
    ("grpc.keepalive_timeout_ms", config.GRPC_KEEPALIVE_TIMEOUT_MS),
    ("grpc.keepalive_permit_without_calls", 1),
    ("grpc.http2.max_pings_without_data", 0),
]


class Rejected(Exception):
    pass


class RobotAgent:
    def __init__(self, robot, robot_id: str, cloud_addr: str, listen: str, advertise_host: str) -> None:
        self._robot = robot
        self._robot_id = robot_id
        self._instance_id = uuid.uuid4().hex  # reused on reconnect, so the cloud resumes this robot's session
        self._cloud_addr = cloud_addr
        self._listen = listen
        self._advertise_host = advertise_host
        self._stopping = threading.Event()
        self._outbox: queue.Queue = queue.Queue()
        self._ttl_s = 0.0
        self._lock = threading.Lock()
        self._mesh: tuple[str, ZenohPubSub, RobotSession] | None = None
        self._watchdog: threading.Timer | None = None

    def run(self) -> None:
        try:
            while not self._stopping.is_set():
                try:
                    self._run_stream()
                except grpc.RpcError as e:
                    log.warning("control stream lost: %s", e.code().name)
                if not self._stopping.is_set():
                    self._arm_watchdog()
                    self._stopping.wait(config.RECONNECT_BACKOFF_S)
        finally:
            self._cancel_watchdog()
            self._end_mesh("robot shutting down")

    def shutdown(self) -> None:
        self._stopping.set()
        self._outbox.put(None)  # half-closes the stream: the cloud sees a clean EOF and marks us OFFLINE at once

    def publish_sensors(self, period_s: float) -> None:
        while not self._stopping.wait(period_s):
            # held only for a DROP publish, which never blocks; keeps end() from closing the node mid-publish
            with self._lock:
                if self._mesh:
                    self._mesh[2].publish_sensor()

    def _run_stream(self) -> None:
        outbox: queue.Queue = queue.Queue()
        outbox.put(pb.RobotEvent(register=pb.RegisterRobotRequest(robot_id=self._robot_id, instance_id=self._instance_id)))
        self._outbox = outbox
        if self._stopping.is_set():
            return
        done = threading.Event()
        with grpc.insecure_channel(self._cloud_addr, options=CHANNEL_OPTIONS) as channel:
            try:
                for d in ControlServiceStub(channel).RobotStream(iter(outbox.get, None)):
                    kind = d.WhichOneof("directive")
                    if kind == "register_ack":
                        self._on_registered(d.register_ack, outbox, done)
                    elif kind == "start_mesh":
                        outbox.put(pb.RobotEvent(mesh_ready=self._start_mesh(d.start_mesh)))
                    elif kind == "stop_mesh":
                        self._end_mesh(d.stop_mesh.reason, d.stop_mesh.session_id)
            finally:
                done.set()

    def _on_registered(self, ack: pb.RegisterRobotAck, outbox: queue.Queue, done: threading.Event) -> None:
        if not ack.accepted:
            raise Rejected(ack.error_message)
        self._cancel_watchdog()
        with self._lock:
            stale = self._mesh is not None and self._mesh[0] != ack.session_id
        if stale:  # Message from another session that already stopped
            self._end_mesh("cloud no longer holds this session")
        self._ttl_s = ack.heartbeat_ttl_ms / 1000
        interval_s = ack.heartbeat_interval_ms / 1000
        threading.Thread(target=self._heartbeat, args=(outbox, done, interval_s), daemon=True).start()
        log.info("registered with cloud (instance %s), heartbeat %.1fs, ttl %.1fs",
                 self._instance_id, interval_s, self._ttl_s)

    @staticmethod
    def _heartbeat(outbox: queue.Queue, done: threading.Event, interval_s: float) -> None:
        while not done.wait(interval_s):
            outbox.put(pb.RobotEvent(heartbeat=pb.Heartbeat(timestamp_ns=time.time_ns())))

    def _start_mesh(self, d: pb.StartMeshDirective) -> pb.MeshReadyAck:
        self._end_mesh("replaced by a new session")
        ps = ZenohPubSub()
        try:
            port = ps.start(self._listen, [d.player_endpoint])
        except Exception as e:
            log.exception("failed to join mesh for session %s", d.session_id)
            return pb.MeshReadyAck(session_id=d.session_id, success=False, error_message=str(e))
        session = RobotSession(ps, self._robot, self._robot_id, d.session_token)
        session.start()
        with self._lock:
            self._mesh = (d.session_id, ps, session)
        endpoint = f"tcp/{self._advertise_host}:{port}"
        log.info("joined mesh for session %s at %s", d.session_id, endpoint)
        return pb.MeshReadyAck(session_id=d.session_id, success=True, robot_endpoint=endpoint)

    def _end_mesh(self, reason: str, session_id: str = "") -> None:
        with self._lock:
            mesh = self._mesh
            if mesh is None or (session_id and mesh[0] != session_id):
                return
            self._mesh = None
        sid, ps, session = mesh
        session.end()
        ps.close()
        log.info("left mesh for session %s: %s", sid, reason)

    def _arm_watchdog(self) -> None:
        with self._lock:
            if self._watchdog or self._mesh is None:
                return
            self._watchdog = threading.Timer(self._ttl_s, self._end_mesh, args=("cloud unreachable",))
            self._watchdog.daemon = True
            self._watchdog.start()

    def _cancel_watchdog(self) -> None:
        with self._lock:
            watchdog, self._watchdog = self._watchdog, None
        if watchdog:
            watchdog.cancel()


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Robot edge agent")
    p.add_argument("--robot-id", required=True)
    p.add_argument("--cloud", default=config.CLOUD_ADDR)
    p.add_argument("--listen-host", default="0.0.0.0")
    p.add_argument("--listen-port", type=int, default=0)
    p.add_argument("--advertise-host", required=True)
    p.add_argument("--sensor-period", type=float, default=config.SENSOR_PERIOD_S)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s robot[{args.robot_id}] %(message)s")

    agent = RobotAgent(SimulatedRobot(), args.robot_id, args.cloud,
                       f"tcp/{args.listen_host}:{args.listen_port}", args.advertise_host)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: agent.shutdown())
    threading.Thread(target=agent.publish_sensors, args=(args.sensor_period,), daemon=True).start()
    try:
        agent.run()
    except Rejected as e:
        log.error("registration rejected: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
