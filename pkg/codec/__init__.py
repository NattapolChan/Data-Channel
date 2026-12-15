from google.protobuf.json_format import MessageToJson
from google.protobuf.message import Message

from pkg.codec.messages_pb2 import Command, ProcessedData, SensorData, StatusEvent

MOVES = ("forward", "backward", "left", "right")


def to_json(msg: Message) -> str:
    return MessageToJson(msg, indent=None, preserving_proto_field_name=True)
