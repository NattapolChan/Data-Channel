"""
Test how many (player + robot)s Control-plane can support.
    make cloud && python -m bench.control_load [--robots 1000,5000,10000] [--hold 15]
"""
import argparse
import asyncio
import socket
import subprocess
import sys
import time

import grpc

from pkg import auth
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub

ROBOTS_PER_CHANNEL = 100

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def usage(pid: int) -> str:
    out = subprocess.run(["ps", "-o", "rss=,%cpu=", "-p", str(pid)],
                         capture_output=True, text=True).stdout.split()
    return f"{float(out[0]) / 1024:6.0f} MiB {float(out[1]):5.0f}%"


async def fake_robot(stub, rid: str, registered: list, late: list, stop: asyncio.Event) -> None:
    outbox: asyncio.Queue = asyncio.Queue()
    await outbox.put(pb.RobotEvent(register=pb.RegisterRobotRequest(robot_id=rid, instance_id=rid)))

    async def events():
        while (ev := await outbox.get()) is not None:
            yield ev

    call = stub.RobotStream(events(), metadata=auth.bearer(rid))
    ack = (await call.read()).register_ack
    registered.append(time.monotonic())
    interval = ack.heartbeat_interval_ms / 1000
    next_at = time.monotonic() + interval
    while not stop.is_set():
        await asyncio.sleep(max(0.0, next_at - time.monotonic()))
        late.append(time.monotonic() - next_at)
        await outbox.put(pb.RobotEvent(heartbeat=pb.Heartbeat(timestamp_ns=time.time_ns())))
        next_at += interval
    await outbox.put(None)
    call.cancel()


async def list_latency(stub, n: int) -> tuple[list[float], dict[str, int]]:
    lat, counts = [], {}
    for _ in range(10):
        t0 = time.perf_counter()
        resp = await stub.ListRobots(pb.ListRobotsRequest(), metadata=auth.bearer("bench"))
        lat.append((time.perf_counter() - t0) * 1000)
    for r in resp.robots:
        name = pb.RobotStatus.Name(r.status).removeprefix("ROBOT_STATUS_")
        counts[name] = counts.get(name, 0) + 1
    return sorted(lat), counts


async def step(addr: str, n: int, hold: float, step_no: int, cloud_pid: int, prefix: str) -> None:
    channels = [grpc.aio.insecure_channel(addr) for _ in range((n + ROBOTS_PER_CHANNEL - 1) // ROBOTS_PER_CHANNEL)]
    stubs = [ControlServiceStub(c) for c in channels]
    registered, late, stop = [], [], asyncio.Event()
    t0 = time.monotonic()
    tasks = [asyncio.create_task(fake_robot(stubs[i // ROBOTS_PER_CHANNEL], f"{prefix}{step_no}-{i}", registered, late, stop))
             for i in range(n)]
    while len(registered) < n and time.monotonic() - t0 < 120:
        await asyncio.sleep(0.1)
    reg_s = time.monotonic() - t0
    late.clear()
    await asyncio.sleep(hold)
    lat, counts = await list_latency(stubs[0], n)
    late_sorted = sorted(late)
    p99_late = late_sorted[int(.99 * len(late_sorted))] * 1000 if late_sorted else float("nan")
    print(f"{n:6d} | {len(registered):6d} in {reg_s:5.1f}s | ONLINE {counts.get('ONLINE', 0):6d} OFFLINE {counts.get('OFFLINE', 0):6d} "
          f"| List p50 {lat[len(lat) // 2]:7.1f} ms max {lat[-1]:7.1f} | client hb late p99 {p99_late:7.1f} ms "
          f"| cloud {usage(cloud_pid) if cloud_pid else '-'}", flush=True)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    for c in channels:
        await c.close()


async def main_async(args) -> None:
    for i, n in enumerate(map(int, args.robots.split(","))):
        await step(args.cloud, n, args.hold, i, args.pid, args.prefix)
        await asyncio.sleep(5)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--robots", default="1000,5000,10000")
    p.add_argument("--hold", type=float, default=15)
    p.add_argument("--cloud")
    p.add_argument("--prefix", default="c", help="robot id prefix, to run several clients at once")
    args = p.parse_args()
    cloud = None
    if not args.cloud:
        args.cloud = f"127.0.0.1:{free_port()}"
        cloud = subprocess.Popen(["bin/cloud", "--listen", args.cloud], stderr=subprocess.DEVNULL)
    args.pid = cloud.pid if cloud else 0
    try:
        with grpc.insecure_channel(args.cloud) as ch:
            grpc.channel_ready_future(ch).result(timeout=10)
        asyncio.run(main_async(args))
    finally:
        if cloud:
            cloud.terminate()
            cloud.wait()


if __name__ == "__main__":
    main()
