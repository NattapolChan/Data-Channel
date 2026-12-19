"""
Ping-pong latency of four echo servers.
    tcp          raw socket (the network and Python)
    zenoh        + Zenoh, with our session config
    ours-nolog   + pkg.pubsub and Protobuf
    ours         + the log line every node prints per message

    make bench
"""
import argparse
import logging
import os
import platform
import socket
import statistics
import subprocess
import sys
import threading
import time
from importlib.metadata import version

import zenoh

from pkg import topics
from pkg.codec import StatusEvent, log_received
from pkg.pubsub import Delivery
from pkg.pubsub.zenoh_impl import ZenohPubSub
from pkg.status import publish_status

HOST = "127.0.0.1"
RID = "bench"
PING, PONG = "bench/ping", "bench/pong"
REPLY_TIMEOUT_S = 30.0  # 1 MiB on a lossy link can take several seconds
WARMUP_ROUNDS, WARMUP_S = 50, 0.3
MIN_ROUNDS = 3  # for large messages on a slow link
MIN_SAMPLES_FOR_P99 = 100

log = logging.getLogger("bench")


class BenchPubSub(ZenohPubSub):
    @staticmethod
    def _config(listen_endpoint: str, connect_peers: list[str]) -> zenoh.Config:
        cfg = ZenohPubSub._config(listen_endpoint, connect_peers)
        cfg.insert_json5("transport/shared_memory/enabled", "false")
        return cfg


class Tcp:
    @staticmethod
    def serve() -> None:
        with socket.create_server((HOST, 0)) as server:
            announce(server.getsockname()[1])
            conn, _ = server.accept()
            with conn:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                while msg := Tcp._recv(conn):
                    Tcp._send(conn, msg)

    def __init__(self, port: int) -> None:
        self._conn = socket.create_connection((HOST, port), timeout=REPLY_TIMEOUT_S)
        self._conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def round_trip(self, size: int) -> None:
        self._send(self._conn, bytes(size))
        if len(self._recv(self._conn)) != size:
            raise RuntimeError("echo came back with another size")

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _send(conn: socket.socket, msg: bytes) -> None:
        conn.sendall(len(msg).to_bytes(4, "big") + msg)

    @staticmethod
    def _recv(conn: socket.socket) -> bytes:
        return Tcp._recv_exactly(conn, int.from_bytes(Tcp._recv_exactly(conn, 4), "big"))

    @staticmethod
    def _recv_exactly(conn: socket.socket, n: int) -> bytes:
        buf, got = bytearray(n), 0
        while got < n:
            read = conn.recv_into(memoryview(buf)[got:])
            if not read:
                return b""
            got += read
        return bytes(buf)


class Node:
    """Client side of both Zenoh layers: connect like a robot or user does, then wait for each reply."""

    def __init__(self, port: int) -> None:
        self._ps = BenchPubSub()
        self._reply = threading.Semaphore(0)
        self._ps.start(f"tcp/{HOST}:0", [f"tcp/{HOST}:{port}"])
        self._subscribe()
        ready = threading.Event()
        self._ps.watch_liveliness(topics.alive(RID, "robot"), lambda alive: alive and ready.set())
        if not ready.wait(REPLY_TIMEOUT_S):
            raise RuntimeError("echo server not ready")

    def round_trip(self, size: int) -> None:
        self._send(size)
        if not self._reply.acquire(timeout=REPLY_TIMEOUT_S):
            raise RuntimeError(f"no reply to a {size} B message")

    def close(self) -> None:
        self._ps.close()


class Zenoh(Node):
    @staticmethod
    def serve() -> None:
        def start(ps: ZenohPubSub) -> None:
            ps._session.declare_subscriber(PING, lambda s: Zenoh._put(ps, PONG, s.payload))
        serve_node(start)

    def _subscribe(self) -> None:
        self._ps._session.declare_subscriber(PONG, lambda _: self._reply.release())

    def _send(self, size: int) -> None:
        self._put(self._ps, PING, bytes(size))

    @staticmethod
    def _put(ps: ZenohPubSub, key: str, payload) -> None:
        ps._session.put(key, payload, congestion_control=zenoh.CongestionControl.BLOCK)


class Ours(Node):
    @staticmethod
    def serve() -> None:
        def start(ps: ZenohPubSub) -> None:
            def echo(msg) -> None:
                event = StatusEvent.FromString(msg.payload)
                log_received(log, msg.topic, event)
                publish_status(ps, RID, "robot", "pong", event.detail, Delivery.RELIABLE)
            ps.subscribe(topics.status(RID), echo)
        serve_node(start)

    def _subscribe(self) -> None:
        def on_reply(msg) -> None:
            log_received(log, msg.topic, StatusEvent.FromString(msg.payload))
            self._reply.release()
        self._ps.subscribe(topics.status(RID), on_reply)

    def _send(self, size: int) -> None:
        publish_status(self._ps, RID, "user", "ping", "x" * size, Delivery.RELIABLE)


LAYERS = {"tcp": Tcp, "zenoh": Zenoh, "ours-nolog": Ours, "ours": Ours}


def set_log_level(layer: str) -> None:
    log.setLevel(logging.WARNING if layer == "ours-nolog" else logging.INFO)


def announce(port: int) -> None:
    print(port, flush=True)


def serve_node(start) -> None:
    ps = BenchPubSub()
    port = ps.start(f"tcp/{HOST}:0", [])
    start(ps)
    ps.declare_liveliness(topics.alive(RID, "robot"))
    announce(port)
    sys.stdin.read()
    ps.close()


def repeat(layer, size: int, rounds: int, seconds: float, at_least: int = 1) -> list[float]:
    out, end = [], time.perf_counter() + seconds
    while len(out) < rounds and (time.perf_counter() < end or len(out) < at_least):
        t0 = time.perf_counter()
        layer.round_trip(size)
        out.append((time.perf_counter() - t0) / 2 * 1e6)
    return out


def run_once(name: str, sizes: list[int], rounds: int, seconds: float) -> dict[int, list[float]]:
    set_log_level(name)
    server = subprocess.Popen([sys.executable, "-m", "bench.latency", "--serve", name],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        layer = LAYERS[name](int(server.stdout.readline()))
        try:
            samples = {}
            for size in sizes:
                repeat(layer, size, WARMUP_ROUNDS, WARMUP_S)
                samples[size] = repeat(layer, size, rounds, seconds, MIN_ROUNDS)
            return samples
        finally:
            layer.close()
    finally:
        server.stdin.close()
        server.wait(REPLY_TIMEOUT_S)


def fmt_size(size: int) -> str:
    return f"{size} B" if size < 1024 else f"{size // 1024} KiB" if size < 1 << 20 else f"{size >> 20} MiB"


def cell(runs: list[list[float]]) -> str:
    medians = [statistics.median(run) for run in runs]
    pooled = sorted(us for run in runs for us in run)
    unit, scale, digits = ("us", 1, 0) if statistics.median(medians) < 1000 else ("ms", 1000, 1)
    p50, low, high, p99 = (f"{us / scale:.{digits}f}" for us in (
        statistics.median(medians), min(medians), max(medians), pooled[int(0.99 * len(pooled))]))
    if len(pooled) < MIN_SAMPLES_FOR_P99:
        return f"{p50} ({low}-{high}) {unit}"
    return f"{p50} ({low}-{high}) / {p99} {unit}"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sizes", default="64,1024,65536,1048576", help="payload sizes in bytes")
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--rounds", type=int, default=300, help="round trips per run and size, at most")
    p.add_argument("--seconds", type=float, default=1.5, help="time per run and size, at most")
    p.add_argument("--label", default="local")
    p.add_argument("--serve", choices=LAYERS, help=argparse.SUPPRESS)  # the echo server process
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, stream=open(os.devnull, "w"))  # log lines are formatted, as in production
    if args.serve:
        set_log_level(args.serve)
        LAYERS[args.serve].serve()
        return

    sizes = [int(s) for s in args.sizes.split(",")]
    runs = {name: [] for name in LAYERS}
    start = time.monotonic()
    for i in range(args.runs):
        for name in LAYERS:  # interleaved, so a slow moment on the machine hits every layer
            runs[name].append(run_once(name, sizes, args.rounds, args.seconds))
            print(f"run {i + 1}/{args.runs}: {name} done, {time.monotonic() - start:.0f} s so far",
                  file=sys.stderr, flush=True)

    print(f"\n{args.label}: {platform.system()} {platform.machine()}, Python {platform.python_version()}, "
          f"Zenoh {version('eclipse-zenoh')}, {args.runs} runs")
    print(f"round trip / 2: median of the runs' p50 (lowest-highest) / p99, if there are {MIN_SAMPLES_FOR_P99}+ samples\n")
    print("| payload | raw TCP | bare Zenoh | ours, log off | ours |\n|---|---|---|---|---|")
    for size in sizes:
        print(f"| {fmt_size(size)} | " + " | ".join(cell([run[size] for run in runs[name]]) for name in LAYERS) + " |")


if __name__ == "__main__":
    main()
