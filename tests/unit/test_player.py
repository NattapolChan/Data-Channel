import pytest

from cloud_service.player import Player
from examples.terrain import classify
from pkg import topics
from pkg.codec import ProcessedData, SensorData, StatusEvent
from pkg.pubsub import Delivery
from tests.mock_pubsub import InMemoryBus, InMemoryPubSub

RID = "r1"


@pytest.fixture
def mesh():
    bus = InMemoryBus()
    nodes = {name: InMemoryPubSub(bus, name) for name in ("player", "robot", "user")}
    for node in nodes.values():
        node.start("tcp/0.0.0.0:0", [])
    player = Player(nodes["player"], RID, classify)
    player.start()
    return player, nodes


def test_sensor_is_processed_and_republished(mesh):
    player, nodes = mesh
    received = []
    nodes["user"].subscribe(topics.processed(RID), lambda m: received.append(ProcessedData.FromString(m.payload)))

    for state in (25.5, 30.0, 30.1):
        nodes["robot"].publish(topics.sensor(RID), SensorData(state=state, ts_ns=123).SerializeToString())
    nodes["robot"].publish(topics.sensor("other"), SensorData(state=1.0).SerializeToString())

    assert [(p.state, p.status, p.ts_ns) for p in received] == [
        (25.5, "normal", 123), (30.0, "normal", 123), (30.1, "warning", 123)], "other robots are ignored"
    assert nodes["player"].published[-1][2] is Delivery.RELAX

    player.publish_status()
    assert StatusEvent.FromString(nodes["player"].published[-1][1]).detail == "processed=3"

