"""
Test Control-plane + N x Data-Plane sessions.
    make cloud && python -m bench.scale [--sessions 10,50,100] [--hold 10]
    python -m bench.scale --cloud cloud:50051 --advertise-host <host> # for cloud in another host
"""
import argparse
import logging
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import grpc

from pkg import auth, config, plugin, topics
from pkg.codec import SensorData
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.agent import RobotAgent
from user.session import UserSession

ONLINE_TIMEOUT_S = 60
STOP_TIMEOUT_S = 15
ROBOTS_PER_PROCESS = 25


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else float("nan")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def usage(pid: int) -> tuple[float, float]:
    """(RSS in MiB, %CPU) of the cloud and its Players."""
    pids = [str(pid)] + subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    out = subprocess.run(["ps", "-o", "rss=,%cpu=", "-p", ",".join(pids)], capture_output=True, text=True).stdout
    rows = [line.split() for line in out.splitlines() if line.strip()]
    return sum(float(r[0]) for r in rows) / 1024, sum(float(r[1]) for r in rows)


def host_robots(ids: list[str], cloud: str, advertise_host: str) -> None:
    """Runs these robots in this process until stdin closes."""
    config.GRPC_CHANNEL_OPTIONS.append(("grpc.use_local_subchannel_pool", 1))  # one connection per robot, not shared
    robots, threads = [], []
    for robot_id in ids:
        robot = RobotAgent(plugin.load(config.ROBOT_IMPL)(), robot_id, cloud, "tcp/0.0.0.0:0", advertise_host)
        robots.append(robot)
        threads.append(threading.Thread(target=robot.run, daemon=True))
        threads[-1].start()
        threading.Thread(target=robot.publish_sensors, args=(config.SENSOR_PERIOD_S,), daemon=True).start()
        time.sleep(config.SENSOR_PERIOD_S / len(ids))  # spread the sensor ticks, as independent robots would
    sys.stdin.read()
    for robot in robots:
        robot.shutdown()
    for t in threads:
        t.join(STOP_TIMEOUT_S)


class User:
    def __init__(self, stub: ControlServiceStub, robot_id: str) -> None:
        self.stub, self.robot_id = stub, robot_id
        self.ps: ZenohPubSub | None = None
        self.resp = None
        self.sensor_ms: list[float] = []

    def connect(self) -> float:
        t0 = time.monotonic()
        self.resp = self.stub.ConnectToRobot(pb.ConnectToRobotRequest(robot_id=self.robot_id),
                                             timeout=config.CONNECT_TIMEOUT_S, metadata=auth.bearer("bench"))
        self.ps = ZenohPubSub()
        self.ps.start("tcp/127.0.0.1:0", [self.resp.player_endpoint, self.resp.robot_endpoint])
        self.ps.subscribe(topics.sensor(self.robot_id), self._on_sensor)
        session = UserSession(self.ps, self.robot_id, self.resp.session_token)
        session.start()
        if not session.wait_ready(config.MESH_CONNECT_TIMEOUT_S):
            raise ConnectionError("mesh not ready")
        return time.monotonic() - t0

    def _on_sensor(self, msg) -> None:
        self.sensor_ms.append((time.time_ns() - SensorData.FromString(msg.payload).ts_ns) / 1e6)

    def close(self) -> None:
        if self.resp:
            req = pb.DisconnectRequest(robot_id=self.robot_id, session_id=self.resp.session_id,
                                       session_token=self.resp.session_token)
            try:
                self.stub.DisconnectFromRobot(req, timeout=config.RPC_TIMEOUT_S, metadata=auth.bearer("bench"))
            except grpc.RpcError:
                pass
        if self.ps:
            self.ps.close()


def statuses(stub: ControlServiceStub, prefix: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in stub.ListRobots(pb.ListRobotsRequest(), timeout=config.RPC_TIMEOUT_S, metadata=auth.bearer("bench")).robots:
        if r.robot_id.startswith(prefix):
            name = pb.RobotStatus.Name(r.status).removeprefix("ROBOT_STATUS_")
            counts[name] = counts.get(name, 0) + 1
    return counts


def run_step(stub, cloud_pid, args, n: int) -> None:
    prefix = f"scale-{uuid.uuid4().hex[:6]}-"  # several load machines can share one cloud
    ids = [f"{prefix}{i}" for i in range(n)]
    hosts = [subprocess.Popen([sys.executable, "-m", "bench.scale", "--host-robots",
                               ",".join(ids[i:i + ROBOTS_PER_PROCESS]), "--cloud", args.cloud,
                               "--advertise-host", args.advertise_host],
                              stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
             for i in range(0, n, ROBOTS_PER_PROCESS)]
    users = [User(stub, robot_id) for robot_id in ids]
    try:
        deadline = time.monotonic() + ONLINE_TIMEOUT_S
        while statuses(stub, prefix).get("ONLINE", 0) < n:
            if time.monotonic() > deadline:
                raise RuntimeError(f"robots not online: {statuses(stub, prefix)}")
            time.sleep(0.2)

        lat, errors = [], {}

        def connect(u: User) -> None:
            try:
                lat.append(u.connect())
            except Exception as e:
                key = e.code().name if isinstance(e, grpc.RpcError) else type(e).__name__
                errors[key] = errors.get(key, 0) + 1

        with ThreadPoolExecutor(max_workers=args.at_once or n) as pool:
            list(pool.map(connect, users))

        for u in users:
            u.sensor_ms.clear()
        t0, peak = time.monotonic(), (0.0, 0.0)
        while time.monotonic() - t0 < args.hold:
            time.sleep(1)
            if cloud_pid:
                peak = tuple(map(max, peak, usage(cloud_pid)))
        got = [ms for u in users for ms in u.sensor_ms]
        expected = len(lat) * (time.monotonic() - t0) / config.SENSOR_PERIOD_S
        held = statuses(stub, prefix).get("IN_SESSION", 0)
        print(f"{n:5d} | {len(lat):4d} | {pct(lat, .5):5.2f} {max(lat, default=float('nan')):5.2f} | {held:4d} | "
              f"{100 * len(got) / expected if expected else 0:4.0f}% {pct(got, .5):6.1f} {pct(got, .99):6.1f} | "
              f"{peak[0]:6.0f} {peak[1]:5.0f} | {errors or ''}", flush=True)
    finally:
        with ThreadPoolExecutor(max_workers=n) as pool:
            list(pool.map(User.close, users))
        for h in hosts:
            h.stdin.close()
        for h in hosts:
            h.wait(STOP_TIMEOUT_S * 2)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sessions", default="10,50,100")
    p.add_argument("--at-once", type=int, help="connects in flight at the same time; default: all of them")
    p.add_argument("--hold", type=float, default=10, help="seconds every session stays up after connecting")
    p.add_argument("--cloud", help="address of a running cloud; default: start bin/cloud locally")
    p.add_argument("--advertise-host", default="127.0.0.1")
    p.add_argument("--host-robots", help=argparse.SUPPRESS)  # a load generator process
    args = p.parse_args()
    if args.host_robots:
        host_robots(args.host_robots.split(","), args.cloud, args.advertise_host)
        return

    logging.basicConfig(level=logging.ERROR)  # the users' "session ended" warnings are expected here
    cloud = None
    if not args.cloud:
        args.cloud = f"127.0.0.1:{free_port()}"
        cloud = subprocess.Popen(["bin/cloud", "--listen", args.cloud, "--python", sys.executable],
                                 stderr=subprocess.DEVNULL)
    print("      | connected, seconds |      | sensor messages     | cloud + Players |\n"
          "    N |   ok   p50   max  | held | recv  p50 ms p99 ms | RSS MiB  CPU%  | errors")
    try:
        with grpc.insecure_channel(args.cloud) as channel:
            grpc.channel_ready_future(channel).result(timeout=10)
            stub = ControlServiceStub(channel)
            for n in map(int, args.sessions.split(",")):
                run_step(stub, cloud.pid if cloud else 0, args, n)
                time.sleep(2)
    finally:
        if cloud:
            cloud.terminate()
            cloud.wait()


if __name__ == "__main__":
    main()
