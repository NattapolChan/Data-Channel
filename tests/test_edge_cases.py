import pytest

from pkg import config
from pkg.pubsub.zenoh_impl import ZenohPubSub
from tests.helpers import spawn_player, stop_process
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
