USER_JOIN_TIMEOUT_S = 30.0
ROBOT_LOSS_GRACE_S = 10.0  # Player ends the session if the robot's link stays down this long
SENSOR_PERIOD_S = 1.0
PLAYER_STATUS_PERIOD_S = 7.0
MESH_CONNECT_TIMEOUT_S = 5.0
MAX_COMMAND_AGE_S = 1.0
# the robot and model, as "module:name", loaded at startup (see pkg/plugin.py)
ROBOT_IMPL = "examples.terrain:TerrainRobot"
PLAYER_MODEL = "examples.terrain:classify"
DEFAULT_SPEED = 1.0  # jetbot's default for forward/backward/left/right

ZENOH_LEASE_MS = 3000
ZENOH_ADMIN_TIMEOUT_S = 2.0
ZENOH_POLL_S = 0.05

CLOUD_ADDR = "127.0.0.1:50051"
RPC_TIMEOUT_S = 5.0
CONNECT_TIMEOUT_S = 15.0
RECONNECT_BACKOFF_S = 0.5
GRPC_KEEPALIVE_TIME_MS = 1000
GRPC_KEEPALIVE_TIMEOUT_MS = 1000

GRPC_CHANNEL_OPTIONS = [
    ("grpc.keepalive_time_ms", GRPC_KEEPALIVE_TIME_MS),
    ("grpc.keepalive_timeout_ms", GRPC_KEEPALIVE_TIMEOUT_MS),
    ("grpc.keepalive_permit_without_calls", 1),
    ("grpc.http2.max_pings_without_data", 0),
]

