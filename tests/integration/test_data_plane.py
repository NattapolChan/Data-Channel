
import pytest

from pkg.pubsub.zenoh_impl import ZenohPubSub
from examples.terrain import TerrainRobot
from robot.session import RobotSession
from tests.helpers import TIMEOUT_S, spawn_player, stop_process, wait_until
from user.session import UserSession

RID = "tri-1"
TOKEN = "t0k"
SHORT_TIMEOUT_S = 0.5


def test_links_are_direct_and_first_command_is_not_lost(fake_cloud, tmp_path):
    proc, player_ep = spawn_player(fake_cloud, RID, tmp_path / "player.log")
    robot_ps, user_ps = ZenohPubSub(), ZenohPubSub()
    try:
        robot = TerrainRobot()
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


@pytest.mark.parametrize("trigger, reason", [
    ("no user", "no user joined"),
    ("cloud gone", "lost the cloud"),
])
def test_player_exits_on_its_own(fake_cloud, tmp_path, trigger, reason):
    log = tmp_path / "player.log"
    extra = ("--user-join-timeout", str(SHORT_TIMEOUT_S)) if trigger == "no user" else ()
    proc, _ = spawn_player(fake_cloud, RID, log, *extra)
    try:
        if trigger == "cloud gone":
            fake_cloud.close()
        assert proc.wait(timeout=TIMEOUT_S) == 0
        assert reason in log.read_text()
    finally:
        stop_process(proc)

