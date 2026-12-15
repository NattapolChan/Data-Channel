import signal
import subprocess
import sys

from tests.helpers import TIMEOUT_S, spawn_player, stop_process

RID = "proc-1"
SHORT_JOIN_TIMEOUT_S = "0.5"


def test_sigterm_exits_cleanly(tmp_path):
    proc, _ = spawn_player(RID, tmp_path / "player.log")
    try:
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=TIMEOUT_S) == 0
    finally:
        stop_process(proc)


def test_exits_when_no_user_joins(tmp_path):
    proc, _ = spawn_player(RID, tmp_path / "player.log", "--user-join-timeout", SHORT_JOIN_TIMEOUT_S)
    try:
        assert proc.wait(timeout=TIMEOUT_S) == 0
    finally:
        stop_process(proc)


def test_start_failure_exits_1_without_ready():
    proc = subprocess.run(
        [sys.executable, "-m", "cloud_service.player", "--robot-id", RID,
         "--listen-host", "256.0.0.1", "--advertise-host", "x"],
        capture_output=True, text=True, timeout=TIMEOUT_S,
    )
    assert proc.returncode == 1 and "READY" not in proc.stdout
    assert "failed to start pub/sub node" in proc.stderr
