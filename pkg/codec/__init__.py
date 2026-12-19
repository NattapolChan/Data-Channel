import logging
import time

from google.protobuf.json_format import MessageToJson
from google.protobuf.message import Message

from pkg.codec.messages_pb2 import Command, ProcessedData, SensorData, StatusEvent

MOVES = ("forward", "backward", "left", "right")


def log_received(log: logging.Logger, topic: str, msg: Message) -> None:
    if not log.isEnabledFor(logging.INFO):
        return  # the JSON below costs more than the rest of the receive path
    latency = ""
    if isinstance(msg, (SensorData, ProcessedData)):  # ts_ns is the robot's sample time
        latency = f" latency={(time.time_ns() - msg.ts_ns) / 1e6:.2f}ms"
    log.info("recv %s %s%s", topic, to_json(msg), latency)


def to_json(msg: Message) -> str:
    if isinstance(msg, Command) and msg.session_token:
        redacted = Command()
        redacted.CopyFrom(msg)
        redacted.session_token = "<redacted>"
        msg = redacted
    return MessageToJson(msg, indent=None, preserving_proto_field_name=True,
                         always_print_fields_with_no_presence=True)  # show 0.0 instead of dropping it
