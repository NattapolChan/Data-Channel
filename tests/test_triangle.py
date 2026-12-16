"""All three entities over real Zenoh: Player subprocess, Robot and User in-process."""
import threading

import pytest

from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession
from tests.helpers import TIMEOUT_S, spawn_player, stop_process, wait_until
from user.session import UserSession

RID = "tri-1"
TOKEN = "t0k"


@pytest.fixture
def triangle(tmp_path):
    log_path = tmp_path / "player.log"
    proc, player_ep = spawn_player(RID, log_path)
    robot_ps, user_ps = ZenohPubSub(), ZenohPubSub()
    received = []
    lock = threading.Lock()

    def on_receive(topic, msg):
        with lock:
            received.append((topic.rsplit("/", 1)[1], msg))

    try:
        robot = SimulatedRobot()
        robot_port = robot_ps.start("tcp/127.0.0.1:0", [player_ep])
        robot_session = RobotSession(robot_ps, robot, RID, TOKEN)
        robot_session.start()

        user_ps.start("tcp/127.0.0.1:0", [player_ep, f"tcp/127.0.0.1:{robot_port}"])
        user = UserSession(user_ps, RID, TOKEN, on_receive=on_receive)
        user.start()
        yield proc, log_path, robot, robot_session, robot_ps, user, user_ps, received
    finally:
        robot_ps.close()
        user_ps.close()
        stop_process(proc)


def kinds(received):
    return {kind for kind, _ in list(received)}


def test_triangle(triangle):
    proc, log_path, robot, robot_session, robot_ps, user, user_ps, received = triangle

    assert user.wait_ready(TIMEOUT_S)
    assert len(robot_ps.peers()) == 2 and len(user_ps.peers()) == 2, "direct links"

    # pub/sub has no history: keep publishing, as the 1 Hz sensor loop does, until subscriptions propagate
    assert wait_until(lambda: robot_session.publish_sensor() or {"sensor", "processed"} <= kinds(received))
    processed = next(msg for kind, msg in received if kind == "processed")
    assert (processed.state, processed.status) == (25.5, "normal")

    user.send_command("forward", 0.5)  # sent once: must not be lost once wait_ready() returned
    assert wait_until(lambda: robot.motors == (0.5, 0.5))
    assert wait_until(lambda: any(k == "status" and m.type == "command_ack" for k, m in list(received)))

    user.send_data("hello player")
    assert wait_until(lambda: "hello player" in log_path.read_text())

    user_ps.close()
    assert wait_until(lambda: robot.motors == (0.0, 0.0)), "robot deadman on user loss"
    assert proc.wait(timeout=TIMEOUT_S) == 0
