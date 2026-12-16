import json
import time
from typing import Any, Callable, List

import zenoh

from pkg import config
from pkg.pubsub.interface import Delivery, Handler, Message, PubSub

_CONGESTION = {
    Delivery.RELAX: zenoh.CongestionControl.DROP,
    Delivery.RELIABLE: zenoh.CongestionControl.BLOCK,
}


class ZenohPubSub(PubSub):
    def __init__(self) -> None:
        self._session: zenoh.Session | None = None
        self._entities: List[Any] = []

    def start(self, listen_endpoint: str, connect_peers: List[str]) -> int:
        self._session = zenoh.open(self._config(listen_endpoint, connect_peers))
        try:
            self._wait_for_peers(len(connect_peers))
            return self._bound_port()
        except Exception:
            self.close()
            raise

    def publish(self, topic: str, payload: bytes, delivery: Delivery = Delivery.RELAX) -> None:
        self._session.put(topic, payload, congestion_control=_CONGESTION[delivery],
                          allowed_destination=zenoh.Locality.REMOTE)

    def subscribe(self, topic: str, handler: Handler) -> None:
        def on_sample(sample: zenoh.Sample) -> None:
            handler(Message(str(sample.key_expr), sample.payload.to_bytes()))

        self._entities.append(self._session.declare_subscriber(topic, on_sample))

    def declare_liveliness(self, key: str) -> None:
        self._entities.append(self._session.liveliness().declare_token(key))

    def watch_liveliness(self, key: str, on_change: Callable[[bool], None]) -> None:
        def on_sample(sample: zenoh.Sample) -> None:
            on_change(sample.kind == zenoh.SampleKind.PUT)

        self._entities.append(self._session.liveliness().declare_subscriber(key, on_sample, history=True))

    def peers(self) -> List[str]:
        return [str(z) for z in self._session.info.peers_zid()]

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None
            self._entities.clear()

    @staticmethod
    def _config(listen_endpoint: str, connect_peers: List[str]) -> zenoh.Config:
        cfg = zenoh.Config()
        cfg.insert_json5("mode", '"peer"')
        cfg.insert_json5("listen/endpoints", json.dumps([listen_endpoint]))
        cfg.insert_json5("connect/endpoints", json.dumps(connect_peers))
        cfg.insert_json5("scouting/multicast/enabled", "false")
        cfg.insert_json5("scouting/gossip/enabled", "false")
        cfg.insert_json5("transport/link/tx/lease", str(config.ZENOH_LEASE_MS))
        cfg.insert_json5("adminspace/enabled", "true")
        cfg.insert_json5("adminspace/permissions", '{"read": true, "write": false}')
        return cfg

    def _wait_for_peers(self, expected: int) -> None:
        # zenoh retries unreachable peers in the background instead of failing open()
        deadline = time.monotonic() + config.MESH_CONNECT_TIMEOUT_S
        while (connected := len(self._session.info.peers_zid())) < expected:
            if time.monotonic() > deadline:
                raise ConnectionError(f"connected to {connected}/{expected} peers")
            time.sleep(config.ZENOH_POLL_S)

    def _bound_port(self) -> int:
        key = f"@/{self._session.info.zid()}/peer"
        for reply in self._session.get(key, timeout=config.ZENOH_ADMIN_TIMEOUT_S):
            locators = json.loads(reply.ok.payload.to_string())["locators"]
            return int(locators[0].rsplit(":", 1)[1])
        raise RuntimeError("could not read bound port from adminspace")
