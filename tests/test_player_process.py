import signal
import subprocess
import sys

from tests.helpers import TIMEOUT_S, spawn_player, stop_process

RID = "proc-1"
SHORT_JOIN_TIMEOUT_S = "0.5"


def test_sigterm_exits_cleanly(fake_cloud, tmp_path):
    proc, _ = spawn_player(fake_cloud, RID, tmp_path / "player.log")
    try:
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=TIMEOUT_S) == 0
    finally:
        stop_process(proc)


def test_exits_when_no_user_joins(fake_cloud, tmp_path):
    proc, _ = spawn_player(fake_cloud, RID, tmp_path / "player.log", "--user-join-timeout", SHORT_JOIN_TIMEOUT_S)
    try:
        assert proc.wait(timeout=TIMEOUT_S) == 0
    finally:
        stop_process(proc)


def test_exits_when_it_loses_the_cloud(fake_cloud, tmp_path):
    log = tmp_path / "player.log"
    proc, _ = spawn_player(fake_cloud, RID, log)
    try:
        fake_cloud.close()
        assert proc.wait(timeout=TIMEOUT_S) == 0
        assert "lost the cloud" in log.read_text()
    finally:
        stop_process(proc)


def test_start_failure_exits_1():
    proc = subprocess.run(
        [sys.executable, "-m", "cloud_service.player", "--robot-id", RID, "--session-id", "s1",
         "--cloud", "127.0.0.1:1", "--listen-host", "256.0.0.1", "--advertise-host", "x"],
        capture_output=True, text=True, timeout=TIMEOUT_S,
    )
    assert proc.returncode == 1
    assert "failed to start pub/sub node" in proc.stderr
