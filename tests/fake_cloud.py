import queue
from concurrent.futures import ThreadPoolExecutor

import grpc

from pkg.codec import control_pb2 as pb
from pkg.codec.control_pb2_grpc import ControlServiceServicer, add_ControlServiceServicer_to_server


class FakeCloud(ControlServiceServicer):
    """Only PlayerStream, so Players run without the Go cloud. Accepts any spawn token."""

    def __init__(self) -> None:
        self.registered: queue.Queue[pb.RegisterPlayerRequest] = queue.Queue()
        self._server = grpc.server(ThreadPoolExecutor(max_workers=8), options=[
            ("grpc.http2.min_ping_interval_without_data_ms", 500),
            ("grpc.keepalive_permit_without_calls", 1),
        ])
        add_ControlServiceServicer_to_server(self, self._server)
        self.addr = f"127.0.0.1:{self._server.add_insecure_port('127.0.0.1:0')}"
        self._server.start()

    def PlayerStream(self, requests, context):
        self.registered.put(next(requests))
        yield pb.RegisterPlayerAck()
        for _ in requests:
            pass

    def close(self) -> None:
        self._server.stop(grace=None)
