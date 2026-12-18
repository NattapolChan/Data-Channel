import argparse
import logging
import signal
import sys
import threading
import time
from dataclasses import dataclass

import grpc

from pkg import auth, config
from pkg.codec import MOVES
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from pkg.pubsub.zenoh_impl import ZenohPubSub
from user.session import UserSession

log = logging.getLogger("user")

IDLE_HELP = "commands: list, connect <robot_id>, quit"
SESSION_HELP = "commands: forward|backward|left|right [speed 0-1], stop, send <text>, peers, list, disconnect, quit"


@dataclass
class Connection:
    robot_id: str
    resp: pb.ConnectToRobotResponse
    ps: ZenohPubSub
    session: UserSession


class Cli:
    def __init__(self, stub: ControlServiceStub, user_id: str) -> None:
        self._stub = stub
        self._auth = auth.bearer(user_id)
        self._conn: Connection | None = None
        self._lock = threading.Lock()  # the input loop and the session-end watcher both change _conn

    def handle(self, line: str) -> bool:
        verb, _, rest = line.strip().partition(" ")
        if verb == "quit":
            return False
        with self._lock:
            try:
                if verb == "list":
                    self._list()
                elif self._conn:
                    self._session_command(verb, rest)
                elif verb == "connect" and rest:
                    self._connect(rest)
                elif verb:
                    print(IDLE_HELP)
            except grpc.RpcError as e:
                print(f"error: {e.code().name}: {e.details()}")
        return True

    def close(self) -> None:
        with self._lock:
            if self._conn:
                self._leave()

    def _session_command(self, verb: str, rest: str) -> None:
        session = self._conn.session
        if verb == "peers":
            print(self._conn.ps.peers())
        elif verb == "disconnect":
            self._leave()
            print(IDLE_HELP)
        elif verb in MOVES:
            try:
                session.send_command(verb, float(rest) if rest else config.DEFAULT_SPEED)
            except ValueError:
                print(SESSION_HELP)
        elif verb == "stop":
            session.send_command("stop")
        elif verb == "send" and rest:
            session.send_data(rest)
        elif verb:
            print(SESSION_HELP)

    def _list(self) -> None:
        resp = self._stub.ListRobots(pb.ListRobotsRequest(), timeout=config.RPC_TIMEOUT_S, metadata=self._auth)
        now = time.time_ns()
        for r in resp.robots:
            status = pb.RobotStatus.Name(r.status).removeprefix("ROBOT_STATUS_")
            print(f"{r.robot_id}\t{status}\tlast heartbeat {(now - r.last_heartbeat_ns) / 1e9:.1f}s ago")
        if not resp.robots:
            print("no robots registered")

    def _connect(self, robot_id: str) -> None:
        req = pb.ConnectToRobotRequest(robot_id=robot_id)
        resp = self._stub.ConnectToRobot(req, timeout=config.CONNECT_TIMEOUT_S, metadata=self._auth)
        ps = ZenohPubSub()
        try:
            ps.start("tcp/127.0.0.1:0", [resp.player_endpoint, resp.robot_endpoint])
            session = UserSession(ps, robot_id, resp.session_token)
            session.start()
            if not session.wait_ready(config.MESH_CONNECT_TIMEOUT_S):
                raise ConnectionError("robot or player not reachable")
        except Exception as e:
            ps.close()
            self._disconnect(robot_id, resp)
            print(f"error: {e}")
            return
        self._conn = Connection(robot_id, resp, ps, session)
        threading.Thread(target=self._watch_end, args=(self._conn,), daemon=True).start()
        print(f"connected to {robot_id} (session {resp.session_id})")
        print(SESSION_HELP)

    def _watch_end(self, conn: Connection) -> None:
        # close the node as soon as the cloud ends the session: an open node keeps redialing
        # the robot's old port, which a later session could reuse
        conn.session.ended.wait()
        with self._lock:
            if self._conn is conn:
                print("session ended by the cloud")
                self._conn = None
                conn.ps.close()
                print(IDLE_HELP)

    def _leave(self) -> None:
        conn, self._conn = self._conn, None
        conn.session.ended.set()  # our own leave: releases _watch_end, and the Player dropping is expected
        conn.session.send_command("stop")  # stop now: the RPC below can take RPC_TIMEOUT_S if the cloud hangs
        # tell the cloud before closing the node: closing first makes the Player exit and end the session itself
        self._disconnect(conn.robot_id, conn.resp)
        conn.ps.close()

    def _disconnect(self, robot_id: str, resp: pb.ConnectToRobotResponse) -> None:
        req = pb.DisconnectRequest(robot_id=robot_id, session_id=resp.session_id, session_token=resp.session_token)
        try:
            self._stub.DisconnectFromRobot(req, timeout=config.RPC_TIMEOUT_S, metadata=self._auth)
        except grpc.RpcError as e:
            log.warning("disconnect: %s", e.code().name)  # the session may have ended already


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="User operator CLI")
    p.add_argument("--cloud", default=config.CLOUD_ADDR)
    p.add_argument("--user-id", default="user")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s user[{args.user_id}] %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    sys.stdout.reconfigure(line_buffering=True)  # stdout may be a pipe: flush every line

    with grpc.insecure_channel(args.cloud) as channel:
        cli = Cli(ControlServiceStub(channel), args.user_id)
        print(IDLE_HELP)
        try:
            for line in sys.stdin:
                if not cli.handle(line):
                    break
        except KeyboardInterrupt:
            pass
        finally:
            cli.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
