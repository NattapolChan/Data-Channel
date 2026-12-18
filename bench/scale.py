"""
Test Control-plane + N x Data-Plane sessions.
    make cloud && python -m bench.scale [--sessions 5,10,25,50] [--hold 10]
    python -m bench.scale --cloud cloud:50051 --advertise-host <host>
"""
import argparse
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import grpc

from pkg import auth, config, topics
from pkg.codec import SensorData
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from pkg.pubsub.zenoh_impl import ZenohPubSub
from user.session import UserSession

ONLINE_TIMEOUT_S = 60


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else float("nan")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# tuple [MiB, %CPU, and #processes]
def parse_usage(pid: int) -> tuple[float, float, int]:
    pids = [str(pid)] + subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    out = subprocess.run(["ps", "-o", "rss=,%cpu=", "-p", ",".join(pids)], capture_output=True, text=True).stdout
    rows = [line.split() for line in out.splitlines() if line.strip()]
    return sum(float(r[0]) for r in rows) / 1024, sum(float(r[1]) for r in rows), len(rows)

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
        if self.ps:
            self.ps.close()
        if self.resp:
            req = pb.DisconnectRequest(robot_id=self.robot_id, session_id=self.resp.session_id,
                                       session_token=self.resp.session_token)
            try:
                self.stub.DisconnectFromRobot(req, timeout=config.RPC_TIMEOUT_S, metadata=auth.bearer("bench"))
            except grpc.RpcError:
                pass


def statuses(stub: ControlServiceStub, prefix: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in stub.ListRobots(pb.ListRobotsRequest(), timeout=config.RPC_TIMEOUT_S, metadata=auth.bearer("bench")).robots:
        if r.robot_id.startswith(prefix):
            name = pb.RobotStatus.Name(r.status).removeprefix("ROBOT_STATUS_")
            counts[name] = counts.get(name, 0) + 1
    return counts


def run_step(stub, cloud_pid, args, n: int, step: int) -> None:
    prefix = f"scale{step}-"
    robots = [subprocess.Popen([sys.executable, "-m", "robot.agent", "--robot-id", f"{prefix}{i}", "--cloud", args.cloud,
                                "--advertise-host", args.advertise_host], stderr=subprocess.DEVNULL)
              for i in range(n)]
    users = [User(stub, f"{prefix}{i}") for i in range(n)]
    try:
        t0 = time.monotonic()
        while statuses(stub, prefix).get("ONLINE", 0) < n:
            if time.monotonic() - t0 > ONLINE_TIMEOUT_S:
                raise RuntimeError(f"robots not online: {statuses(stub, prefix)}")
            time.sleep(0.2)
        online_s = time.monotonic() - t0

        lat, errors = [], {}
        barrier = threading.Barrier(n)

        def connect(u: User) -> None:
            barrier.wait()  # every user connects at the same moment
            try:
                lat.append(u.connect())
            except Exception as e:
                key = e.code().name if isinstance(e, grpc.RpcError) else type(e).__name__
                errors[key] = errors.get(key, 0) + 1

        with ThreadPoolExecutor(max_workers=n) as pool:
            list(pool.map(connect, users))

        for u in users:
            u.sensor_ms.clear()
        usage = []
        for _ in range(int(args.hold)):
            time.sleep(1)
            if cloud_pid:
                usage.append(parse_usage(cloud_pid))
        held = statuses(stub, prefix).get("IN_SESSION", 0)
        expected = len(lat) * args.hold / config.SENSOR_PERIOD_S
        got = [ms for u in users for ms in u.sensor_ms]
        mem = f"{max(u[0] for u in usage):6.0f}" if usage else "     -"
        cpu = f"{max(u[1] for u in usage):5.0f}" if usage else "    -"
        print(f"{n:5d} | {online_s:6.1f} | {len(lat):3d}/{n:<3d} {str(errors or ''):24s} | "
              f"{pct(lat, .5):5.2f} {pct(lat, .99):5.2f} {max(lat, default=float('nan')):5.2f} | "
              f"{held:4d} | {100 * len(got) / expected if expected else 0:5.1f}% {pct(got, .99):6.1f} | {mem} {cpu}",
              flush=True)
    finally:
        with ThreadPoolExecutor(max_workers=max(1, n)) as pool:
            list(pool.map(User.close, users))
        for r in robots:
            r.terminate()
        for r in robots:
            r.wait()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sessions", default="5,10,25,50")
    p.add_argument("--hold", type=float, default=10, help="seconds every session stays up after connecting")
    p.add_argument("--cloud", help="address of a running cloud; default: start bin/cloud locally")
    p.add_argument("--advertise-host", default="127.0.0.1")
    args = p.parse_args()

    cloud = None
    if not args.cloud:
        args.cloud = f"127.0.0.1:{free_port()}"
        cloud = subprocess.Popen(["bin/cloud", "--listen", args.cloud, "--python", sys.executable],
                                 stderr=open("/dev/null", "w"))
    print("    N | online | connected  errors                   | connect s p50  p99   max | held | sensor rcv p99ms | cloud MiB CPU%")
    try:
        with grpc.insecure_channel(args.cloud) as channel:
            grpc.channel_ready_future(channel).result(timeout=10)
            stub = ControlServiceStub(channel)
            for step, n in enumerate(map(int, args.sessions.split(","))):
                run_step(stub, cloud.pid if cloud else 0, args, n, step)
                time.sleep(2)
    finally:
        if cloud:
            cloud.terminate()
            cloud.wait()


if __name__ == "__main__":
    main()
