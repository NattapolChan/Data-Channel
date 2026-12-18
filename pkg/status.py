import time

from pkg import topics
from pkg.codec import StatusEvent
from pkg.pubsub import Delivery, PubSub


def publish_status(ps: PubSub, robot_id: str, source: str, event_type: str, detail: str = "",
                   delivery: Delivery = Delivery.RELAX) -> None:
    event = StatusEvent(source=source, type=event_type, detail=detail, ts_ns=time.time_ns())
    ps.publish(topics.status(robot_id), event.SerializeToString(), delivery)
