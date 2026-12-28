"""StudentAgent 独立测试。所有时间和编号均为测试输入。"""

from dataclasses import FrozenInstanceError

import pytest
from mesa import Agent, Model

from seat_sim.simulation.student import (
    ExitReason,
    StudentAgent,
    StudentState,
    WaitOutcome,
    WaitRecord,
)


def test_independent_wait_records():
    first = WaitRecord(1, 3, 3, WaitOutcome.SEATED)
    second = WaitRecord(2, 8, 11, WaitOutcome.ABANDONED)
    assert (first.duration, second.duration) == (0, 3)
    with pytest.raises(FrozenInstanceError):
        first.end_time = 8


@pytest.mark.parametrize("args", [
    (0, 0, 0, WaitOutcome.SEATED),
    (1, -1, 1, WaitOutcome.SEATED),
    (1, 3, 2, WaitOutcome.ABANDONED),
    (1, 0, True, WaitOutcome.SEATED),
    (1, 0, 0, "SEATED"),
])
def test_invalid_wait_record(args):
    with pytest.raises(ValueError):
        WaitRecord(*args)


@pytest.fixture
def student():
    return StudentAgent(Model(), "student-A", arrival_time=3, study_duration=2)


def reject(student, action, *args):
    before = vars(student).copy()
    registered = tuple(student.model.agents)
    with pytest.raises(ValueError):
        action(*args)
    assert vars(student) == before
    assert tuple(student.model.agents) == registered


def test_initial_registration(student):
    assert isinstance(student, Agent) and student in student.model.agents
    assert student.student_id == "student-A" and isinstance(student.unique_id, int)
    assert student.state is StudentState.ARRIVED and student.is_active
    assert student.remaining_study_time == 2 and student.studied_time == 0
    assert not student.has_seat and not student.is_study_complete
    assert student.wait_history == () and student.exit_reason is None
    assert student.away_start_time is student.return_time is student.exit_time is None


@pytest.mark.parametrize("args", [
    (None, 0, 1), (True, 0, 1), (" ", 0, 1), (1, -1, 1), (1, 1.5, 1),
    (1, 0, 0), (1, 0, -1), (1, 0, True),
])
def test_invalid_registration(args):
    model = Model()
    with pytest.raises(ValueError):
        StudentAgent(model, *args)
    assert not model.agents


def test_start_once_at_arrival(student):
    reject(student, student.start_waiting, 2)
    reject(student, student.start_waiting, 4)
    reject(student, student.leave_temporarily, 3, 5)
    student.start_waiting(3)
    assert student.state is StudentState.WAITING and student.wait_start_time == 3
    reject(student, student.start_waiting, 3)
    reject(student, student.return_from_away, 5)


@pytest.fixture
def learning(student):
    student.start_waiting(3)
    student.take_seat(0, 3)
    return student


def test_immediate_seating(learning):
    assert learning.wait_history == (WaitRecord(1, 3, 3, WaitOutcome.SEATED),)
    assert learning.has_seat and learning.seat_id == 0
    assert learning.wait_start_time is None
    reject(learning, learning.take_seat, 1, 3)
    reject(learning, learning.current_wait_duration, 3)


def test_censored_wait_continues(student):
    student.start_waiting(3)
    before = vars(student).copy()
    assert student.current_wait_duration(5) == 2
    assert vars(student) == before
    student.take_seat(1, 6)
    assert student.wait_history == (WaitRecord(1, 3, 6, WaitOutcome.SEATED),)
    assert student.remaining_study_time == 2


def test_reject_bad_wait_operations(student):
    reject(student, student.take_seat, 0, 3)
    student.start_waiting(3)
    reject(student, student.current_wait_duration, 2)
    reject(student, student.take_seat, 1, 2)
    reject(student, student.take_seat, -1, 3)
    reject(student, student.take_seat, False, 3)
    reject(student, student.study_one_minute, 4)


def test_multiple_records_without_opening_p0_requeue(student):
    # 用历史段作为测试夹具，验证追加行为，不创建失座重排接口。
    student.start_waiting(3)
    earlier = (WaitRecord(1, 3, 4, WaitOutcome.SEATED),)
    student.wait_history = earlier
    student.wait_start_time = 7
    student.take_seat(1, 10)
    assert student.wait_history == earlier + (WaitRecord(2, 7, 10, WaitOutcome.SEATED),)
    assert len(earlier) == 1


def test_study_minute_boundaries(learning):
    for t in (2, 3, 5, 4.0):
        reject(learning, learning.study_one_minute, t)
    assert learning.study_one_minute(4) == 1
    reject(learning, learning.study_one_minute, 4)
    assert learning.study_one_minute(5) == 0
    assert learning.studied_time == 2 and learning.is_study_complete
    reject(learning, learning.study_one_minute, 6)
    reject(learning, learning.leave_temporarily, 5, 7)


def test_absence_pauses_learning_and_keeps_seat(learning):
    learning.study_one_minute(4)
    history = learning.wait_history
    learning.leave_temporarily(4, 7)
    assert learning.state is StudentState.AWAY
    assert (learning.away_start_time, learning.return_time) == (4, 7)
    assert learning.has_seat and learning.seat_id == 0
    reject(learning, learning.return_from_away, 6)
    reject(learning, learning.start_waiting, 7)
    reject(learning, learning.take_seat, 2, 7)
    for t in (5, 6, 7):
        reject(learning, learning.study_one_minute, t)
    learning.return_from_away(7)
    assert learning.state is StudentState.LEARNING
    assert learning.return_time is learning.away_start_time is None
    assert learning.seat_id == 0 and learning.wait_history == history
    assert learning.remaining_study_time == 1
    reject(learning, learning.study_one_minute, 7)
    assert learning.study_one_minute(8) == 0


def test_multiple_absences(learning):
    for start in (3, 6):
        learning.leave_temporarily(start, start + 2)
        learning.return_from_away(start + 2)
        learning.study_one_minute(start + 3)
    assert learning.is_study_complete and len(learning.wait_history) == 1


def test_invalid_absence(learning):
    reject(learning, learning.leave_temporarily, 2, 7)
    reject(learning, learning.leave_temporarily, 4, 7)
    reject(learning, learning.leave_temporarily, 3, 2)
    reject(learning, learning.return_from_away, 3)


def test_completed_exit_and_external_removal(learning):
    agent = learning
    reject(agent, agent.complete_study, 3)
    reject(agent, agent.abandon_waiting, 3)
    agent.study_one_minute(4)
    agent.study_one_minute(5)
    reject(agent, agent.complete_study, 4)
    reject(agent, agent.complete_study, 6)
    agent.complete_study(5)
    assert agent.exit_reason is ExitReason.COMPLETED and agent.exit_time == 5
    assert not agent.has_seat and not agent.is_active
    assert agent.state is StudentState.EXITED and agent in agent.model.agents
    archive = (agent.student_id, agent.exit_time, agent.exit_reason, agent.wait_history)
    agent.remove()
    assert agent not in agent.model.agents
    assert archive == (agent.student_id, agent.exit_time, agent.exit_reason, agent.wait_history)


def test_abandon_and_external_removal(student):
    student.start_waiting(3)
    reject(student, student.abandon_waiting, 2)
    student.abandon_waiting(8)
    assert student.state is StudentState.EXITED and not student.is_active
    assert student.exit_reason is ExitReason.ABANDONED and student.exit_time == 8
    assert student.remaining_study_time == 2 and not student.is_study_complete
    assert student.wait_start_time is None and not student.has_seat
    assert student.wait_history == (WaitRecord(1, 3, 8, WaitOutcome.ABANDONED),)
    assert student in student.model.agents
    student.remove()
    assert not student.model.agents


@pytest.mark.parametrize("removed", [False, True])
def test_exited_cannot_act(student, removed):
    student.start_waiting(3)
    student.abandon_waiting(5)
    if removed:
        student.remove()
    reject(student, student.start_waiting, 3)
    reject(student, student.take_seat, 0, 5)
    reject(student, student.abandon_waiting, 5)
    reject(student, student.study_one_minute, 6)
    reject(student, student.leave_temporarily, 5, 6)
    reject(student, student.return_from_away, 6)
    reject(student, student.complete_study, 5)


def test_room_changes_are_external():
    from seat_sim.simulation.room import Room
    from seat_sim.simulation.seat import SeatState

    room = Room(1, 1)
    agent = StudentAgent(Model(), 0, 0, 2)
    assert agent.student_id == 0 and agent.unique_id != 0
    agent.start_waiting(0)
    room.assign(0, agent.student_id)
    agent.take_seat(0, 0)
    agent.study_one_minute(1)
    room.hold(0, agent.student_id)
    agent.leave_temporarily(1, 3)
    assert room.get_seat(agent.seat_id).state is SeatState.HELD
    room.resume(0, agent.student_id)
    agent.return_from_away(3)
    assert room.get_seat(agent.seat_id).state is SeatState.OCCUPIED
    agent.study_one_minute(4)
    room.release(agent.seat_id, agent.student_id)
    agent.complete_study(4)
    assert room.get_seat(0).is_available and not agent.has_seat
    room.check_consistency()
    agent.remove()
