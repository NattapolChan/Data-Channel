import pytest

from cloud_service.player import Player, classify
from pkg import topics
from pkg.codec import ProcessedData, SensorData, StatusEvent
from pkg.pubsub import Delivery
from tests.mock_pubsub import InMemoryBus, InMemoryPubSub

RID = "r1"
THRESHOLD = 30.0


@pytest.fixture
def mesh():
    bus = InMemoryBus()
    nodes = {name: InMemoryPubSub(bus, name) for name in ("player", "robot", "user")}
    for node in nodes.values():
        node.start("tcp/0.0.0.0:0", [])
    player = Player(nodes["player"], RID, warn_threshold=THRESHOLD)
    player.start()
    return player, nodes


@pytest.mark.parametrize("state, expected", [(25.5, "normal"), (30.0, "normal"), (30.1, "warning")])
def test_classify(state, expected):
    assert classify(state, THRESHOLD) == expected


def test_sensor_is_processed_and_republished(mesh):
    _, nodes = mesh
    received = []
    nodes["user"].subscribe(topics.processed(RID), lambda m: received.append(ProcessedData.FromString(m.payload)))

    nodes["robot"].publish(topics.sensor(RID), SensorData(state=25.5, ts_ns=123).SerializeToString())

    assert received == [ProcessedData(state=25.5, status="normal", ts_ns=123)]
    assert nodes["player"].published[-1][2] is Delivery.RELAX


def test_user_join_publishes_ready_and_leave_ends_session(mesh):
    player, nodes = mesh
    statuses = []
    nodes["robot"].subscribe(topics.status(RID), lambda m: statuses.append(StatusEvent.FromString(m.payload)))

    nodes["user"].declare_liveliness(topics.alive(RID, "user"))
    assert [(s.source, s.type) for s in statuses] == [("player", "ready")]
    assert not player.done.is_set()

    nodes["user"].close()
    assert player.done.is_set() and player.exit_reason == "user left"


def test_player_ignores_other_robots(mesh):
    _, nodes = mesh
    nodes["robot"].publish(topics.sensor("other"), SensorData(state=1.0).SerializeToString())
    assert nodes["player"].published == []
