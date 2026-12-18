import math
import time

import pytest

from pkg import topics
from pkg.codec import Command, StatusEvent
from examples.terrain import TerrainRobot
from robot.session import RobotSession
from tests.mock_pubsub import InMemoryBus, InMemoryPubSub

RID = "r1"
TOKEN = "t0k"
MOVING = (0.5, 0.5)
STOPPED = (0.0, 0.0)


@pytest.fixture
def mesh():
    bus = InMemoryBus()
    robot_ps, user_ps = InMemoryPubSub(bus, "robot"), InMemoryPubSub(bus, "user")
    robot_ps.start("", [])
    user_ps.start("", [])
    robot = TerrainRobot()
    session = RobotSession(robot_ps, robot, RID, "s1", TOKEN)
    session.start()
    statuses = []
    user_ps.subscribe(topics.status(RID), lambda m: statuses.append(StatusEvent.FromString(m.payload)))
    return robot, session, user_ps, statuses


def send(user_ps, command, token=TOKEN, speed=0.0, age_s=0.0):
    cmd = Command(command=command, speed=speed, session_token=token, ts_ns=time.time_ns() - int(age_s * 1e9))
    user_ps.publish(topics.command(RID), cmd.SerializeToString())


@pytest.mark.parametrize("command, speed, token, age_s, motors, status", [
    ("forward", 0.9, TOKEN, 0.0, (0.9, 0.9), ("command_ack", "forward")),
    ("stop", 0.0, TOKEN, 2.0, STOPPED, ("command_ack", "stop")),  # stop is never too late
    ("forward", 0.9, "wrong", 0.0, MOVING, ("command_rejected", "invalid session token")),
    ("forward", math.nan, TOKEN, 0.0, MOVING, ("command_rejected", "invalid speed nan")),
    ("forward", 0.9, TOKEN, 2.0, MOVING, ("command_rejected", "stale command")),
])
def test_command_rules(mesh, command, speed, token, age_s, motors, status):
    robot, _, user_ps, statuses = mesh
    send(user_ps, "forward", speed=MOVING[0])
    send(user_ps, command, token=token, speed=speed, age_s=age_s)
    assert robot.motors == motors
    assert (statuses[-1].type, statuses[-1].detail) == status


def test_user_loss_stops_robot_but_only_end_closes_the_session(mesh):
    robot, session, user_ps, _ = mesh
    user_ps.declare_liveliness(topics.alive(RID, "user"))
    send(user_ps, "forward", speed=0.5)
    user_ps.close()
    assert robot.motors == STOPPED, "deadman"

    back = InMemoryPubSub(user_ps._bus, "user-back")
    back.start("", [])
    send(back, "forward", speed=0.5)
    assert robot.motors == MOVING, "a blip must not end the session"

    session.end()
    send(back, "forward", speed=0.9)
    assert robot.motors == STOPPED


