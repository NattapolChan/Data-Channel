"""Data plane only, over real Zenoh: what the control-plane e2e tests do not check."""
import pytest

from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession
from tests.helpers import TIMEOUT_S, spawn_player, stop_process, wait_until
from user.session import UserSession

RID = "tri-1"
TOKEN = "t0k"


def test_links_are_direct_and_first_command_is_not_lost(fake_cloud, tmp_path):
    proc, player_ep = spawn_player(fake_cloud, RID, tmp_path / "player.log")
    robot_ps, user_ps = ZenohPubSub(), ZenohPubSub()
    try:
        robot = SimulatedRobot()
        robot_port = robot_ps.start("tcp/127.0.0.1:0", [player_ep])
        RobotSession(robot_ps, robot, RID, "s1", TOKEN).start()
        user_ps.start("tcp/127.0.0.1:0", [player_ep, f"tcp/127.0.0.1:{robot_port}"])
        user = UserSession(user_ps, RID, TOKEN)
        user.start()

        assert user.wait_ready(TIMEOUT_S)
        assert len(robot_ps.peers()) == 2 and len(user_ps.peers()) == 2, "every node links to both others"
        user.send_command("forward", 0.5)  # sent once: must not be lost once wait_ready() returned
        assert wait_until(lambda: robot.motors == (0.5, 0.5))
    finally:
        robot_ps.close()
        user_ps.close()
        stop_process(proc)
