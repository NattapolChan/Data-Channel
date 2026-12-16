import argparse
import logging
import signal
import sys

from pkg import config
from pkg.codec import MOVES
from pkg.pubsub.zenoh_impl import ZenohPubSub
from user.session import UserSession

log = logging.getLogger("user")

HELP = "commands: forward|backward|left|right [speed], stop, send <text>, peers, quit"

def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="User operator CLI")
    p.add_argument("--robot-id", required=True)
    p.add_argument("--player-ep", required=True)
    p.add_argument("--robot-ep", required=True)
    p.add_argument("--session-token", required=True)
    return p.parse_args(argv)


def run_repl(session: UserSession, ps: ZenohPubSub) -> None:
    print(HELP, flush=True)
    for line in sys.stdin:
        verb, _, rest = line.strip().partition(" ")
        if verb in MOVES:
            try:
                session.send_command(verb, float(rest) if rest else 0.0)
            except ValueError:
                print(HELP, flush=True)
        elif verb == "stop":
            session.send_command("stop")
        elif verb == "send" and rest:
            session.send_data(rest)
        elif verb == "peers":
            print(ps.peers(), flush=True)
        elif verb == "quit":
            return
        elif verb:
            print(HELP, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"%(asctime)s user[{args.robot_id}] %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    ps = ZenohPubSub()
    try:
        ps.start("tcp/127.0.0.1:0", [args.player_ep, args.robot_ep])
    except Exception:
        log.exception("failed to start pub/sub node")
        return 1

    try:
        session = UserSession(ps, args.robot_id, args.session_token)
        session.start()
        if not session.wait_ready(config.MESH_CONNECT_TIMEOUT_S):
            log.error("robot or player not reachable")
            return 1
        run_repl(session, ps)
    except KeyboardInterrupt:
        pass
    finally:
        ps.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
