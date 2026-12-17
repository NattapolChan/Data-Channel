import queue
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.fake_cloud import FakeCloud

TIMEOUT_S = 10
POLL_S = 0.05


ROOT = Path(__file__).resolve().parent.parent


def spawn(log_path: Path, *cmd: str, stdout=subprocess.DEVNULL) -> subprocess.Popen:
    # stderr to a file: an unread pipe would fill up and block the process
    with open(log_path, "w") as log:
        return subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout, stderr=log, text=True)


def spawn_player(cloud: FakeCloud, robot_id: str, log_path: Path, *extra: str) -> tuple[subprocess.Popen, str]:
    proc = spawn(log_path, sys.executable, "-m", "cloud_service.player", "--robot-id", robot_id,
                 "--session-id", "s1", "--cloud", cloud.addr,
                 "--listen-host", "127.0.0.1", "--advertise-host", "127.0.0.1", *extra)
    try:
        return proc, cloud.registered.get(timeout=TIMEOUT_S).player_endpoint
    except queue.Empty:
        stop_process(proc)
        pytest.fail(f"player did not register; player stderr:\n{log_path.read_text()}")


def stop_process(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait()


def wait_until(predicate, timeout: float = TIMEOUT_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(POLL_S)
    return False
