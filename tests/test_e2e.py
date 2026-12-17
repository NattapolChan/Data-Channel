import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import grpc
import pytest

from pkg import auth
from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceStub
from tests.helpers import ROOT, TIMEOUT_S, spawn, stop_process, wait_until

RID = "e2e-1"
FASTER_THAN_LEASE_S = 1.0

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs go to build the cloud service")


@pytest.fixture(scope="session")
def cloud_bin(tmp_path_factory):
    out = tmp_path_factory.mktemp("bin") / "cloud"
    subprocess.run(["go", "build", "-o", str(out), "./cloud_service/cmd/cloud"], cwd=ROOT, check=True)
    return out


def logged(path: Path, text: str) -> bool:
    return text in path.read_text()


@pytest.fixture
def cloud(cloud_bin, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{s.getsockname()[1]}"
    log = tmp_path / "cloud.log"
    proc = spawn(log, str(cloud_bin), "--listen", addr, "--python", sys.executable, "--player-dir", str(ROOT))
    channel = grpc.insecure_channel(addr)
    grpc.channel_ready_future(channel).result(timeout=TIMEOUT_S)
    yield addr, ControlServiceStub(channel), log
    channel.close()
    proc.terminate()
    proc.wait(timeout=TIMEOUT_S)


@pytest.fixture
def launch(cloud, tmp_path):
    addr = cloud[0]
    procs = []

    def robot(name: str = "robot") -> tuple[subprocess.Popen, Path]:
        log = tmp_path / f"{name}.log"
        procs.append(spawn(log, sys.executable, "-m", "robot.agent", "--robot-id", RID, "--cloud", addr,
                           "--listen-host", "127.0.0.1", "--advertise-host", "127.0.0.1"))
        return procs[-1], log

    def user() -> tuple[subprocess.Popen, Path, Path]:
        out, log = tmp_path / "user.out", tmp_path / "user.log"
        with open(out, "w") as f:
            procs.append(spawn(log, sys.executable, "-m", "user.cli", "--cloud", addr, stdout=f))
        return procs[-1], out, log

    yield SimpleNamespace(robot=robot, user=user)
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            stop_process(proc)


def status(stub: ControlServiceStub) -> str:
    robots = stub.ListRobots(pb.ListRobotsRequest(), timeout=TIMEOUT_S, metadata=auth.bearer("test")).robots
    return next((pb.RobotStatus.Name(r.status) for r in robots if r.robot_id == RID), "MISSING")


def send(proc: subprocess.Popen, *lines: str) -> None:
    proc.stdin.write("".join(f"{line}\n" for line in lines))
    proc.stdin.flush()


def connect(user, robot_log: Path) -> tuple[subprocess.Popen, Path, Path]:
    proc, out, log = user()
    send(proc, f"connect {RID}")
    assert wait_until(lambda: logged(out, f"connected to {RID}")), out.read_text()
    send(proc, "forward 0.5")
    assert wait_until(lambda: logged(robot_log, "-> (0.50, 0.50)"))
    return proc, out, log


def test_robot_clean_exit_goes_offline_at_once(cloud, launch):
    _, stub, _ = cloud
    robot, _ = launch.robot()
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")

    robot.send_signal(signal.SIGTERM)
    assert robot.wait(timeout=TIMEOUT_S) == 0
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_OFFLINE", timeout=FASTER_THAN_LEASE_S)


def test_duplicate_robot_exits(cloud, launch):
    _, stub, _ = cloud
    launch.robot()
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")

    dup, log = launch.robot("dup")
    assert dup.wait(timeout=TIMEOUT_S) == 1
    assert logged(log, "registration rejected")


def test_full_session_through_cli(cloud, launch):
    _, stub, cloud_log = cloud
    _, robot_log = launch.robot()
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")

    user, _, user_log = connect(launch.user, robot_log)
    assert status(stub) == "ROBOT_STATUS_IN_SESSION"
    send(user, "send hello")
    assert wait_until(lambda: logged(cloud_log, '"detail": "hello"')), "player receives user data"
    assert wait_until(lambda: logged(user_log, '"status": "normal"')), "user receives processed data"
    assert logged(user_log, f"recv robot/{RID}/sensor")

    send(user, "disconnect")
    assert wait_until(lambda: logged(robot_log, "-> (0.00, 0.00)"))
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")
    send(user, "quit")
    assert user.wait(timeout=TIMEOUT_S) == 0


def test_user_crash_stops_robot_and_ends_session(cloud, launch):
    _, stub, _ = cloud
    _, robot_log = launch.robot()
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")

    user, _, _ = connect(launch.user, robot_log)
    user.send_signal(signal.SIGKILL)  # no Disconnect call: only the liveliness lease reveals it
    assert wait_until(lambda: logged(robot_log, "-> (0.00, 0.00)")), "robot deadman on user crash"
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE"), "player exit ends the session"


def test_cloud_ending_the_session_closes_the_user_node_at_once(cloud, launch):
    _, stub, _ = cloud
    robot, robot_log = launch.robot()
    assert wait_until(lambda: status(stub) == "ROBOT_STATUS_ONLINE")

    _, out, _ = connect(launch.user, robot_log)
    robot.send_signal(signal.SIGTERM)
    assert wait_until(lambda: logged(out, "session ended by the cloud")), "without waiting for the next command"
