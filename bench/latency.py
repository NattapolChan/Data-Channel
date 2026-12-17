import argparse
import subprocess
import sys
import threading
import time

from pkg import topics
from pkg.codec import Command, ProcessedData, SensorData, StatusEvent
from pkg.pubsub import Delivery
from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession
from tests.fake_cloud import FakeCloud

RID = "bench"
TOKEN = "bench-token"
DRAIN_S = 1.0
READY_TIMEOUT_S = 10


def percentiles(ms: list[float]) -> str:
    if not ms:
        return "no samples"
    ms = sorted(ms)
    p = lambda q: ms[min(len(ms) - 1, int(q * len(ms)))]
    return f"p50 {p(0.50):7.2f}  p95 {p(0.95):7.2f}  p99 {p(0.99):7.2f}  max {ms[-1]:7.2f} ms"


class Bench:
    def __init__(self) -> None:
        self.cloud = FakeCloud()
        self.player = subprocess.Popen(
            [sys.executable, "-m", "cloud_service.player", "--robot-id", RID, "--session-id", "s", "--cloud",
             self.cloud.addr, "--listen-host", "127.0.0.1", "--advertise-host", "127.0.0.1"],
            stderr=subprocess.DEVNULL)
        player_ep = self.cloud.registered.get(timeout=READY_TIMEOUT_S).player_endpoint

        self.robot_ps = ZenohPubSub()
        robot_port = self.robot_ps.start("tcp/127.0.0.1:0", [player_ep])
        self.robot = RobotSession(self.robot_ps, SimulatedRobot(), RID, "s", TOKEN)
        self.robot.start()

        self.user_ps = ZenohPubSub()
        self.user_ps.start("tcp/127.0.0.1:0", [player_ep, f"tcp/127.0.0.1:{robot_port}"])
        self.latency: dict[str, list[float]] = {"sensor": [], "processed": []}
        self.acked = threading.Event()
        self.user_ps.subscribe(topics.sensor(RID), self._recorder("sensor", SensorData))
        self.user_ps.subscribe(topics.processed(RID), self._recorder("processed", ProcessedData))
        self.user_ps.subscribe(topics.status(RID), self._on_status)
        peers = {role: threading.Event() for role in ("robot", "player")}
        for role, ev in peers.items():
            self.user_ps.watch_liveliness(topics.alive(RID, role), lambda alive, ev=ev: alive and ev.set())
        self.user_ps.declare_liveliness(topics.alive(RID, "user"))
        if not all(ev.wait(READY_TIMEOUT_S) for ev in peers.values()):
            raise RuntimeError("triangle not ready")
        time.sleep(0.5)

    def _recorder(self, name: str, msg_type):
        def record(msg) -> None:
            self.latency[name].append((time.time_ns() - msg_type.FromString(msg.payload).ts_ns) / 1e6)
        return record

    def _on_status(self, msg) -> None:
        if StatusEvent.FromString(msg.payload).type == "command_ack":
            self.acked.set()

    def stream(self, rate: float, duration: float) -> None:
        for samples in self.latency.values():
            samples.clear()
        sent, period, start = 0, 1 / rate, time.monotonic()
        while (elapsed := time.monotonic() - start) < duration:
            self.robot.publish_sensor()
            sent += 1
            time.sleep(max(0.0, start + sent * period - time.monotonic()))
        time.sleep(DRAIN_S)
        print(f"\n{rate:g} Hz for {duration:g}s ({sent} sent)")
        for name, ms in self.latency.items():
            loss = 100 * (1 - len(ms) / sent)
            print(f"  {name:<10} recv {len(ms):6d}  loss {loss:5.1f}%  {percentiles(ms)}")

    def command_rtt(self, count: int) -> None:
        rtts = []
        lost = 0
        for _ in range(count):
            self.acked.clear()
            t0 = time.perf_counter_ns()
            cmd = Command(command="forward", speed=0.1, session_token=TOKEN, ts_ns=time.time_ns())
            self.user_ps.publish(topics.command(RID), cmd.SerializeToString(), Delivery.RELIABLE)
            if self.acked.wait(1.0):
                rtts.append((time.perf_counter_ns() - t0) / 1e6)
            else:
                lost += 1
        print(f"\ncommand -> ack round trip ({count} sequential, {lost} unanswered)\n  {percentiles(rtts)}")

    def close(self) -> None:
        self.user_ps.close()
        self.robot.end()
        self.player.terminate()
        self.player.wait()
        self.cloud.close()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rates", default="10,100,1000")
    p.add_argument("--duration", type=float, default=5)
    p.add_argument("--rtt-count", type=int, default=200)
    args = p.parse_args()

    bench = Bench()
    try:
        for rate in map(float, args.rates.split(",")):
            bench.stream(rate, args.duration)
        bench.command_rtt(args.rtt_count)
    finally:
        bench.close()


if __name__ == "__main__":
    main()
