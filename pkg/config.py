USER_JOIN_TIMEOUT_S = 30.0
SENSOR_PERIOD_S = 1.0
PLAYER_STATUS_PERIOD_S = 7.0
MESH_CONNECT_TIMEOUT_S = 5.0
MAX_COMMAND_AGE_S = 1.0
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

# examples/terrain.py: state = TERRAIN_BASE + TERRAIN_AMPLITUDE * sin(x), warning above WARN_THRESHOLD
TERRAIN_BASE = 25.5
TERRAIN_AMPLITUDE = 10.0
WARN_THRESHOLD = 30.0
ROBOT_MAX_SPEED_MPS = 0.5  # track speed at motor value 1.0
