import subprocess
import sys
import time

import pytest

TIMEOUT_S = 10
POLL_S = 0.05


def spawn_player(robot_id: str, log_path, *extra: str) -> tuple[subprocess.Popen, str]:
    # stderr to a file: an unread pipe would fill up and block the Player
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "cloud_service.player", "--robot-id", robot_id,
             "--listen-host", "127.0.0.1", "--advertise-host", "127.0.0.1", *extra],
            stdout=subprocess.PIPE, stderr=log, text=True,
        )
    line = proc.stdout.readline().strip()
    if not line.startswith("READY tcp/127.0.0.1:"):
        proc.kill()
        proc.wait()
        pytest.fail(f"no READY line (got {line!r}); player stderr:\n{log_path.read_text()}")
    return proc, line.split(" ", 1)[1]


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
