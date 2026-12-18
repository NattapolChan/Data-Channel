from google.protobuf.json_format import MessageToJson
from google.protobuf.message import Message

from pkg.codec.messages_pb2 import Command, ProcessedData, SensorData, StatusEvent

MOVES = ("forward", "backward", "left", "right")


def to_json(msg: Message) -> str:
    if isinstance(msg, Command) and msg.session_token:
        redacted = Command()
        redacted.CopyFrom(msg)
        redacted.session_token = "<redacted>"
        msg = redacted
    return MessageToJson(msg, indent=None, preserving_proto_field_name=True,
                         always_print_fields_with_no_presence=True)  # show 0.0 instead of dropping it
