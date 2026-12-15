import json
import threading
from typing import Any, Callable, Dict, List, Tuple

import zenoh

from pkg import config
from pkg.pubsub.interface import Delivery, Handler, Message, PubSub, Undeclare

_CONGESTION = {
    Delivery.RELAX: zenoh.CongestionControl.DROP,
    Delivery.RELIABLE: zenoh.CongestionControl.BLOCK,
}


class ZenohPubSub(PubSub):
    def __init__(self, lease_ms: int = config.ZENOH_LEASE_MS,
                 admin_timeout_s: float = config.ZENOH_ADMIN_TIMEOUT_S) -> None:
        self._lease_ms = lease_ms
        self._admin_timeout_s = admin_timeout_s
        self._session: zenoh.Session | None = None
        self._publishers: Dict[Tuple[str, Delivery], zenoh.Publisher] = {}
        self._entities: set[Any] = set()
        self._lock = threading.Lock()

    def start(self, listen_endpoint: str, connect_peers: List[str]) -> int:
        self._session = zenoh.open(self._config(listen_endpoint, connect_peers))
        try:
            return self._bound_port()
        except Exception:
            self.close()
            raise

    def publish(self, topic: str, payload: bytes, delivery: Delivery = Delivery.RELAX) -> None:
        with self._lock:
            pub = self._publishers.get((topic, delivery))
            if pub is None:
                pub = self._session.declare_publisher(
                    topic,
                    congestion_control=_CONGESTION[delivery],
                    reliability=zenoh.Reliability.RELIABLE,
                    allowed_destination=zenoh.Locality.REMOTE,
                )
                self._publishers[(topic, delivery)] = pub
        pub.put(payload)

    def subscribe(self, topic: str, handler: Handler) -> Undeclare:
        def on_sample(sample: zenoh.Sample) -> None:
            handler(Message(str(sample.key_expr), sample.payload.to_bytes()))

        return self._keep(self._session.declare_subscriber(topic, on_sample))

    def declare_liveliness(self, key: str) -> Undeclare:
        return self._keep(self._session.liveliness().declare_token(key))

    def watch_liveliness(self, key: str, on_change: Callable[[bool], None]) -> Undeclare:
        def on_sample(sample: zenoh.Sample) -> None:
            on_change(sample.kind == zenoh.SampleKind.PUT)

        return self._keep(self._session.liveliness().declare_subscriber(key, on_sample, history=True))

    def peers(self) -> List[str]:
        return [str(z) for z in self._session.info.peers_zid()]

    def close(self) -> None:
        with self._lock:
            session, self._session = self._session, None
            self._publishers.clear()
            self._entities.clear()
        if session is not None:
            session.close()

    def _config(self, listen_endpoint: str, connect_peers: List[str]) -> zenoh.Config:
        cfg = zenoh.Config()
        cfg.insert_json5("mode", '"peer"')
        cfg.insert_json5("listen/endpoints", json.dumps([listen_endpoint]))
        cfg.insert_json5("connect/endpoints", json.dumps(connect_peers))
        cfg.insert_json5("scouting/multicast/enabled", "false")
        cfg.insert_json5("scouting/gossip/enabled", "false")
        cfg.insert_json5("transport/link/tx/lease", str(self._lease_ms))
        # adminspace is the only way to read the port bound for ":0"
        cfg.insert_json5("adminspace/enabled", "true")
        cfg.insert_json5("adminspace/permissions", '{"read": true, "write": false}')
        return cfg

    def _bound_port(self) -> int:
        key = f"@/{self._session.info.zid()}/peer"
        for reply in self._session.get(key, timeout=self._admin_timeout_s):
            locators = json.loads(reply.ok.payload.to_string())["locators"]
            return int(locators[0].rsplit(":", 1)[1])
        raise RuntimeError("could not read bound port from adminspace")

    def _keep(self, entity: Any) -> Undeclare:
        # zenoh undeclares a token when it is garbage-collected, so hold every entity until undeclared
        with self._lock:
            self._entities.add(entity)

        def undeclare() -> None:
            with self._lock:
                if entity not in self._entities:
                    return
                self._entities.discard(entity)
            entity.undeclare()

        return undeclare
