import time

import pytest

from pkg import topics
from pkg.codec import Command, SensorData, StatusEvent
from robot.jetbot_sim import SimulatedRobot
from robot.session import RobotSession
from tests.mock_pubsub import InMemoryBus, InMemoryPubSub

RID = "r1"
TOKEN = "t0k"


@pytest.fixture
def mesh():
    bus = InMemoryBus()
    robot_ps, user_ps = InMemoryPubSub(bus, "robot"), InMemoryPubSub(bus, "user")
    robot_ps.start("", [])
    user_ps.start("", [])
    robot = SimulatedRobot()
    session = RobotSession(robot_ps, robot, RID, "s1", TOKEN)
    session.start()
    statuses = []
    user_ps.subscribe(topics.status(RID), lambda m: statuses.append(StatusEvent.FromString(m.payload)))
    return robot, session, user_ps, statuses


def send(user_ps, command, token=TOKEN, speed=0.0, age_s=0.0):
    cmd = Command(command=command, speed=speed, session_token=token, ts_ns=time.time_ns() - int(age_s * 1e9))
    user_ps.publish(topics.command(RID), cmd.SerializeToString())


def test_valid_command_moves_robot_and_acks(mesh):
    robot, _, user_ps, statuses = mesh
    send(user_ps, "forward", speed=0.5)
    assert robot.motors == (0.5, 0.5)
    send(user_ps, "stop")
    assert robot.motors == (0.0, 0.0)
    assert [(s.type, s.detail) for s in statuses] == [("command_ack", "forward"), ("command_ack", "stop")]


@pytest.mark.parametrize("command, token, error", [
    ("forward", "wrong", "invalid session token"),
    ("fly", TOKEN, "unknown command 'fly'"),
])
def test_rejected_command_does_not_move_robot(mesh, command, token, error):
    robot, _, user_ps, statuses = mesh
    send(user_ps, command, token=token)
    assert robot.motors == (0.0, 0.0)
    assert (statuses[-1].type, statuses[-1].detail) == ("command_rejected", error)


def test_stale_move_is_rejected_but_stale_stop_runs(mesh):
    robot, _, user_ps, statuses = mesh
    send(user_ps, "forward", speed=0.5)
    send(user_ps, "forward", speed=0.9, age_s=2.0)
    assert robot.motors == (0.5, 0.5)
    assert (statuses[-1].type, statuses[-1].detail) == ("command_rejected", "stale command")

    send(user_ps, "stop", age_s=2.0)
    assert robot.motors == (0.0, 0.0)


def test_user_loss_stops_robot_but_only_end_closes_the_session(mesh):
    robot, session, user_ps, _ = mesh
    user_ps.declare_liveliness(topics.alive(RID, "user"))
    send(user_ps, "forward")
    user_ps.close()
    assert robot.motors == (0.0, 0.0)

    back = InMemoryPubSub(user_ps._bus, "user-back")
    back.start("", [])
    send(back, "forward")
    assert robot.motors == (1.0, 1.0), "a blip must not end the session"

    session.end()
    send(back, "forward", speed=0.5)
    assert robot.motors == (0.0, 0.0)


def test_publish_sensor(mesh):
    _, session, user_ps, _ = mesh
    samples = []
    user_ps.subscribe(topics.sensor(RID), lambda m: samples.append(SensorData.FromString(m.payload)))
    session.publish_sensor()
    assert samples[0].state == 25.5 and samples[0].ts_ns > 0
