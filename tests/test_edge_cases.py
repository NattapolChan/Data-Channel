import signal
import subprocess
import sys

import pytest

from pkg import config
from pkg.pubsub.zenoh_impl import ZenohPubSub
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession
from tests.helpers import TIMEOUT_S, spawn_player, stop_process, wait_until
from user.session import UserSession

RID = "edge-1"
TOKEN = "t0k"
SHORT_TIMEOUT_S = 0.5
UNREACHABLE_EP = "tcp/127.0.0.1:1"


@pytest.fixture
def player(tmp_path):
    log_path = tmp_path / "player.log"
    proc, endpoint = spawn_player(RID, log_path)
    yield proc, endpoint, log_path
    stop_process(proc)


@pytest.fixture
def nodes():
    created = []

    def make() -> ZenohPubSub:
        created.append(ZenohPubSub())
        return created[-1]

    yield make
    for ps in created:
        ps.close()


def test_start_fails_when_a_peer_is_unreachable(player, nodes, monkeypatch):
    _, player_ep, _ = player
    monkeypatch.setattr(config, "MESH_CONNECT_TIMEOUT_S", SHORT_TIMEOUT_S)
    with pytest.raises(ConnectionError, match="1/2 peers"):
        nodes().start("tcp/127.0.0.1:0", [player_ep, UNREACHABLE_EP])


def test_user_not_ready_without_robot(player, nodes):
    _, player_ep, _ = player
    user_ps = nodes()
    user_ps.start("tcp/127.0.0.1:0", [player_ep])
    user = UserSession(user_ps, RID, TOKEN)
    user.start()
    assert not user.wait_ready(SHORT_TIMEOUT_S)


def test_user_crash_stops_robot(player, nodes):
    player_proc, player_ep, _ = player
    robot = SimulatedRobot()
    robot_ps = nodes()
    robot_port = robot_ps.start("tcp/127.0.0.1:0", [player_ep])
    RobotSession(robot_ps, robot, RID, TOKEN).start()

    user_proc = subprocess.Popen(
        [sys.executable, "-m", "user.cli", "--robot-id", RID, "--player-ep", player_ep,
         "--robot-ep", f"tcp/127.0.0.1:{robot_port}", "--session-token", TOKEN],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
    )
    try:
        user_proc.stdin.write("forward 0.5\n")  # read by the CLI once the mesh is ready
        user_proc.stdin.flush()
        assert wait_until(lambda: robot.motors == (0.5, 0.5))

        user_proc.send_signal(signal.SIGKILL)  # no goodbye: only the lease expiry reveals it
        assert wait_until(lambda: robot.motors == (0.0, 0.0)), "robot deadman on user crash"
        assert player_proc.wait(timeout=TIMEOUT_S) == 0
    finally:
        stop_process(user_proc)
