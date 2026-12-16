import subprocess
import sys
import time
from pathlib import Path

import pytest

TIMEOUT_S = 10
POLL_S = 0.05


ROOT = Path(__file__).resolve().parent.parent


def spawn(log_path: Path, *cmd: str, stdout=subprocess.DEVNULL) -> subprocess.Popen:
    # stderr to a file: an unread pipe would fill up and block the process
    with open(log_path, "w") as log:
        return subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=stdout, stderr=log, text=True)


def spawn_player(robot_id: str, log_path: Path, *extra: str) -> tuple[subprocess.Popen, str]:
    proc = spawn(log_path, sys.executable, "-m", "cloud_service.player", "--robot-id", robot_id,
                 "--listen-host", "127.0.0.1", "--advertise-host", "127.0.0.1", *extra, stdout=subprocess.PIPE)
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
