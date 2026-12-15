import argparse
import logging
import signal
import sys
import threading

from pkg import config
from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession

log = logging.getLogger("robot")


def parse_args(argv: list[str]) -> argparse.Namespace:
    # when gRPC control plane exists, player endpoint and token read from flags
    p = argparse.ArgumentParser(description="Robot edge agent")
    p.add_argument("--robot-id", required=True)
    p.add_argument("--player-ep", required=True)
    p.add_argument("--session-token", required=True)
    p.add_argument("--listen-host", default="0.0.0.0")
    p.add_argument("--listen-port", type=int, default=0)
    p.add_argument("--advertise-host", required=True)
    p.add_argument("--sensor-period", type=float, default=config.SENSOR_PERIOD_S)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s robot[{args.robot_id}] %(message)s")

    robot = SimulatedRobot()
    ps = ZenohPubSub()
    try:
        port = ps.start(f"tcp/{args.listen_host}:{args.listen_port}", [args.player_ep])
    except Exception:
        log.exception("failed to start pub/sub node")
        return 1

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    session = RobotSession(ps, robot, args.robot_id, args.session_token)
    try:
        session.start()
        print(f"MESH tcp/{args.advertise_host}:{port}", flush=True)
        while not stop.wait(args.sensor_period):
            session.publish_sensor()
    finally:
        session.end()
        ps.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
