def sensor(robot_id: str) -> str:
    return f"robot/{robot_id}/sensor"


def command(robot_id: str) -> str:
    return f"robot/{robot_id}/command"


def processed(robot_id: str) -> str:
    return f"robot/{robot_id}/processed"


def status(robot_id: str) -> str:
    return f"robot/{robot_id}/status"


def alive(robot_id: str, role: str) -> str:
    return f"robot/{robot_id}/alive/{role}"
