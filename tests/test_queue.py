"""P0 等待队列测试，所有时间、种子与规模均为测试输入。"""

import random
from dataclasses import FrozenInstanceError
from unittest.mock import patch

import pytest
from mesa import Model

from seat_sim.simulation import queue as fifo
from seat_sim.simulation.room import Room
from seat_sim.simulation.student import StudentAgent, StudentState, WaitOutcome
from seat_sim.strategies.selection import select_seats


def test_entry_interval_and_immutability():
    entry = fifo.QueueEntry(0, 3, 6)
    assert not entry.is_expired(3) and not entry.is_expired(5)
    assert entry.is_expired(6) and entry.is_expired(7)
    with pytest.raises(ValueError):
        entry.is_expired(2)
    with pytest.raises(FrozenInstanceError):
        entry.deadline = 9


@pytest.mark.parametrize("args", [(False, 0, 2), ("A", -1, 2), (0, 1, 1), (0, 2, 1), (0, 0, 1.5)])
def test_invalid_entry(args):
    with pytest.raises(ValueError):
        fifo.QueueEntry(*args)


@pytest.fixture
def queue():
    return fifo.WaitingQueue("fixture", 17)


@pytest.fixture
def model():
    return Model()


def test_empty_queue_and_lookup(queue):
    assert len(queue) == 0 and queue.snapshot() == ()
    assert not queue.contains(0)
    with pytest.raises(KeyError):
        queue.get_entry(0)
    with pytest.raises(ValueError):
        queue.contains(False)


@pytest.mark.parametrize("args", [(" ", 1), ("A", True)])
def test_invalid_queue_configuration(args):
    with pytest.raises(ValueError):
        fifo.WaitingQueue(*args)


def waiting(model, sid, t):
    agent = StudentAgent(model, sid, t, 3)
    agent.start_waiting(t)
    return agent


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, None])
def test_preflight_rejects_invalid_patience_before_student_changes(queue, model, bad):
    students = [StudentAgent(model, i, 3, 1) for i in (0, 1)]
    with pytest.raises(ValueError):
        queue.validate_arrivals(students, 3, {0: 1, 1: bad})
    assert all(s.state is StudentState.ARRIVED for s in students)
    assert not queue


def test_preflight_checks_duplicate_ids_and_keys(queue, model):
    a, b = (StudentAgent(model, 0, 1, 2) for _ in range(2))
    for batch, limits in [([a, b], {0: 2}), ([a], {}), ([a], {0: 2, 1: 3}), ([a], {False: 2})]:
        with pytest.raises(ValueError):
            queue.validate_arrivals(batch, 1, limits)
    queue.validate_arrivals([a], 1, {0: 2})
    assert not queue and a.state is StudentState.ARRIVED


def enqueue(queue, model, t, limits):
    agents = {sid: waiting(model, sid, t) for sid in limits}
    queue.enqueue_batch(list(agents.values()), t, limits)
    return agents


def test_canonical_order_before_shuffle_and_old_priority(queue, model):
    enqueue(queue, model, 0, {"old": 9})
    before = queue.snapshot()
    with patch.object(random.Random, "shuffle", autospec=True) as shuffle:
        enqueue(queue, model, 1, {"1": 3, 10: 5, 1: 2, "A": 1, 0: 7})
    shuffle.assert_called_once()
    assert shuffle.call_args.args[1] == [0, 1, 10, "1", "A"]
    assert [e.student_id for e in queue.snapshot()] == ["old", 0, 1, 10, "1", "A"]
    assert queue.contains(0) and queue.get_entry(0).deadline == 8
    assert before == (fifo.QueueEntry("old", 0, 9),)
    with pytest.raises(TypeError):
        before[0] = None


def test_reproducible_order_across_batches_and_streams(queue, model):
    ids = [0, "B", 4, "4", "E", 1]
    global_state = random.getstate()
    selection_rng = random.Random(17)
    selection_state = selection_rng.getstate()
    enqueue(queue, model, 1, {"earlier": 10})
    enqueue(queue, model, 3, dict.fromkeys(ids, 5))
    assert random.getstate() == global_state
    assert selection_rng.getstate() == selection_state
    other = fifo.WaitingQueue("fixture", 17)
    selection_rng.random()
    enqueue(other, Model(), 3, dict.fromkeys(reversed(ids), 5))
    assert queue.snapshot()[1:] == other.snapshot()


def test_invalid_batch_does_not_shuffle_or_partially_append(queue, model):
    enqueue(queue, model, 1, {"old": 10})
    before = queue.snapshot()
    a, b = waiting(model, "A", 2), waiting(model, "B", 2)
    with patch.object(random.Random, "shuffle") as shuffle:
        for batch, limits in [
            ([a, b], {"A": 2, "B": 0}), ([a, a], {"A": 3}),
            ([a, waiting(model, "old", 2)], {"A": 3, "old": 2}),
            ([a, b], {"A": 2}), ([a, object()], {"A": 2}),
        ]:
            with pytest.raises(ValueError):
                queue.enqueue_batch(batch, 2, limits)
            assert queue.snapshot() == before
        shuffle.assert_not_called()
    assert queue.enqueue_batch([], 2, {}) == ()
    assert queue.enqueue_batch([a], 2, {"A": 2}) == (fifo.QueueEntry("A", 2, 4),)


@pytest.mark.parametrize("state", ["arrived", "learning", "away", "exited", "held", "wrong_time"])
def test_ineligible_students(queue, model, state):
    agent = StudentAgent(model, 0, 1, 3)
    if state != "arrived":
        agent.start_waiting(1)
    if state in ("learning", "away"):
        agent.take_seat(0, 1)
        if state == "away":
            agent.leave_temporarily(1, 3)
    elif state == "exited":
        agent.abandon_waiting(1)
    elif state == "held":
        agent.seat_id = 0  # 人为构造学生状态与座位关系不一致
    elif state == "wrong_time":
        agent.wait_start_time = 0
    with pytest.raises(ValueError):
        queue.enqueue_batch([agent], 1, {0: 3})
    assert not queue


def test_no_split_batch_or_time_reversal(queue, model):
    enqueue(queue, model, 3, {1: 2})
    for minute in (3, 2):
        with pytest.raises(ValueError):
            enqueue(queue, model, minute, {2: 4})
    assert len(queue) == 1


def test_expiry_in_middle_and_tail_keeps_survivor_order(queue, model):
    agents = {}
    for t, sid, patience in [(0, "A", 8), (1, "B", 3), (2, "C", 7), (3, "D", 1)]:
        agents.update(enqueue(queue, model, t, {sid: patience}))
    before = queue.snapshot()
    assert queue.expired_entries(3) == ()
    expired = queue.expired_entries(4)
    assert expired == (before[1], before[3])
    assert queue.snapshot() == before
    for entry in expired:
        student = agents[entry.student_id]
        with pytest.raises(ValueError):
            queue.confirm_abandoned(student, 4)
        assert queue.contains(entry.student_id)
        student.abandon_waiting(4)
        assert queue.confirm_abandoned(student, 4) == entry
        with pytest.raises(ValueError):
            queue.confirm_abandoned(student, 4)
    assert queue.snapshot() == (before[0], before[2])


def test_prefix_is_read_only_and_old_waiters_first(queue, model):
    assert queue.eligible_student_ids(3, 0) == ()
    enqueue(queue, model, 0, {"Z": 7})
    enqueue(queue, model, 1, {"B": 5, "A": 5})
    before = queue.snapshot()
    assert queue.eligible_student_ids(0, 1) == ()
    assert queue.eligible_student_ids(1, 1) == ("Z",)
    ids = tuple(e.student_id for e in before)
    assert queue.eligible_student_ids(2, 1) == ids[:2]
    assert queue.eligible_student_ids(3, 1) == queue.eligible_student_ids(9, 1) == ids
    for bad in [-1, True, 0.5]:
        with pytest.raises(ValueError):
            queue.eligible_student_ids(bad, 1)
    assert queue.snapshot() == before


def test_expired_outside_prefix_blocks_all_until_last_confirmation(queue, model):
    enqueue(queue, model, 0, {"A": 10})
    batch = enqueue(queue, model, 1, {"B": 1, "C": 1})
    for agent in batch.values():
        agent.abandon_waiting(2)
        for free in (0, 1, 3):
            with pytest.raises(RuntimeError, match="超时"):
                queue.eligible_student_ids(free, 2)
        queue.confirm_abandoned(agent, 2)
    assert queue.eligible_student_ids(1, 2) == ("A",)


def test_only_actual_owner_can_confirm(queue, model):
    student = enqueue(queue, model, 0, {0: 3})[0]
    room = Room(1, 1)
    before = queue.snapshot()
    result = select_seats(queue.eligible_student_ids(1, 0), room.available_seats(), random.Random(1))
    assert result.assignment_count == 1
    with pytest.raises(ValueError):
        queue.confirm_seated(student, 0, room=room)
    student.take_seat(0, 0)
    with pytest.raises(ValueError):
        queue.confirm_seated(student, 0, room=room)
    room.assign(0, "other")
    with pytest.raises(ValueError):
        queue.confirm_seated(student, 0, room=room)
    assert queue.snapshot() == before
    room.release(0, "other")
    room.assign(0, 0)
    assert queue.confirm_seated(student, 0, room=room) == before[0]
    assert not queue and student.wait_history[-1].duration == 0
    with pytest.raises(ValueError):
        queue.confirm_seated(student, 0, room=room)


def test_cannot_confirm_out_of_order_or_after_expiration(queue, model):
    first = enqueue(queue, model, 0, {"A": 2})["A"]
    second = enqueue(queue, model, 1, {"B": 4})["B"]
    room = Room(1, 2)
    before = queue.snapshot()
    room.assign(0, "B")
    second.take_seat(0, 1)
    with pytest.raises(ValueError):
        queue.confirm_seated(second, 1, room=room)
    room.assign(1, "A")
    first.take_seat(1, 2)
    with pytest.raises(ValueError):
        queue.confirm_seated(first, 2, room=room)
    assert queue.snapshot() == before


@pytest.mark.parametrize("minute,confirm_time", [(2, 2), (4, 5)])
def test_reject_early_or_mismatched_abandonment(queue, model, minute, confirm_time):
    student = enqueue(queue, model, 1, {1: 3})[1]
    before = queue.snapshot()
    student.abandon_waiting(minute)
    with pytest.raises(ValueError):
        queue.confirm_abandoned(student, confirm_time)
    assert queue.snapshot() == before


@pytest.mark.parametrize("fault", ["missing", "extra", "owner", "exit", "time", "order"])
def test_consistency_detects_divergence(queue, model, fault):
    agents = enqueue(queue, model, 0, {"A": 2})
    agents.update(enqueue(queue, model, 1, {"B": 2}))
    queue.check_consistency(agents)
    if fault == "missing":
        del agents["A"]
    elif fault == "extra":
        agents["C"] = waiting(model, "C", 1)
    elif fault == "owner":
        agents["A"].seat_id = 0
    elif fault == "exit":
        agents["A"].abandon_waiting(2)
    elif fault == "time":
        agents["A"].wait_start_time = 1
    else:
        queue._entries["A"] = queue._entries.pop("A")
    with pytest.raises(RuntimeError):
        queue.check_consistency(agents)


def test_release_timeout_and_arrivals_at_same_minute(queue, model):
    room = Room(1, 1)
    room.assign(0, "leaving")
    agents = enqueue(queue, model, 0, {"expires": 3})
    agents.update(enqueue(queue, model, 1, {"old": 6}))
    room.release(0, "leaving")
    with pytest.raises(RuntimeError):
        queue.eligible_student_ids(1, 3)
    expired = agents["expires"]
    expired.abandon_waiting(3)
    queue.confirm_abandoned(expired, 3)
    agents.update(enqueue(queue, model, 3, {"new": 4}))
    snapshot = room.available_seats()
    ids = queue.eligible_student_ids(len(snapshot), 3)
    assert ids == ("old",)
    plan = select_seats(ids, snapshot, random.Random(4))
    assert plan.conflict_events == plan.conflict_failures == 0
    old = agents["old"]
    room.assign(plan.assignments[0].final_seat_id, old.student_id)
    with pytest.raises(ValueError):
        queue.confirm_seated(old, 3, room=room)
    old.take_seat(0, 3)
    queue.confirm_seated(old, 3, room=room)
    assert old.wait_history[-1].duration == 2
    assert queue.snapshot() == (fifo.QueueEntry("new", 3, 7),)
    queue.check_consistency(agents)
    room.check_consistency()


def test_cutoff_then_clearance_preserves_original_wait(queue, model):
    room = Room(1, 1)
    agents = enqueue(queue, model, 0, {"A": 4})
    agents.update(enqueue(queue, model, 1, {"B": 7, "C": 8}))
    boundary = queue.snapshot()
    assert [agents[e.student_id].current_wait_duration(4) for e in boundary] == [4, 3, 3]
    assert all(not agent.wait_history for agent in agents.values())
    assert queue.expired_entries(4) == boundary[:1]
    agents["A"].abandon_waiting(4)
    queue.confirm_abandoned(agents["A"], 4)
    assert queue.snapshot() == boundary[1:]
    for t, entry in zip((4, 7), boundary[1:], strict=True):
        assert queue.get_entry(entry.student_id) == entry
        assert queue.eligible_student_ids(1, t) == (entry.student_id,)
        student = agents[entry.student_id]
        room.assign(0, student.student_id)
        student.take_seat(0, t)
        queue.confirm_seated(student, t, room=room)
        assert student.wait_history[-1].duration == t - 1
        for minute in range(t + 1, t + 4):
            student.study_one_minute(minute)
        room.release(0, student.student_id)
        student.complete_study(t + 3)
    assert not queue and len(boundary) == 3
    queue.check_consistency(agents)
    room.check_consistency()


def test_selection_reseats_in_queue_order_before_removal(queue, model):
    room = Room(1, 3)
    agents = enqueue(queue, model, 0, dict.fromkeys("ABCD", 4))
    before = queue.snapshot()
    snapshot = room.available_seats()
    ids = queue.eligible_student_ids(len(snapshot), 1)
    rng = random.Random(1)
    with patch.object(rng, "choice", side_effect=[1, 1, 1, 0, 2]):
        plan = select_seats(ids, snapshot, rng)
    assert plan.conflict_events == 1 and plan.conflict_failures == 2
    assert queue.snapshot() == before
    for entry, assignment in zip(before[:3], plan.assignments, strict=True):
        assert assignment.student_id == entry.student_id
        agent = agents[entry.student_id]
        room.assign(assignment.final_seat_id, entry.student_id)
        agent.take_seat(assignment.final_seat_id, 1)
        assert agent.wait_history[-1].outcome is WaitOutcome.SEATED
        assert queue.confirm_seated(agent, 1, room=room) == entry
    assert queue.snapshot() == before[3:]
    queue.check_consistency(agents)
    room.check_consistency()
