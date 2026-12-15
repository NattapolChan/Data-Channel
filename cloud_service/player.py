import argparse
import logging
import signal
import sys
import threading
import time

from pkg import config, topics
from pkg.codec import ProcessedData, SensorData, StatusEvent, to_json
from pkg.pubsub import Delivery, Message, PubSub

log = logging.getLogger("player")


def classify(state: float, warn_threshold: float) -> str:
    return "warning" if state > warn_threshold else "normal"


class Player:
    def __init__(self, ps: PubSub, robot_id: str, warn_threshold: float) -> None:
        self._ps = ps
        self._robot_id = robot_id
        self._warn_threshold = warn_threshold
        self.user_seen = False
        self.done = threading.Event()
        self.exit_reason = ""

    def start(self) -> None:
        rid = self._robot_id
        self._ps.subscribe(topics.sensor(rid), self._on_sensor)
        self._ps.subscribe(topics.status(rid), self._on_status)
        self._ps.watch_liveliness(topics.alive(rid, "user"), self._on_user_liveliness)
        self._ps.declare_liveliness(topics.alive(rid, "player"))

    def stop(self, reason: str) -> None:
        if not self.done.is_set():
            self.exit_reason = reason
            self.done.set()

    def _on_sensor(self, msg: Message) -> None:
        sensor = SensorData.FromString(msg.payload)
        log.info("recv %s %s", msg.topic, to_json(sensor))
        processed = ProcessedData(state=sensor.state, status=classify(sensor.state, self._warn_threshold),
                                  ts_ns=sensor.ts_ns)
        self._ps.publish(topics.processed(self._robot_id), processed.SerializeToString(), Delivery.RELAX)

    def _on_status(self, msg: Message) -> None:
        log.info("recv %s %s", msg.topic, to_json(StatusEvent.FromString(msg.payload)))

    def _on_user_liveliness(self, alive: bool) -> None:
        if alive:
            self.user_seen = True
            log.info("user joined, peers=%s", self._ps.peers())
            ready = StatusEvent(source="player", type="ready", ts_ns=time.time_ns())
            self._ps.publish(topics.status(self._robot_id), ready.SerializeToString(), Delivery.RELIABLE)
        elif self.user_seen:
            self.stop("user left")


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Cloud-side Player for one robot session")
    p.add_argument("--robot-id", required=True)
    p.add_argument("--listen-host", default="0.0.0.0")
    p.add_argument("--listen-port", type=int, default=0)
    p.add_argument("--advertise-host", required=True)
    p.add_argument("--warn-threshold", type=float, default=config.WARN_THRESHOLD)
    p.add_argument("--user-join-timeout", type=float, default=config.USER_JOIN_TIMEOUT_S)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    # stdout is used for comm with PlayerManager
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s player[{args.robot_id}] %(message)s")

    from pkg.pubsub.zenoh_impl import ZenohPubSub
    ps = ZenohPubSub()
    try:
        port = ps.start(f"tcp/{args.listen_host}:{args.listen_port}", [])
    except Exception:
        log.exception("failed to start pub/sub node")
        return 1

    player = Player(ps, args.robot_id, args.warn_threshold)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, _: player.stop(signal.Signals(signum).name))

    try:
        player.start()
        print(f"READY tcp/{args.advertise_host}:{port}", flush=True)
        if not player.done.wait(args.user_join_timeout) and not player.user_seen:
            player.stop("no user joined")
        player.done.wait()
        log.info("exiting: %s", player.exit_reason)
    finally:
        ps.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
