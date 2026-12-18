import argparse
import logging
import os
import queue
import signal
import sys
import threading
import grpc

from pkg import config, plugin, topics
from pkg.codec import ProcessedData, SensorData, StatusEvent, log_received
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from pkg.pubsub import Delivery, Message, PubSub
from pkg.pubsub.zenoh_impl import ZenohPubSub
from pkg.status import publish_status

log = logging.getLogger("player")

SPAWN_TOKEN_ENV = "PLAYER_SPAWN_TOKEN"


class Player:
    def __init__(self, ps: PubSub, robot_id: str, analyze: plugin.Model,
                 robot_loss_grace_s: float = config.ROBOT_LOSS_GRACE_S) -> None:
        self._robot_loss_grace_s = robot_loss_grace_s
        self._ps = ps
        self._robot_id = robot_id
        self._analyze = analyze  # the model: sensor state -> status
        self.user_seen = False
        self._robot_lost: threading.Timer | None = None
        self.processed = 0
        self.done = threading.Event()
        self.exit_reason = ""

    def start(self) -> None:
        rid = self._robot_id
        self._ps.subscribe(topics.sensor(rid), self._on_sensor)
        self._ps.subscribe(topics.status(rid), self._on_status)
        self._ps.watch_liveliness(topics.alive(rid, "user"), self._on_user_liveliness)
        self._ps.watch_liveliness(topics.alive(rid, "robot"), self._on_robot_liveliness)
        self._ps.declare_liveliness(topics.alive(rid, "player"))

    def publish_status(self) -> None:
        publish_status(self._ps, self._robot_id, "player", "stats", f"processed={self.processed}")

    def stop(self, reason: str) -> None:
        if not self.done.is_set():
            self.exit_reason = reason
            self.done.set()

    def _on_sensor(self, msg: Message) -> None:
        sensor = SensorData.FromString(msg.payload)
        log_received(log, msg.topic, sensor)
        processed = ProcessedData(state=sensor.state, status=self._analyze(sensor.state),
                                  ts_ns=sensor.ts_ns)
        self._ps.publish(topics.processed(self._robot_id), processed.SerializeToString(), Delivery.RELAX)
        self.processed += 1

    def _on_status(self, msg: Message) -> None:
        log_received(log, msg.topic, StatusEvent.FromString(msg.payload))

    def _on_user_liveliness(self, alive: bool) -> None:
        if alive:
            self.user_seen = True
            log.info("user joined, peers=%s", self._ps.peers())
        elif self.user_seen:
            self.stop("user left")

    def _on_robot_liveliness(self, alive: bool) -> None:
        # zenoh redials a broken link: end the session only if the robot stays unreachable
        if self._robot_lost:
            self._robot_lost.cancel()
            self._robot_lost = None
        if not alive:
            log.warning("lost the robot, ending in %.0fs unless it returns", self._robot_loss_grace_s)
            self._robot_lost = threading.Timer(self._robot_loss_grace_s, self.stop, args=("lost the robot",))
            self._robot_lost.daemon = True
            self._robot_lost.start()


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Cloud-side Player for one robot session")
    p.add_argument("--robot-id", required=True)
    p.add_argument("--session-id", required=True)
    p.add_argument("--cloud", required=True, help="address for PlayerStream")
    p.add_argument("--listen-host", default="0.0.0.0")
    p.add_argument("--advertise-host", required=True)
    p.add_argument("--model", default=config.PLAYER_MODEL, help="analysis function, as module:name")
    p.add_argument("--user-join-timeout", type=float, default=config.USER_JOIN_TIMEOUT_S)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s player[{args.robot_id}] %(message)s")

    ps = ZenohPubSub()
    try:
        port = ps.start(f"tcp/{args.listen_host}:0", [])
    except Exception:
        log.exception("failed to start pub/sub node")
        return 1

    player = Player(ps, args.robot_id, plugin.load(args.model))
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, _: player.stop(signal.Signals(signum).name))

    outbox: queue.Queue = queue.Queue()
    outbox.put(pb.RegisterPlayerRequest(session_id=args.session_id, spawn_token=os.environ.get(SPAWN_TOKEN_ENV, ""),
                                        player_endpoint=f"tcp/{args.advertise_host}:{port}"))
    channel = grpc.insecure_channel(args.cloud, options=config.GRPC_CHANNEL_OPTIONS)
    try:
        player.start()
        try:
            grpc.channel_ready_future(channel).result(timeout=config.RPC_TIMEOUT_S)
            stream = ControlServiceStub(channel).PlayerStream(iter(outbox.get, None))
            next(stream)
        except grpc.FutureTimeoutError:
            log.error("cloud unreachable")
            return 1
        except grpc.RpcError as e:
            log.error("cloud rejected registration: %s", e.code().name)
            return 1
        threading.Thread(target=hold, args=(stream, player), daemon=True).start()
        threading.Thread(target=publish_status_every, args=(player, config.PLAYER_STATUS_PERIOD_S), daemon=True).start()
        if not player.done.wait(args.user_join_timeout) and not player.user_seen:
            player.stop("no user joined")
        player.done.wait()
        log.info("exiting: %s", player.exit_reason)
    finally:
        outbox.put(None)
        channel.close()
        ps.close()
    return 0


def publish_status_every(player: Player, period_s: float) -> None:
    while not player.done.wait(period_s):
        player.publish_status()


def hold(stream, player: Player) -> None:
    # forced to end when the cloud is gone
    try:
        for _ in stream:
            pass
    except grpc.RpcError:
        pass
    player.stop("lost the cloud")


if __name__ == "__main__":
    sys.exit(main())
